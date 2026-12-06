import re
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import timedelta
from uuid import UUID

from psycopg import Error as ErroPostgres
from psycopg import OperationalError
from psycopg.rows import dict_row
from psycopg.types.json import set_json_loads
from psycopg_pool import ConnectionPool, PoolTimeout

from app.jsonio import dumps, loads
from app.portas import RepositorioIndisponivel


def configurar(conexao):
    # JSONB lido com Decimal, para o valor monetário não virar float
    set_json_loads(loads, conexao)


class Postgres:
    def __init__(self, dsn):
        self.pool = ConnectionPool(
            dsn, min_size=1, max_size=5, timeout=2, open=True, name="negociacao", configure=configurar,
            kwargs={"row_factory": dict_row, "connect_timeout": 3},
        )
        self._conexao = ContextVar("conexao_negociacao", default=None)

    @contextmanager
    def transacao(self):
        try:
            # o pool faz commit ao sair sem exceção e rollback com exceção
            with self.pool.connection() as conn:
                marca = self._conexao.set(conn)
                try:
                    yield
                finally:
                    self._conexao.reset(marca)
        except (OperationalError, PoolTimeout) as exc:
            raise RepositorioIndisponivel() from exc

    def conexao(self):
        conn = self._conexao.get()
        if conn is None:
            raise RuntimeError("Uso do banco fora de repositorio.transacao()")
        return conn

    def disponivel(self):
        try:
            with self.pool.connection() as conn:
                # falha se alguma tabela ainda não existe ou o usuário não tem acesso a ela
                conn.execute("SELECT 1 FROM public.processo_negociacao, public.negociacao_detalhe, "
                             "public.negociacao_oferta_leilao, public.negociacao_lance, public.negociacao_proposta, "
                             "public.negociacao_idempotency_keys, public.negociacao_processed_events, "
                             "public.negociacao_outbox LIMIT 0")
                return True
        except (ErroPostgres, PoolTimeout):
            return False

    def fechar(self):
        self.pool.close()

    # consumo idempotente

    def evento_processado(self, source, event_id):
        return self.conexao().execute(
            "SELECT 1 FROM public.negociacao_processed_events WHERE source = %s AND event_id = %s", (source, event_id),
        ).fetchone() is not None

    def registrar_evento_processado(self, source, event_id, topico):
        self.conexao().execute(
            "INSERT INTO public.negociacao_processed_events (source, event_id, topico) VALUES (%s, %s, %s)",
            (source, event_id, topico),
        )

    # negociações

    def inserir_negociacao(self, negociacao):
        self._inserir("processo_negociacao", PROCESSO, negociacao)
        self._inserir("negociacao_detalhe", DETALHE, negociacao)

    def obter_negociacao(self, negociacao_id, bloquear=False):
        linha = self.conexao().execute(
            "SELECT * FROM public.processo_negociacao JOIN public.negociacao_detalhe USING (id) WHERE id = %s"
            + (" FOR UPDATE" if bloquear else ""),
            (negociacao_id,),
        ).fetchone()
        return None if linha is None else _campos(NEGOCIACAO, linha)

    def atualizar_negociacao(self, negociacao):
        for tabela, colunas in (("processo_negociacao", PROCESSO), ("negociacao_detalhe", DETALHE)):
            campos = [campo for campo in colunas if campo != "negociacaoId"]
            self.conexao().execute(
                f"UPDATE public.{tabela} SET {', '.join(f'{colunas[c]} = %s' for c in campos)} WHERE id = %s",
                [negociacao[campo] for campo in campos] + [negociacao["negociacaoId"]],
            )

    def listar_negociacoes(self, empresa, escopo, modo, status, offset, limite):
        filtro = """
            FROM public.processo_negociacao JOIN public.negociacao_detalhe USING (id)
            WHERE (modo = 'LEILAO_DIRETO' OR (%(escopo)s::text = 'BUYER' AND comprador_id = %(empresa)s)
                   OR (%(escopo)s::text = 'SUPPLIER' AND fornecedor_id = %(empresa)s))
              AND (%(modo)s::text IS NULL OR modo = %(modo)s)
              AND (%(status)s::text IS NULL OR status = %(status)s)
        """
        parametros = {"empresa": empresa, "escopo": escopo, "modo": modo, "status": status,
                      "offset": offset, "limite": limite}
        conn = self.conexao()
        linhas = conn.execute(f"SELECT * {filtro} ORDER BY criado_em DESC, id DESC OFFSET %(offset)s LIMIT %(limite)s",
                              parametros).fetchall()
        total = conn.execute(f"SELECT count(*) AS total {filtro}", parametros).fetchone()["total"]
        return [_campos(NEGOCIACAO, linha) for linha in linhas], total

    def listar_vencidas(self, agora, limite):
        linhas = self.conexao().execute("""
            SELECT id FROM public.processo_negociacao JOIN public.negociacao_detalhe USING (id)
            WHERE (modo = 'LEILAO_DIRETO' AND status IN ('AGUARDANDO_RESERVAS', 'ABERTO') AND data_fim <= %(agora)s)
               OR (modo = 'VENDA_DIRETA' AND status = 'ABERTO' AND expira_em <= %(agora)s)
            ORDER BY coalesce(data_fim, expira_em), id
            LIMIT %(limite)s
        """, {"agora": agora, "limite": limite}).fetchall()
        return [str(linha["id"]) for linha in linhas]

    # ofertas do leilão

    def inserir_oferta_leilao(self, oferta):
        self._inserir("negociacao_oferta_leilao", OFERTA_LEILAO, oferta)

    def listar_ofertas_leilao(self, negociacao_id):
        linhas = self.conexao().execute(
            "SELECT * FROM public.negociacao_oferta_leilao WHERE negociacao_id = %s ORDER BY ordem", (negociacao_id,),
        ).fetchall()
        return [_campos(OFERTA_LEILAO, linha) for linha in linhas]

    def atualizar_oferta_leilao(self, oferta):
        chave = ("negociacaoId", "fornecimentoId")
        campos = [campo for campo in OFERTA_LEILAO if campo not in chave]
        self.conexao().execute(
            f"UPDATE public.negociacao_oferta_leilao SET {', '.join(f'{OFERTA_LEILAO[c]} = %s' for c in campos)} "
            "WHERE negociacao_id = %s AND fornecimento_id = %s",
            [oferta[campo] for campo in campos] + [oferta[campo] for campo in chave],
        )

    # lances e propostas

    def inserir_lance(self, lance):
        self._inserir("negociacao_lance", LANCE, lance)

    def listar_lances(self, negociacao_id, offset, limite):
        return self._listar_por_sequencia("negociacao_lance", LANCE, negociacao_id, offset, limite)

    def inserir_proposta(self, proposta):
        self._inserir("negociacao_proposta", PROPOSTA, proposta)

    def listar_propostas(self, negociacao_id, offset, limite):
        return self._listar_por_sequencia("negociacao_proposta", PROPOSTA, negociacao_id, offset, limite)

    def _listar_por_sequencia(self, tabela, colunas, negociacao_id, offset, limite):
        conn = self.conexao()
        linhas = conn.execute(
            f"SELECT * FROM public.{tabela} WHERE negociacao_id = %s ORDER BY sequencia OFFSET %s LIMIT %s",
            (negociacao_id, offset, limite),
        ).fetchall()
        total = conn.execute(f"SELECT count(*) AS total FROM public.{tabela} WHERE negociacao_id = %s",
                             (negociacao_id,)).fetchone()["total"]
        return [_campos(colunas, linha) for linha in linhas], total

    # idempotência HTTP

    def obter_idempotencia(self, escopo):
        linha = self.conexao().execute(
            "SELECT * FROM public.negociacao_idempotency_keys WHERE escopo = %s", (escopo,),
        ).fetchone()
        if linha is None:
            return None
        registro = _campos(IDEMPOTENCIA, linha)
        return {**registro, "corpo": loads(registro["corpo"])}

    def salvar_idempotencia(self, escopo, registro):
        self.conexao().execute(
            "INSERT INTO public.negociacao_idempotency_keys (escopo, hash_corpo, status, corpo, location, criado_em) "
            "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (escopo) DO UPDATE SET hash_corpo = EXCLUDED.hash_corpo, "
            "status = EXCLUDED.status, corpo = EXCLUDED.corpo, location = EXCLUDED.location, "
            "criado_em = EXCLUDED.criado_em",
            (escopo, registro["hashCorpo"], registro["status"], dumps(registro["corpo"]),
             registro["location"], registro["criadoEm"]),
        )

    # expurgo

    def expurgar(self, agora):
        consultas = (
            (
                "DELETE FROM public.negociacao_idempotency_keys WHERE ctid IN ("
                "SELECT ctid FROM public.negociacao_idempotency_keys WHERE criado_em < %s LIMIT 1000)",
                # a janela de validade da chave de idempotência HTTP é de 24 h
                agora - timedelta(hours=24),
            ),
            (
                "DELETE FROM public.negociacao_processed_events WHERE ctid IN ("
                "SELECT ctid FROM public.negociacao_processed_events WHERE processado_em < %s LIMIT 1000)",
                # os tópicos retêm mensagens por 7 dias; apagar antes permitiria reprocessar uma reentrega
                agora - timedelta(days=8),
            ),
            (
                "DELETE FROM public.negociacao_outbox WHERE ctid IN ("
                "SELECT ctid FROM public.negociacao_outbox "
                "WHERE confirmado_em IS NOT NULL AND confirmado_em < %s LIMIT 1000)",
                # eventos confirmados há mais de 24 h já foram entregues; pendentes nunca saem
                agora - timedelta(hours=24),
            ),
        )
        total = 0
        for sql, limite in consultas:
            while True:
                # lotes de 1000 em transações curtas evitam locks longos nas tabelas
                with self.transacao():
                    removidas = self.conexao().execute(sql, (limite,)).rowcount
                total += removidas
                if removidas < 1000:
                    break
        return total

    def _inserir(self, tabela, colunas, registro):
        self.conexao().execute(
            f"INSERT INTO public.{tabela} ({', '.join(colunas.values())}) "
            f"VALUES ({', '.join(['%s'] * len(colunas))})",
            [registro[campo] for campo in colunas],
        )


