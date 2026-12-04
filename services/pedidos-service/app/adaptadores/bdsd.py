"""Integra a venda efetivada ao modelo DR-BD-002, preservando a transação de Pedidos."""
import logging
from contextlib import contextmanager
from decimal import Decimal
from uuid import UUID

import psycopg
from psycopg import errors
from psycopg_pool import PoolTimeout

from app.adaptadores.postgres import PEDIDO, PostgresRepositorio, _linha, traduzir


log = logging.getLogger(__name__)
ESTADOS_VENDA = ("VENDA_CONCLUIDA", "AGUARDANDO_FRETE", "FRETE_SELECIONADO", "ENTREGUE")
COLUNAS_VENDA = (
    "negociacao_id", "comprador_id", "fornecedor_id", "produto_id", "quantidade",
    "valor_unitario", "valor_total", "data_criacao",
)
ERROS_MODELO_PUBLICO = (errors.UndefinedTable, errors.UndefinedColumn, errors.InsufficientPrivilege)


@contextmanager
def _acesso_publico(conn):
    """Isola erros e limita a espera por locks de tabelas compartilhadas."""
    with conn.transaction():
        anterior = conn.execute("SHOW lock_timeout").fetchone()["lock_timeout"]
        conn.execute("SET LOCAL lock_timeout = '250ms'")
        yield
        conn.execute("SELECT set_config('lock_timeout', %s, true)", (anterior,))


