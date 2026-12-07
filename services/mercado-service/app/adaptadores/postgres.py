"""`MercadoRepositorio` real (DG-73): psycopg 3, pool de até 5 conexões, role `svc_mercado`.

Lê do `public` do Banco (DR-BD-002, zzMaverick/BDSD) as tabelas dos outros serviços, gravadas pelos donos antes de
publicar os eventos, e grava só a sua tabela, `public.mercado` (BDSD#12):
- `public.produto`: nome e `unidade_medida`; produto com unidade fora do contrato não existe para o Mercado;
- `public.fornecimento`: a oferta (preço com 2 casas, como na API; disponível 0 quando `ativo` é falso);
- `public.demanda`: a demanda do comprador; `data_limite` (DATE) vale até o fim do dia, em UTC;
- `public.endereco`: o endereço principal da empresa é a origem da oferta e o destino da demanda, como no
  Fornecimento;
- `public.mercado`: uma linha por oferta em cada negociação (e no lote em formação), com o estado do Mercado.
"""
import logging
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, time, timezone
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool, PoolTimeout

from app.contratos import UNIDADES
from app.portas import RepositorioIndisponivel

log = logging.getLogger("app.adaptadores.postgres")

SQLSTATE_INDISPONIVEL = {"57P01", "57P02", "57P03"}
Q2 = Decimal("0.01")
Q4 = Decimal("0.0001")
FIM_DO_DIA = time(23, 59, 59)

# /health/ready: as cinco tabelas existem, a role lê todas e grava em public.mercado
PRONTIDAO = [
    "SELECT 1 FROM public.produto, public.fornecimento, public.endereco, public.demanda, public.mercado LIMIT 0",
    "SELECT has_table_privilege('public.mercado', 'INSERT') AND has_table_privilege('public.mercado', 'UPDATE') "
    "AND has_table_privilege('public.mercado', 'DELETE') AS grava",
]


def _endereco(empresa: str) -> str:
    """Endereço principal da empresa, como o Fornecimento usa para a origem da oferta."""
    return (f"LEFT JOIN LATERAL (SELECT cidade, estado FROM public.endereco WHERE empresa_id = {empresa} "
            f"AND principal ORDER BY id LIMIT 1)")


PRODUTO = """
    SELECT p.id::text AS produto_id, p.nome, p.unidade_medida AS unidade
    FROM public.produto p
    WHERE p.id = %(id)s AND p.unidade_medida = ANY(%(unidades)s)
"""

OFERTA = f"""
    SELECT f.id::text AS fornecimento_id, f.fornecedor_id::text AS fornecedor_id, f.produto_id::text AS produto_id,
           p.unidade_medida AS unidade, f.preco_unitario AS preco,
           CASE WHEN f.ativo THEN f.quantidade_disponivel ELSE 0 END AS quantidade_disponivel, e.cidade, e.estado
    FROM public.fornecimento f
    JOIN public.produto p ON p.id = f.produto_id AND p.unidade_medida = ANY(%(unidades)s)
    {_endereco("f.fornecedor_id")} e ON TRUE
"""

DEMANDA = f"""
    SELECT d.id::text AS demanda_id, d.comprador_id::text AS comprador_id, d.produto_id::text AS produto_id,
           p.unidade_medida AS unidade, d.tipo_demanda, d.status, d.quantidade_desejada, d.preco_maximo,
           d.data_limite, d.data_criacao, e.cidade, e.estado
    FROM public.demanda d
    JOIN public.produto p ON p.id = d.produto_id AND p.unidade_medida = ANY(%(unidades)s)
    {_endereco("d.comprador_id")} e ON TRUE
"""

LINHA = f"""
    SELECT m.id::text AS linha_id, m.negociacao_id::text AS negociacao_id, m.produto_id::text AS produto_id,
           m.fornecimento_id::text AS fornecimento_id, m.demanda_id::text AS demanda_id, m.modo, m.status,
           m.quantidade, m.preco_unitario, m.participacao, m.duracao_horas, m.data_criacao,
           f.fornecedor_id::text AS fornecedor_id, d.comprador_id::text AS comprador_id, e.cidade, e.estado
    FROM public.mercado m
    JOIN public.fornecimento f ON f.id = m.fornecimento_id
    LEFT JOIN public.demanda d ON d.id = m.demanda_id
    {_endereco("f.fornecedor_id")} e ON TRUE
"""