def _colunas(campos, especiais):
    """Atributo do §6.1 (camelCase) → coluna (snake_case)."""
    return {campo: especiais.get(campo) or re.sub(r"([A-Z])", r"_\1", campo).lower() for campo in campos.split()}


NEGOCIACAO = _colunas("""
    negociacaoId modo status produtoId dataInicio dataFim quantidadeTotal precoInicial incrementoMinimo
    incrementoMinimoPercentual melhorLanceId totalLances compradorId fornecimentoId fornecedorId quantidade
    precoOferta precoAtual vez compraImediata expiraEm reservaSituacao pedidoId totalPropostas correlationId
    criadoEm encerradoEm
""", {"negociacaoId": "id", "precoInicial": "valor_reserva"})
LANCE = _colunas("lanceId negociacaoId compradorId usuarioId valor demandaId sequencia criadoEm",
                 {"lanceId": "id"})
PROPOSTA = _colunas("propostaId negociacaoId autor empresaId precoUnitario sequencia criadoEm",
                    {"propostaId": "id"})
IDEMPOTENCIA = _colunas("hashCorpo status corpo location criadoEm", {})

# colunas que public.processo_negociacao (do Banco) tem; as demais ficam em negociacao_detalhe, com o mesmo id
PROCESSO = {campo: NEGOCIACAO[campo]
            for campo in "negociacaoId modo status produtoId dataInicio dataFim precoInicial".split()}
DETALHE = {campo: coluna for campo, coluna in NEGOCIACAO.items() if campo == "negociacaoId" or campo not in PROCESSO}

OFERTA_LEILAO = _colunas("""
    negociacaoId fornecimentoId fornecedorId quantidade precoUnitario valorItem participacao ordem situacao pedidoId
""", {})


def _campos(colunas, linha):
    # colunas uuid voltam como UUID; os IDs circulam como texto
    return {campo: str(linha[coluna]) if isinstance(linha[coluna], UUID) else linha[coluna]
            for campo, coluna in colunas.items()}