class PostgresRepositorioBdsd(PostgresRepositorio):
    def __init__(self, dsn):
        super().__init__(dsn)
        self._cursor_publico = None

    def disponivel(self):
        if not super().disponivel():
            return False
        try:
            with self.pool.connection(timeout=2) as conn, _acesso_publico(conn):
                conn.execute("""
                    SELECT id, negociacao_id, comprador_id, fornecedor_id, produto_id,
                           quantidade, valor_unitario, valor_total, status, data_criacao
                    FROM public.pedido LIMIT 0
                """)
                acesso = conn.execute("""
                    SELECT has_table_privilege('public.pedido', 'INSERT')
                       AND has_column_privilege('public.pedido', 'status', 'UPDATE') AS permitido
                """).fetchone()
                return acesso["permitido"]
        except (psycopg.Error, PoolTimeout):
            return False

    @traduzir
    def atualizar_pedido(self, pedido):
        with self.transacao():
            super().atualizar_pedido(pedido)
            if pedido["status"] in ESTADOS_VENDA and pedido["vendidoEm"] is not None:
                self._sincronizar_venda(pedido)

    @staticmethod
    def _avisar(pedido, codigo):
        log.warning("Sincronização da venda com o BDSD pendente", extra={
            "codigo": codigo, "pedidoId": pedido["pedidoId"], "correlationId": pedido["correlationId"],
        })

    def _sincronizar_venda(self, pedido):
        quantidade = Decimal(pedido["quantidade"])
        if not quantidade.is_finite() or not 0 < quantidade <= 2147483647 or quantidade != int(quantidade):
            self._avisar(pedido, "BDSD_QUANTIDADE_INCOMPATIVEL")
            return False

        try:
            venda = {
                "id": UUID(pedido["pedidoId"]), "negociacao_id": UUID(pedido["negociacaoId"]),
                "comprador_id": UUID(pedido["compradorId"]), "fornecedor_id": UUID(pedido["fornecedorId"]),
                "produto_id": UUID(pedido["produtoId"]), "quantidade": int(quantidade),
                "valor_unitario": pedido["valorUnitario"], "valor_total": pedido["valorTotal"],
                "data_criacao": pedido["criadoEm"], "status": pedido["status"], "estados": list(ESTADOS_VENDA),
            }
        except (ValueError, TypeError, AttributeError):
            self._avisar(pedido, "BDSD_ID_INCOMPATIVEL")
            return False

        conn = self.conexao_atual()
        try:
            # Savepoint: as referências são cadastradas pelos seus domínios, que
            # podem chegar depois do evento de venda. O pedido local segue válido.
            with _acesso_publico(conn):
                escrita = conn.execute("""
                    INSERT INTO public.pedido AS oficial (
                        id, negociacao_id, comprador_id, fornecedor_id, produto_id,
                        quantidade, valor_unitario, valor_total, data_criacao, status
                    ) VALUES (
                        %(id)s, %(negociacao_id)s, %(comprador_id)s, %(fornecedor_id)s, %(produto_id)s,
                        %(quantidade)s, %(valor_unitario)s, %(valor_total)s, %(data_criacao)s, %(status)s
                    ) ON CONFLICT (id) DO UPDATE SET status = EXCLUDED.status
                    WHERE (oficial.negociacao_id, oficial.comprador_id, oficial.fornecedor_id, oficial.produto_id,
                           oficial.quantidade, oficial.valor_unitario, oficial.valor_total, oficial.data_criacao)
                        = (EXCLUDED.negociacao_id, EXCLUDED.comprador_id, EXCLUDED.fornecedor_id, EXCLUDED.produto_id,
                           EXCLUDED.quantidade, EXCLUDED.valor_unitario, EXCLUDED.valor_total, EXCLUDED.data_criacao)
                      AND (oficial.status IS NULL OR array_position(%(estados)s::text[], oficial.status::text)
                           < array_position(%(estados)s::text[], EXCLUDED.status::text))
                    RETURNING id
                """, venda).fetchone()
                if escrita is not None:
                    return True

                oficial = conn.execute("""
                    SELECT negociacao_id, comprador_id, fornecedor_id, produto_id, quantidade,
                           valor_unitario, valor_total, data_criacao, status
                    FROM public.pedido WHERE id = %(id)s
                """, venda).fetchone()
                if oficial is None:
                    self._avisar(pedido, "BDSD_REGISTRO_INDISPONIVEL")
                elif (any(oficial[campo] != venda[campo] for campo in COLUNAS_VENDA)
                      or oficial["status"] not in ESTADOS_VENDA):
                    self._avisar(pedido, "BDSD_CONFLITO_PEDIDO")
        except errors.ForeignKeyViolation:
            self._avisar(pedido, "BDSD_REFERENCIA_AUSENTE")
        except errors.LockNotAvailable:
            self._avisar(pedido, "BDSD_BLOQUEIO_PUBLICO")
        except ERROS_MODELO_PUBLICO:
            self._avisar(pedido, "BDSD_MODELO_INDISPONIVEL")
        return False

    @traduzir
    def reconciliar_publico(self, limite=100):
        """Reaplica vendas ausentes ou atrasadas, sem depender de uma fila em memória."""
        if limite < 1:
            raise ValueError("O lote de reconciliação precisa ser positivo")
        with self.transacao():
            try:
                with _acesso_publico(self.conexao_atual()):
                    pendentes = self._todos("""
                        SELECT p.* FROM pedidos.pedido p
                        LEFT JOIN public.pedido oficial ON oficial.id = p.pedido_id
                        WHERE p.vendido_em IS NOT NULL AND p.status = ANY(%(estados)s::text[])
                          AND (%(cursor)s::uuid IS NULL OR p.pedido_id > %(cursor)s::uuid)
                          AND (
                              oficial.id IS NULL OR oficial.status IS DISTINCT FROM p.status
                              OR (oficial.negociacao_id::text, oficial.comprador_id::text, oficial.fornecedor_id::text,
                                  oficial.produto_id::text, oficial.quantidade, oficial.valor_unitario,
                                  oficial.valor_total, oficial.data_criacao)
                                IS DISTINCT FROM (lower(p.negociacao_id), lower(p.comprador_id), lower(p.fornecedor_id),
                                                  lower(p.produto_id), p.quantidade, p.valor_unitario,
                                                  p.valor_total, p.criado_em)
                          )
                        ORDER BY p.pedido_id LIMIT %(limite)s FOR UPDATE OF p SKIP LOCKED
                    """, {"estados": list(ESTADOS_VENDA), "cursor": self._cursor_publico, "limite": limite})
            except errors.LockNotAvailable:
                log.warning("Reconciliação BDSD adiada por bloqueio em public.pedido",
                            extra={"codigo": "BDSD_BLOQUEIO_PUBLICO"})
                return 0
            total = sum(self._sincronizar_venda(_linha(pedido, PEDIDO)) for pedido in pendentes)

        # Os itens não aplicados voltam à próxima varredura. O cursor impede
        # que referências ausentes no primeiro lote bloqueiem os demais pedidos.
        self._cursor_publico = pendentes[-1]["pedido_id"] if len(pendentes) == limite else None
        return total
