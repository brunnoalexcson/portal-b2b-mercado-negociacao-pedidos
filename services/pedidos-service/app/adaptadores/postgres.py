"""PedidosRepositorio real: psycopg 3, pool ≤ 5, role svc_pedidos, modelo do BDSD (baseline + migrations 005, 008, 009 e 012).

Onde fica cada dado:
- pedido com leilão aberto (sem comprador): pedidos.pedido_temporario. Na venda, vira public.pedido com o
  mesmo id e a linha temporária é apagada; cancelamento também apaga a linha temporária.
- status corrente: public.pedido.status (ou pedido_temporario.status antes da venda).
- transições: pedidos.pedido_historico, que exige public.pedido. Antes da venda ficam no audit_log e são
  copiadas para o histórico na venda.
- produto, oferta e negociação: leitura de public.produto, produtos.produto_detalhe (peso), public.fornecimento
  (achado pelo vínculo fornecimentos.fornecimento_oferta da 008)
  e public.endereco.
- o que não cabe nessas tabelas (destino, frete, pendências, snapshot do pedido para a API):
  pedidos.audit_log, que só aceita INSERT. O registro mais recente de cada chave vale; as ações internas
  começam com ESTADO_ e não se misturam com as ações de auditoria do serviço.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date
from decimal import Decimal
from functools import wraps
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb, set_json_loads
from psycopg_pool import ConnectionPool, PoolTimeout

from app.contratos import ler_instante
from app.jsonio import dumps, loads
from app.portas import RepositorioIndisponivel

INDISPONIVEL = {"57P01", "57P02", "57P03"}
_conexao = ContextVar("pedidos_conexao", default=None)

PEDIDO = ("pedidoId", "negociacaoId", "fornecimentoId", "tipoNegociacao", "produtoId", "fornecedorId",
          "compradorId", "quantidade", "unidade", "precoUnitarioOferta", "valorUnitario", "valorTotal",
          "produtoNome", "tipoTransporte", "pesoKg", "origem", "destino", "dataEntregaDesejada", "status",
          "reservaSituacao", "motivoCancelamento", "solicitacaoFreteVigenteId", "frete", "ocorrenciaFrete",
          "versao", "criadoEm", "atualizadoEm", "vendidoEm", "entregueEm", "correlationId")
INSTANTES_PEDIDO = ("criadoEm", "atualizadoEm", "vendidoEm", "entregueEm")
NUMEROS_PEDIDO = ("quantidade", "precoUnitarioOferta", "valorUnitario", "valorTotal", "pesoKg")

# Ações internas do audit_log (estado que não tem tabela própria no BDSD).
ESTADO_PEDIDO = "ESTADO_PEDIDO"
ESTADO_HISTORICO = "ESTADO_HISTORICO"
ESTADO_PRODUTO = "ESTADO_PRODUTO"
ESTADO_OFERTA = "ESTADO_OFERTA"
ESTADO_NEGOCIACAO = "ESTADO_NEGOCIACAO_ENCERRADA"
ESTADO_PENDENTE = "ESTADO_PENDENTE"
ESTADO_PENDENTE_REMOVIDO = "ESTADO_PENDENTE_REMOVIDO"
ESTADO_SOLICITACAO = "ESTADO_SOLICITACAO_FRETE"
ESTADO_ENTREGA = "ESTADO_ENTREGA_PENDENTE"
ESTADO_ENTREGA_REMOVIDA = "ESTADO_ENTREGA_REMOVIDA"

_PEDIDOS = """
    WITH estado AS (
        SELECT DISTINCT ON (pedido_id) pedido_id, detalhe FROM pedidos.audit_log
        WHERE acao = 'ESTADO_PEDIDO' {filtro} ORDER BY pedido_id, id DESC
    ), atual AS (
        SELECT e.pedido_id, e.detalhe AS estado,
               o.status AS oficial_status, o.comprador_id::text AS oficial_comprador,
               o.quantidade AS oficial_quantidade, o.valor_unitario AS oficial_valor_unitario,
               o.valor_total AS oficial_valor_total,
               t.status AS temp_status, t.reserva_situacao AS temp_reserva,
               COALESCE(o.status, t.status, e.detalhe->>'status') AS status_atual,
               COALESCE(o.comprador_id::text, e.detalhe->>'compradorId') AS comprador_atual
        FROM estado e
        LEFT JOIN public.pedido o ON o.id = e.pedido_id::uuid
        LEFT JOIN pedidos.pedido_temporario t ON t.id = e.pedido_id::uuid
    )
    SELECT * FROM atual