FILTROS_LINHA = {"produto_id": "m.produto_id", "negociacao_id": "m.negociacao_id", "demanda_id": "m.demanda_id",
                 "fornecimento_id": "m.fornecimento_id"}

NEGOCIACOES = """
    WITH n AS (
        SELECT m.negociacao_id, min(m.modo) AS modo, min(m.data_criacao) AS definida_em,
               CASE WHEN bool_or(m.status = 'ABERTO') THEN 'ABERTA'
                    WHEN bool_or(m.status = 'ENCERRADO') THEN 'CONCLUIDA' ELSE 'SEM_ACORDO' END AS situacao,
               coalesce(bool_or(d.comprador_id = %(empresa)s), FALSE) AS do_comprador,
               bool_or(f.fornecedor_id = %(empresa)s) AS do_fornecedor
        FROM public.mercado m
        JOIN public.fornecimento f ON f.id = m.fornecimento_id
        LEFT JOIN public.demanda d ON d.id = m.demanda_id
        WHERE m.status <> 'FORMACAO'
        GROUP BY m.negociacao_id
    )
    SELECT {colunas} FROM n
    WHERE (n.modo = 'LEILAO_DIRETO' OR (%(escopo)s = 'BUYER' AND n.do_comprador)
           OR (%(escopo)s = 'SUPPLIER' AND n.do_fornecedor))
      AND (%(modo)s::text IS NULL OR n.modo = %(modo)s) AND (%(situacao)s::text IS NULL OR n.situacao = %(situacao)s)
"""


def indisponivel(exc: BaseException) -> bool:
    """Falhas de conexão (§5.1): SQLSTATE da classe 08, 57P01 a 57P03, `PoolTimeout` e erro operacional sem
    SQLSTATE (conexão perdida no meio do comando)."""
    if isinstance(exc, PoolTimeout):
        return True
    if isinstance(exc, psycopg.Error):
        estado = exc.sqlstate
        if estado is None:
            return isinstance(exc, psycopg.OperationalError)
        return estado.startswith("08") or estado in SQLSTATE_INDISPONIVEL
    return False


def _uuid(valor) -> UUID | None:
    """Os IDs do public são UUID; um ID que não é UUID não existe."""
    try:
        return UUID(str(valor))
    except (ValueError, TypeError, AttributeError):
        return None


def _local(linha) -> dict | None:
    cidade, uf = (linha["cidade"] or "").strip(), (linha["estado"] or "").strip()
    return {"cidade": cidade, "uf": uf.upper()} if cidade and uf else None


def _dinheiro(valor) -> Decimal | None:
    return None if valor is None else Decimal(valor).quantize(Q2, rounding=ROUND_HALF_UP)


def _quantidade(valor) -> Decimal:
    return Decimal(valor).quantize(Q2)


def fim_do_dia(data) -> datetime | None:
    """`data_limite` é DATE: a demanda vale até o último segundo do dia, em UTC (DG-73)."""
    if data is None:
        return None
    if isinstance(data, datetime):
        return data.astimezone(timezone.utc)
    return datetime.combine(data, FIM_DO_DIA, tzinfo=timezone.utc)


def _produto(linha) -> dict:
    return {"produtoId": linha["produto_id"], "nome": linha["nome"], "unidade": linha["unidade"]}


def _oferta(linha) -> dict:
    return {
        "fornecimentoId": linha["fornecimento_id"], "fornecedorId": linha["fornecedor_id"],
        "produtoId": linha["produto_id"], "unidade": linha["unidade"], "preco": _dinheiro(linha["preco"]),
        "quantidadeDisponivel": _quantidade(linha["quantidade_disponivel"]), "origem": _local(linha),
    }


def _demanda(linha) -> dict:
    return {
        "demandaId": linha["demanda_id"], "compradorId": linha["comprador_id"], "produtoId": linha["produto_id"],
        "unidade": linha["unidade"], "tipo": linha["tipo_demanda"], "status": linha["status"],
        "quantidade": _quantidade(linha["quantidade_desejada"]), "precoMaximo": _dinheiro(linha["preco_maximo"]),
        "destino": _local(linha), "prazoDesejado": fim_do_dia(linha["data_limite"]),
        "recebidaEm": linha["data_criacao"],
    }