"""


def _uuid(valor):
    try:
        return UUID(str(valor))
    except (ValueError, TypeError, AttributeError):
        return None


def _instante(valor):
    return ler_instante(valor) if isinstance(valor, str) else valor


def _decimal(valor):
    return None if valor is None else Decimal(str(valor))


def _pedido(linha):
    """Snapshot do audit_log com o que as tabelas oficiais dizem por cima."""
    if linha is None:
        return None
    p = {campo: linha["estado"].get(campo) for campo in PEDIDO}
    for campo in INSTANTES_PEDIDO:
        p[campo] = _instante(p[campo])
    for campo in NUMEROS_PEDIDO:
        p[campo] = _decimal(p[campo])
    if p["dataEntregaDesejada"]:
        p["dataEntregaDesejada"] = date.fromisoformat(p["dataEntregaDesejada"])
    if linha["oficial_status"] is not None:
        p.update(status=linha["oficial_status"], compradorId=linha["oficial_comprador"],
                 quantidade=Decimal(linha["oficial_quantidade"]), valorUnitario=linha["oficial_valor_unitario"],
                 valorTotal=linha["oficial_valor_total"])
    elif linha["temp_status"] is not None:
        p.update(status=linha["temp_status"], reservaSituacao=linha["temp_reserva"])
    return p


def falha_de_conexao(exc):
    if isinstance(exc, PoolTimeout):
        return True
    if isinstance(exc, psycopg.OperationalError):
        estado = exc.sqlstate
        # DECISÃO: OperationalError sem SQLSTATE é a conexão perdida no cliente; trata como classe 08.
        return estado is None or estado.startswith("08") or estado in INDISPONIVEL
    return False


def traduzir(metodo):
    @wraps(metodo)
    def envolvido(*args, **kwargs):
        try:
            return metodo(*args, **kwargs)
        except Exception as exc:
            if falha_de_conexao(exc):
                raise RepositorioIndisponivel(type(exc).__name__) from exc
            raise
    return envolvido


def _configurar(conn):
    set_json_loads(loads, conn)


def jsonb(valor):
    return None if valor is None else Jsonb(valor, dumps=dumps)


class PostgresRepositorio:
    def __init__(self, dsn):
        self.pool = ConnectionPool(dsn, open=False, min_size=1, max_size=5, timeout=2, name="pedidos",
                                   kwargs={"row_factory": dict_row, "connect_timeout": 3}, configure=_configurar)

    def abrir(self):
        self.pool.open(wait=False)

    def fechar(self):
        self.pool.close()

    # ------------------------------------------------------------ conexão e transação

    @contextmanager
    def transacao(self):
        if _conexao.get() is not None:
            yield
            return
        try:
            with self.pool.connection() as conn, conn.transaction():
                marca = _conexao.set(conn)
                try:
                    yield
                finally:
                    _conexao.reset(marca)
        except RepositorioIndisponivel:
            raise
        except Exception as exc:
            if falha_de_conexao(exc):
                raise RepositorioIndisponivel(type(exc).__name__) from exc
            raise

    @contextmanager
    def _cursor(self):
        atual = _conexao.get()
        if atual is not None:
            yield atual
        else:
            with self.pool.connection() as conn:
                yield conn

    def conexao_atual(self):
        """Usada pela outbox: grava na mesma transação da mudança."""
        conn = _conexao.get()
        if conn is None:
            raise RuntimeError("publish fora de transação")
        return conn

    def _um(self, sql, parametros=()):
        with self._cursor() as conn:
            return conn.execute(sql, parametros).fetchone()

    def _todos(self, sql, parametros=()):
        with self._cursor() as conn:
            return conn.execute(sql, parametros).fetchall()

    def _executar(self, sql, parametros=()):
        with self._cursor() as conn:
            conn.execute(sql, parametros)

    def _travar(self, chave):
        self._executar("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (chave,))

    def disponivel(self):
        """Pronto quando as migrations 005, 009 e 012 do BDSD estão aplicadas e os grants de svc_pedidos existem."""
        try:
            with self.pool.connection(timeout=2) as conn:
                linha = conn.execute("""
                    SELECT has_table_privilege('pedidos.pedido_temporario', 'INSERT, UPDATE, DELETE')
                       AND has_table_privilege('pedidos.pedido_historico', 'INSERT')
                       AND has_table_privilege('pedidos.audit_log', 'INSERT')
                       AND has_table_privilege('pedidos.outbox', 'INSERT, UPDATE')
                       AND has_table_privilege('pedidos.processed_events', 'INSERT')
                       AND has_table_privilege('pedidos.idempotency_keys', 'INSERT, UPDATE')
                       AND has_table_privilege('public.pedido', 'INSERT, UPDATE')
                       AND has_table_privilege('produtos.produto_detalhe', 'SELECT') AS pronto
                """).fetchone()
            return bool(linha and linha["pronto"])
        except Exception:
            return False

    # ------------------------------------------------------------ estado no audit_log

    def _estado(self, acao, detalhe, pedido_id=None, negociacao_id=None):
        self._executar("""
            INSERT INTO pedidos.audit_log (acao, instante, detalhe, pedido_id, negociacao_id)
            VALUES (%s, now(), %s, %s, %s)
        """, (acao, jsonb(detalhe), pedido_id, negociacao_id))

    def _ultimo(self, acoes, condicao, parametros):
        """Registro mais recente das ações dadas que atende à condição: (acao, detalhe) ou None."""
        # shortcut: busca pelo jsonb sem índice próprio; basta no volume da disciplina, pedir índice ao Banco se crescer.
        linha = self._um(f"""
            SELECT acao, detalhe FROM pedidos.audit_log WHERE acao = ANY(%s) AND {condicao}
            ORDER BY id DESC LIMIT 1
        """, (list(acoes), *parametros))
        return None if linha is None else (linha["acao"], linha["detalhe"])

    # ------------------------------------------------------------ consumo idempotente

    @traduzir
    def evento_processado(self, source, event_id):
        return self._um("SELECT 1 FROM pedidos.processed_events WHERE source=%s AND event_id=%s",
                        (source, event_id)) is not None

    @traduzir
    def registrar_evento_processado(self, source, event_id, topico):
        self._executar("INSERT INTO pedidos.processed_events (source, event_id, topico) VALUES (%s,%s,%s)",
                       (source, event_id, topico))

    # ------------------------------------------------------------ produto e oferta (public)

    @traduzir
    def obter_produto(self, produto_id, bloquear=False):
        if bloquear:
            self._travar("produto:" + produto_id)
        if _uuid(produto_id) is None:
            return None
        oficial = self._um("""SELECT p.nome, p.unidade_medida, p.tipo_transporte_necessario, d.peso_unitario_kg
                              FROM public.produto p
                              LEFT JOIN produtos.produto_detalhe d ON d.produto_id = p.id
                              WHERE p.id = %s""", (_uuid(produto_id),))
        if oficial is None:
            return None
        projetado = self._ultimo((ESTADO_PRODUTO,), "detalhe->>'produtoId' = %s", (produto_id,))
        evento = projetado[1] if projetado else {}
        unidade = oficial["unidade_medida"] or evento.get("unidade")
        transporte = oficial["tipo_transporte_necessario"] or evento.get("tipoTransporte")
        return {"produtoId": produto_id, "nome": oficial["nome"] or evento.get("nome"),
                "unidade": unidade.upper() if unidade else None,
                "tipoTransporte": transporte.upper() if transporte else None,
                # Peso de produtos.produto_detalhe (BDSD 012); sem linha lá, o do último evento de produto.
                "pesoUnitarioKg": oficial["peso_unitario_kg"] or _decimal(evento.get("pesoUnitarioKg")),
                "timestamp": _instante(evento.get("timestamp"))}

    @traduzir
    def salvar_produto(self, produto):
        self._estado(ESTADO_PRODUTO, produto)

    def _fornecimento_da_negociacao(self, oferta_id, negociacao_id=None):
        """Id da linha de public.fornecimento da oferta: pelo vínculo fornecimentos.fornecimento_oferta (BDSD 008,
        a Negociação grava a linha com id próprio) ou, sem vínculo, pelo próprio id do evento."""
        if _uuid(oferta_id) is None:
            return None
        parametros = {"o": _uuid(oferta_id), "n": _uuid(negociacao_id) if negociacao_id else None}
        # shortcut: sem a 008 ou sem o GRANT de leitura do vínculo, procura só pelo id; tirar quando a 008 for exigida.
        if self._um("""SELECT CASE WHEN to_regclass('fornecimentos.fornecimento_oferta') IS NULL THEN false
                       ELSE has_table_privilege('fornecimentos.fornecimento_oferta', 'SELECT') END AS ok""")["ok"]:
            linha = self._um("""
                SELECT f.id::text AS id FROM public.fornecimento f
                LEFT JOIN fornecimentos.fornecimento_oferta v ON v.fornecimento_id = f.id
                WHERE (v.oferta_id = %(o)s OR f.id = %(o)s) AND (%(n)s::uuid IS NULL OR f.negociacao_id = %(n)s::uuid)
                ORDER BY f.id = %(o)s DESC LIMIT 1
            """, parametros)
        else:
            linha = self._um("""SELECT f.id::text AS id FROM public.fornecimento f
                                WHERE f.id = %(o)s AND (%(n)s::uuid IS NULL OR f.negociacao_id = %(n)s::uuid)""",
                             parametros)
        return linha["id"] if linha else None

    @traduzir
    def obter_oferta(self, fornecimento_id, negociacao_id=None):
        linha_id = self._fornecimento_da_negociacao(fornecimento_id, negociacao_id)
        if linha_id is None:
            return None
        linha = self._um("""
            SELECT f.fornecedor_id::text AS fornecedor_id, f.produto_id::text AS produto_id, p.unidade_medida,
                   e.cidade, e.estado
            FROM public.fornecimento f
            JOIN public.produto p ON p.id = f.produto_id
            LEFT JOIN LATERAL (
                SELECT cidade, estado FROM public.endereco
                WHERE empresa_id = f.fornecedor_id AND cidade IS NOT NULL AND estado IS NOT NULL
                ORDER BY principal DESC NULLS LAST, id LIMIT 1
            ) e ON true
            WHERE f.id = %s
        """, (linha_id,))
        if linha is None:
            return None
        projetado = self._ultimo((ESTADO_OFERTA,), "detalhe->>'fornecimentoId' = %s", (fornecimento_id,))
        evento = projetado[1] if projetado else {}
        # Origem: endereço do fornecedor no public; sem ele, a origem do fornecimento_criado.
        origem = ({"cidade": linha["cidade"], "uf": linha["estado"].upper()} if linha["cidade"]
                  else evento.get("origem"))
        if origem is None:
            return None
        unidade = linha["unidade_medida"] or evento.get("unidade")
        return {"fornecimentoId": fornecimento_id, "fornecedorId": linha["fornecedor_id"],
                "produtoId": linha["produto_id"], "unidade": unidade.upper() if unidade else None, "origem": origem}

    @traduzir
    def salvar_oferta(self, oferta):
        self._estado(ESTADO_OFERTA, oferta)

    # ------------------------------------------------------------ negociação

    @traduzir
    def bloquear_negociacao(self, negociacao_id):
        self._travar(negociacao_id)

    @traduzir
    def obter_negociacao_encerrada(self, negociacao_id):
        achado = self._ultimo((ESTADO_NEGOCIACAO,), "negociacao_id = %s", (negociacao_id,))
        if achado is None:
            return None
        return {**achado[1], "recebidoEm": _instante(achado[1]["recebidoEm"])}

    @traduzir
    def salvar_negociacao_encerrada(self, registro):
        self._estado(ESTADO_NEGOCIACAO, registro, negociacao_id=registro["negociacaoId"])

    # ------------------------------------------------------------ pendências

    @staticmethod
    def _pendente(detalhe):
        # O JSON devolve 5 (inteiro) para uma quantidade 5.00; as regras de valor e peso precisam de Decimal.
        payload = {**detalhe["payload"],
                   **{c: _decimal(detalhe["payload"][c]) for c in ("quantidade", "precoUnitario")}}
        return {**detalhe, "payload": payload, "recebidoEm": _instante(detalhe["recebidoEm"])}

    @traduzir
    def obter_pendente(self, negociacao_id, fornecimento_id):
        achado = self._ultimo((ESTADO_PENDENTE, ESTADO_PENDENTE_REMOVIDO),
                              "negociacao_id = %s AND detalhe->>'fornecimentoId' = %s",
                              (negociacao_id, fornecimento_id))
        return self._pendente(achado[1]) if achado and achado[0] == ESTADO_PENDENTE else None

    @traduzir
    def salvar_pendente(self, pendente):
        self._estado(ESTADO_PENDENTE, pendente, negociacao_id=pendente["negociacaoId"])

    @traduzir
    def remover_pendente(self, negociacao_id, fornecimento_id):
        self._estado(ESTADO_PENDENTE_REMOVIDO, {"negociacaoId": negociacao_id, "fornecimentoId": fornecimento_id},
                     negociacao_id=negociacao_id)

    @traduzir
    def listar_pendentes(self, limite, produto_id=None, fornecimento_id=None, apos=None):
        momento, negociacao, fornecimento = apos if apos else (None, None, None)
        return [self._pendente(linha["detalhe"]) for linha in self._todos("""
            WITH ultimo AS (
                SELECT DISTINCT ON (negociacao_id, detalhe->>'fornecimentoId') acao, detalhe
                FROM pedidos.audit_log WHERE acao IN ('ESTADO_PENDENTE', 'ESTADO_PENDENTE_REMOVIDO')
                ORDER BY negociacao_id, detalhe->>'fornecimentoId', id DESC
            ), pendente AS (
                SELECT detalhe, (detalhe->>'recebidoEm')::timestamptz AS recebido_em,
                       detalhe->>'negociacaoId' AS negociacao_id, detalhe->>'fornecimentoId' AS fornecimento_id
                FROM ultimo WHERE acao = 'ESTADO_PENDENTE'
            )
            SELECT detalhe FROM pendente
            WHERE (%(p)s::text IS NULL OR detalhe#>>'{payload,produtoId}' = %(p)s)
              AND (%(f)s::text IS NULL OR fornecimento_id = %(f)s)
              AND (%(a)s::timestamptz IS NULL OR (recebido_em, negociacao_id, fornecimento_id) >
                   (%(a)s::timestamptz, %(n)s::text, %(o)s::text))
            ORDER BY recebido_em, negociacao_id, fornecimento_id LIMIT %(l)s
        """, {"p": produto_id, "f": fornecimento_id, "l": limite, "a": momento, "n": negociacao,
              "o": fornecimento})]

    # ------------------------------------------------------------ pedidos

    def _pedidos(self, filtro, onde="", parametros=None, sufixo=""):
        return self._todos(_PEDIDOS.format(filtro=filtro) + onde + sufixo, parametros or {})

    def _oficial(self, pedido_id):
        return self._um("SELECT 1 FROM public.pedido WHERE id = %s", (pedido_id,)) is not None

    @traduzir
    def obter_pedido(self, pedido_id, bloquear=False):
        if _uuid(pedido_id) is None:
            return None
        if bloquear:
            self._travar("pedido:" + pedido_id)
        linhas = self._pedidos("AND pedido_id = %(id)s", parametros={"id": pedido_id})
        return _pedido(linhas[0]) if linhas else None

    @traduzir
    def obter_pedido_da_oferta(self, negociacao_id, fornecimento_id):
        linhas = self._pedidos("AND negociacao_id = %(n)s", " WHERE estado->>'fornecimentoId' = %(f)s",
                               {"n": negociacao_id, "f": fornecimento_id})
        return _pedido(linhas[0]) if linhas else None

    @traduzir
    def listar_pedidos_da_negociacao(self, negociacao_id):
        return [_pedido(linha) for linha in self._pedidos("AND negociacao_id = %(n)s",
                                                         parametros={"n": negociacao_id}, sufixo=" ORDER BY pedido_id")]

    def _gravar_estado_pedido(self, pedido):
        self._estado(ESTADO_PEDIDO, pedido, pedido["pedidoId"], pedido["negociacaoId"])

    @traduzir
    def inserir_pedido(self, pedido):
        self._executar("""
            INSERT INTO pedidos.pedido_temporario (id, negociacao_id, fornecimento_id, quantidade, status,
              reserva_situacao, correlation_id, criado_em, atualizado_em)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """, (pedido["pedidoId"], pedido["negociacaoId"],
              # A coluna aponta para public.fornecimento; o pedido e os eventos guardam o id da oferta.
              self._fornecimento_da_negociacao(pedido["fornecimentoId"], pedido["negociacaoId"]),
              int(pedido["quantidade"]),
              pedido["status"], pedido["reservaSituacao"], pedido["correlationId"], pedido["criadoEm"],
              pedido["atualizadoEm"]))
        self._gravar_estado_pedido(pedido)

    @traduzir
    def atualizar_pedido(self, pedido):
        pedido_id = pedido["pedidoId"]
        if self._oficial(pedido_id):
            self._executar("UPDATE public.pedido SET status = %s WHERE id = %s", (pedido["status"], pedido_id))
            if pedido["destino"] is not None:
                # public.pedido só guarda o id do endereço: reaproveita o do comprador com a mesma cidade e UF ou grava
                # um (BDSD #10 e issue #55). A cidade é cortada em 100 (VARCHAR); a completa fica no audit_log.
                destino = (pedido["destino"]["cidade"][:100], pedido["destino"]["uf"])
                self._executar("""
                    INSERT INTO public.endereco (empresa_id, tipo, cidade, estado)
                    SELECT p.comprador_id, 'ENTREGA', %s, %s FROM public.pedido p
                    WHERE p.id = %s AND p.endereco_destino_id IS NULL AND NOT EXISTS (
                        SELECT 1 FROM public.endereco e
                        WHERE e.empresa_id = p.comprador_id AND lower(e.cidade) = lower(%s) AND e.estado = %s)
                """, (*destino, pedido_id, *destino))
                self._executar("""
                    UPDATE public.pedido SET endereco_destino_id = COALESCE(endereco_destino_id, (
                        SELECT id FROM public.endereco
                        WHERE empresa_id = public.pedido.comprador_id AND lower(cidade) = lower(%s) AND estado = %s
                        ORDER BY principal DESC NULLS LAST, id LIMIT 1))
                    WHERE id = %s
                """, (*destino, pedido_id))
        elif pedido["compradorId"] is not None:
            # Venda: o pedido sai do temporário para public.pedido com o mesmo id e leva o histórico.
            self._executar("""
                INSERT INTO public.pedido (id, negociacao_id, comprador_id, fornecedor_id, produto_id, quantidade,
                  valor_unitario, valor_total, status, data_criacao)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """, (pedido_id, pedido["negociacaoId"], pedido["compradorId"], pedido["fornecedorId"],
                  pedido["produtoId"], int(pedido["quantidade"]), pedido["valorUnitario"], pedido["valorTotal"],
                  pedido["status"], pedido["criadoEm"]))
            self._executar("""
                INSERT INTO pedidos.pedido_historico (pedido_id, versao, status_anterior, status, reserva_situacao,
                  origem, motivo, event_id, usuario, correlation_id, ocorrido_em)
                SELECT pedido_id::uuid, (detalhe->>'versao')::int, detalhe->>'statusAnterior', detalhe->>'status',
                       detalhe->>'reservaSituacao', detalhe->>'origem', detalhe->>'motivo',
                       (detalhe->>'eventId')::uuid, detalhe->>'usuario', detalhe->>'correlationId',
                       (detalhe->>'ocorridoEm')::timestamptz
                FROM pedidos.audit_log WHERE acao = 'ESTADO_HISTORICO' AND pedido_id = %s ORDER BY id
            """, (pedido_id,))
            self._executar("DELETE FROM pedidos.pedido_temporario WHERE id = %s", (pedido_id,))
        elif pedido["status"] == "CANCELADO":
            self._executar("DELETE FROM pedidos.pedido_temporario WHERE id = %s", (pedido_id,))
        else:
            self._executar("""UPDATE pedidos.pedido_temporario SET status = %s, reserva_situacao = %s,
                              atualizado_em = %s WHERE id = %s""",
                           (pedido["status"], pedido["reservaSituacao"], pedido["atualizadoEm"], pedido_id))
        self._gravar_estado_pedido(pedido)

    @traduzir
    def listar_pedidos(self, empresa, escopo, status, negociacao_id, offset, limite):
        filtros, parametros = [], {"empresa": empresa, "status": status, "n": negociacao_id,
                                   "o": offset, "l": limite}
        if escopo == "BUYER":
            filtros.append("comprador_atual = %(empresa)s")
        elif escopo == "SUPPLIER":
            filtros.append("estado->>'fornecedorId' = %(empresa)s")
        elif escopo is not None:
            filtros.append("(comprador_atual = %(empresa)s OR estado->>'fornecedorId' = %(empresa)s)")
        if status:
            filtros.append("status_atual = %(status)s")
        onde = " WHERE " + " AND ".join(filtros) if filtros else ""
        consulta = _PEDIDOS.format(filtro="AND negociacao_id = %(n)s" if negociacao_id else "") + onde
        total = self._um(f"SELECT count(*) AS n FROM ({consulta}) filtrado", parametros)["n"]
        linhas = self._todos(consulta + " ORDER BY estado->>'criadoEm' DESC, pedido_id DESC OFFSET %(o)s LIMIT %(l)s",
                             parametros)
        return [_pedido(linha) for linha in linhas], total

    # ------------------------------------------------------------ histórico e auditoria

    @traduzir
    def registrar_historico(self, item):
        if not self._oficial(item["pedidoId"]):
            self._estado(ESTADO_HISTORICO, item, item["pedidoId"])
            return
        self._executar("""
            INSERT INTO pedidos.pedido_historico (pedido_id, versao, status_anterior, status, reserva_situacao,
              origem, motivo, event_id, usuario, correlation_id, ocorrido_em)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """, (item["pedidoId"], item["versao"], item["statusAnterior"], item["status"], item["reservaSituacao"],
              item["origem"], item["motivo"], item["eventId"], item["usuario"], item["correlationId"],
              item["ocorridoEm"]))

    @traduzir
    def listar_historico(self, pedido_id, offset, limite):
        if _uuid(pedido_id) is None:
            return [], 0
        if self._oficial(pedido_id):
            itens = [dict(linha) for linha in self._todos("""
                SELECT pedido_id::text AS "pedidoId", versao, status_anterior AS "statusAnterior", status,
                       reserva_situacao AS "reservaSituacao", origem, motivo, event_id::text AS "eventId", usuario,
                       correlation_id AS "correlationId", ocorrido_em AS "ocorridoEm"
                FROM pedidos.pedido_historico WHERE pedido_id = %s ORDER BY versao
            """, (pedido_id,))]
        else:
            linhas = self._todos("""SELECT detalhe FROM pedidos.audit_log
                                    WHERE acao = 'ESTADO_HISTORICO' AND pedido_id = %s""", (pedido_id,))
            itens = sorted(({**linha["detalhe"], "ocorridoEm": _instante(linha["detalhe"]["ocorridoEm"])}
                            for linha in linhas), key=lambda h: h["versao"])
        return itens[offset:offset + limite], len(itens)

    @traduzir
    def registrar_auditoria(self, registro):
        self._executar("""
            INSERT INTO pedidos.audit_log (acao, instante, detalhe, pedido_id, negociacao_id, usuario, empresa,
              event_id, correlation_id)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """, (registro["acao"], registro["instante"], jsonb(registro["detalhe"]), registro.get("pedidoId"),
              registro.get("negociacaoId"), registro.get("usuario"), registro.get("empresa"),
              registro.get("eventId"), registro.get("correlationId")))

    # ------------------------------------------------------------ frete (Logística não usa public.solicitacao_frete)

    @traduzir
    def obter_solicitacao(self, solicitacao_frete_id):
        achado = self._ultimo((ESTADO_SOLICITACAO,), "detalhe->>'solicitacaoFreteId' = %s", (solicitacao_frete_id,))
        return achado[1] if achado else None

    @traduzir
    def salvar_solicitacao(self, s):
        self._estado(ESTADO_SOLICITACAO, s, s["pedidoId"])

    @traduzir
    def salvar_entrega_pendente(self, e):
        self._estado(ESTADO_ENTREGA, e, e["pedidoId"])

    @traduzir
    def listar_entregas_pendentes(self, pedido_id, limite, apos=None):
        momento, pedido, entrega = apos if apos else (None, None, None)
        linhas = self._todos("""
            WITH ultimo AS (
                SELECT DISTINCT ON (pedido_id, detalhe->>'entregaId') acao, detalhe
                FROM pedidos.audit_log WHERE acao IN ('ESTADO_ENTREGA_PENDENTE', 'ESTADO_ENTREGA_REMOVIDA')
                  AND (%(p)s::text IS NULL OR pedido_id = %(p)s)
                ORDER BY pedido_id, detalhe->>'entregaId', id DESC
            ), entrega AS (
                SELECT detalhe, (detalhe->>'recebidoEm')::timestamptz AS recebido_em,
                       detalhe->>'pedidoId' AS pedido_id, detalhe->>'entregaId' AS entrega_id
                FROM ultimo WHERE acao = 'ESTADO_ENTREGA_PENDENTE'
            )
            SELECT detalhe FROM entrega
            WHERE %(a)s::timestamptz IS NULL OR (recebido_em, pedido_id, entrega_id) >
                  (%(a)s::timestamptz, %(i)s::text, %(e)s::text)
            ORDER BY recebido_em, pedido_id, entrega_id LIMIT %(l)s
        """, {"p": pedido_id, "l": limite, "a": momento, "i": pedido, "e": entrega})
        return [{**linha["detalhe"], "entregueEm": _instante(linha["detalhe"]["entregueEm"]),
                 "recebidoEm": _instante(linha["detalhe"]["recebidoEm"])} for linha in linhas]

    @traduzir
    def remover_entrega_pendente(self, pedido_id, entrega_id):
        self._estado(ESTADO_ENTREGA_REMOVIDA, {"pedidoId": pedido_id, "entregaId": entrega_id}, pedido_id)

    # ------------------------------------------------------------ idempotência HTTP

    @traduzir
    def obter_idempotencia(self, escopo):
        linha = self._um("SELECT * FROM pedidos.idempotency_keys WHERE escopo=%s FOR UPDATE", (escopo,))
        if linha is None:
            return None
        return {"hash": linha["hash"], "status": linha["status"], "corpo": linha["corpo"],
                "expiraEm": linha["expira_em"]}

    @traduzir
    def salvar_idempotencia(self, escopo, registro):
        self._executar("""
            INSERT INTO pedidos.idempotency_keys (escopo, hash, status, corpo, expira_em) VALUES (%s,%s,%s,%s,%s)
            ON CONFLICT (escopo) DO UPDATE SET hash=EXCLUDED.hash, status=EXCLUDED.status, corpo=EXCLUDED.corpo,
              expira_em=EXCLUDED.expira_em
        """, (escopo, registro["hash"], registro["status"], jsonb(registro["corpo"]), registro["expiraEm"]))

    # ------------------------------------------------------------ outbox (usada pelo adaptador Kafka)

    @traduzir
    def gravar_outbox(self, topico, chave, envelope):
        versao = envelope["payload"].get("versao", 1)
        self.conexao_atual().execute("""
            INSERT INTO pedidos.outbox (event_id, topico, chave, envelope, pedido_id, versao)
            VALUES (%s,%s,%s,%s,%s,%s)
        """, (envelope["eventId"], topico, chave, jsonb(envelope), chave, versao))

    @traduzir
    def proximo_outbox(self):
        """Registro pendente mais antigo cuja versão anterior do mesmo pedido já foi confirmada."""
        return self._um("""
            SELECT o.event_id, o.topico, o.chave, o.envelope, o.tentativas FROM pedidos.outbox o
            WHERE o.confirmado_em IS NULL AND o.proximo_envio <= now()
              AND NOT EXISTS (SELECT 1 FROM pedidos.outbox a WHERE a.pedido_id = o.pedido_id
                              AND a.versao < o.versao AND a.confirmado_em IS NULL)
            ORDER BY o.criado_em, o.versao LIMIT 1 FOR UPDATE SKIP LOCKED
        """)

    @traduzir
    def confirmar_outbox(self, event_id):
        self._executar("UPDATE pedidos.outbox SET confirmado_em=now() WHERE event_id=%s", (event_id,))

    @traduzir
    def reagendar_outbox(self, event_id, segundos):
        self._executar("""UPDATE pedidos.outbox SET tentativas=tentativas+1,
                          proximo_envio=now() + %s * interval '1 second' WHERE event_id=%s""", (segundos, event_id))

    @traduzir
    def estado_outbox(self):
        linha = self._um("""SELECT count(*) AS n, COALESCE(EXTRACT(EPOCH FROM now() - min(criado_em)), 0) AS idade
                            FROM pedidos.outbox WHERE confirmado_em IS NULL""")
        return linha["n"], float(linha["idade"])