def _linha(linha) -> dict:
    participacao = linha["participacao"]
    return {
        "linhaId": linha["linha_id"], "negociacaoId": linha["negociacao_id"], "produtoId": linha["produto_id"],
        "fornecimentoId": linha["fornecimento_id"], "demandaId": linha["demanda_id"], "modo": linha["modo"],
        "status": linha["status"], "quantidade": _quantidade(linha["quantidade"]),
        "precoUnitario": _dinheiro(linha["preco_unitario"]),
        "participacao": None if participacao is None else Decimal(participacao).quantize(Q4),
        "duracaoHoras": linha["duracao_horas"], "criadaEm": linha["data_criacao"],
        "fornecedorId": linha["fornecedor_id"], "compradorId": linha["comprador_id"], "origem": _local(linha),
    }


def _gravavel(linha: dict) -> dict:
    return {
        "id": _uuid(linha["linhaId"]), "negociacao_id": _uuid(linha["negociacaoId"]),
        "produto_id": _uuid(linha["produtoId"]), "fornecimento_id": _uuid(linha["fornecimentoId"]),
        "demanda_id": _uuid(linha["demandaId"]) if linha["demandaId"] is not None else None,
        "modo": linha["modo"], "status": linha["status"], "quantidade": int(linha["quantidade"]),
        "preco_unitario": linha["precoUnitario"], "participacao": linha["participacao"],
        "duracao_horas": linha["duracaoHoras"], "data_criacao": linha["criadaEm"],
    }


class RepositorioPostgres:
    def __init__(self, dsn: str):
        self.pool = ConnectionPool(
            dsn, open=False, min_size=1, max_size=5, timeout=2, name="mercado",
            kwargs={"row_factory": dict_row, "connect_timeout": 3, "options": "-c TimeZone=UTC"},
        )
        self._conexao: ContextVar = ContextVar("mercado_conexao", default=None)

    # ------------------------------------------------------------ transação e saúde

    def conexao_atual(self):
        return self._conexao.get()

    @contextmanager
    def transacao(self):
        if self._conexao.get() is not None:
            raise RuntimeError("Transação aninhada")
        try:
            with self.pool.connection() as conexao:
                marca = self._conexao.set(conexao)
                try:
                    with conexao.transaction():
                        yield
                finally:
                    self._conexao.reset(marca)
        except (psycopg.Error, PoolTimeout) as exc:
            if indisponivel(exc):
                raise RepositorioIndisponivel(str(exc)) from exc
            raise

    def disponivel(self) -> bool:
        try:
            with self.pool.connection(timeout=2) as conexao:
                conexao.execute(PRONTIDAO[0])
                linha = conexao.execute(PRONTIDAO[1]).fetchone()
            return bool(linha and linha["grava"])
        except Exception:
            return False

    def _sql(self, comando, parametros=()):
        conexao = self._conexao.get()
        if conexao is None:
            raise RuntimeError("Repositório usado fora de transação")
        try:
            return conexao.execute(comando, parametros)
        except (psycopg.Error, PoolTimeout) as exc:
            if indisponivel(exc):
                raise RepositorioIndisponivel(str(exc)) from exc
            raise

    def bloquear_produto(self, produto_id):
        # Serializa entre as réplicas tudo o que muda as linhas do produto, até o fim da transação.
        self._sql("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", ("mercado.produto:" + produto_id,))

    # ------------------------------------------------------------ public dos outros serviços

    def obter_produto(self, produto_id):
        uid = _uuid(produto_id)
        if uid is None:
            return None
        linha = self._sql(PRODUTO, {"id": uid, "unidades": list(UNIDADES)}).fetchone()
        return None if linha is None else _produto(linha)

    def obter_oferta(self, fornecimento_id):
        uid = _uuid(fornecimento_id)
        if uid is None:
            return None
        linha = self._sql(OFERTA + " WHERE f.id = %(id)s", {"id": uid, "unidades": list(UNIDADES)}).fetchone()
        return None if linha is None else _oferta(linha)

    def listar_ofertas_do_produto(self, produto_id):
        uid = _uuid(produto_id)
        if uid is None:
            return []
        linhas = self._sql(OFERTA + " WHERE f.produto_id = %(id)s ORDER BY f.id",
                           {"id": uid, "unidades": list(UNIDADES)}).fetchall()
        return [_oferta(linha) for linha in linhas]

    def obter_demanda(self, demanda_id):
        uid = _uuid(demanda_id)
        if uid is None:
            return None
        linha = self._sql(DEMANDA + " WHERE d.id = %(id)s", {"id": uid, "unidades": list(UNIDADES)}).fetchone()
        return None if linha is None else _demanda(linha)

    def listar_demandas_ativas(self, produto_id):
        uid = _uuid(produto_id)
        if uid is None:
            return []
        linhas = self._sql(DEMANDA + " WHERE d.produto_id = %(id)s AND d.status = 'ATIVA' "
                           "AND coalesce(d.tipo_demanda, 'UNICA') <> 'RECORRENTE' ORDER BY d.data_criacao, d.id",
                           {"id": uid, "unidades": list(UNIDADES)}).fetchall()
        return [_demanda(linha) for linha in linhas]

    def listar_produtos_ativos(self):
        linhas = self._sql(
            "SELECT produto_id::text AS produto_id FROM public.demanda WHERE status = 'ATIVA' "
            "AND coalesce(tipo_demanda, 'UNICA') <> 'RECORRENTE' "
            "UNION SELECT produto_id::text FROM public.mercado WHERE modo = 'LEILAO_DIRETO' ORDER BY 1").fetchall()
        return [linha["produto_id"] for linha in linhas]

    # ------------------------------------------------------------ public.mercado

    def listar_linhas(self, *, produto_id=None, negociacao_id=None, demanda_id=None, fornecimento_id=None,
                      status=None):
        filtros, parametros = [], {}
        for nome, valor in (("produto_id", produto_id), ("negociacao_id", negociacao_id),
                            ("demanda_id", demanda_id), ("fornecimento_id", fornecimento_id)):
            if valor is None:
                continue
            uid = _uuid(valor)
            if uid is None:
                return []
            filtros.append(f"{FILTROS_LINHA[nome]} = %({nome})s")
            parametros[nome] = uid
        if status is not None:
            filtros.append("m.status = ANY(%(status)s)")
            parametros["status"] = list(status)
        onde = f" WHERE {' AND '.join(filtros)}" if filtros else ""
        linhas = self._sql(LINHA + onde + " ORDER BY m.negociacao_id, m.fornecimento_id", parametros).fetchall()
        return [_linha(linha) for linha in linhas]

    def listar_produtos_em_formacao(self):
        linhas = self._sql("SELECT DISTINCT produto_id::text AS produto_id FROM public.mercado "
                           "WHERE status = 'FORMACAO' ORDER BY 1").fetchall()
        return [linha["produto_id"] for linha in linhas]

    def listar_negociacoes(self, empresa, escopo, modo, situacao, offset, limite):
        parametros = {"empresa": _uuid(empresa), "escopo": escopo, "modo": modo, "situacao": situacao,
                      "offset": offset, "limite": limite}
        total = self._sql(NEGOCIACOES.format(colunas="count(*) AS total"), parametros).fetchone()["total"]
        ids = [linha["negociacao_id"] for linha in self._sql(
            NEGOCIACOES.format(colunas="n.negociacao_id") +
            " ORDER BY n.definida_em DESC, n.negociacao_id DESC LIMIT %(limite)s OFFSET %(offset)s",
            parametros).fetchall()]
        if not ids:
            return [], total
        linhas = self._sql(LINHA + " WHERE m.negociacao_id = ANY(%(ids)s) ORDER BY m.negociacao_id, m.fornecimento_id",
                           {"ids": ids}).fetchall()
        por_negociacao: dict[str, list] = {}
        for linha in linhas:
            por_negociacao.setdefault(linha["negociacao_id"], []).append(_linha(linha))
        return [por_negociacao[str(i)] for i in ids if str(i) in por_negociacao], total

    def inserir_linha(self, linha):
        dados = _gravavel(linha)
        colunas = list(dados)
        self._sql(f"INSERT INTO public.mercado ({', '.join(colunas)}) "
                  f"VALUES ({', '.join(f'%({c})s' for c in colunas)})", dados)

    def atualizar_linha(self, linha):
        dados = _gravavel(linha)
        alterar = [c for c in dados if c != "id"]
        self._sql(f"UPDATE public.mercado SET {', '.join(f'{c} = %({c})s' for c in alterar)} WHERE id = %(id)s",
                  dados)

    def remover_linha(self, linha_id):
        self._sql("DELETE FROM public.mercado WHERE id = %s", (_uuid(linha_id),))
