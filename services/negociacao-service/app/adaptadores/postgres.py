import re
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import timedelta
from uuid import UUID

from psycopg import Error as ErroPostgres
from psycopg import OperationalError
from psycopg.errors import ForeignKeyViolation, InvalidTextRepresentation
from psycopg.rows import dict_row
from psycopg.types.json import set_json_loads
from psycopg_pool import ConnectionPool, PoolTimeout

from app.contratos import q2
from app.dominio import FINAIS, ErroNegocio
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
                             "public.negociacao_lance, public.negociacao_proposta, public.fornecimento, negociacao.negociacao, "
                             "negociacao.oferta_leilao, negociacao.idempotency_keys, negociacao.processed_events, "
                             "negociacao.outbox, fornecimentos.fornecimento_oferta LIMIT 0")
                return True
        except (ErroPostgres, PoolTimeout):
            return False

    def fechar(self):
        self.pool.close()

    # consumo idempotente

    def evento_processado(self, source, event_id):
        return self.conexao().execute(
            "SELECT 1 FROM negociacao.processed_events WHERE source = %s AND event_id = %s", (source, event_id),
        ).fetchone() is not None

    def registrar_evento_processado(self, source, event_id, topico):
        self.conexao().execute(
            "INSERT INTO negociacao.processed_events (source, event_id, topico) VALUES (%s, %s, %s)",
            (source, event_id, topico),
        )

    # negociações

    def inserir_negociacao(self, negociacao):
        processo, detalhe, interno = _gravadas(negociacao)
        self._inserir("public.processo_negociacao", {"id": negociacao["negociacaoId"], **processo})
        try:
            demanda = UUID(negociacao.get("demandaId"))
        except (TypeError, ValueError):
            demanda = None
        # shortcut: demanda fora de public.demanda (FK) fica nula e o comprador da direta fica em
        # negociacao.negociacao; quando o Mercado usar public.demanda, o comprador sai dela
        self.conexao().execute(
            f"INSERT INTO public.negociacao_detalhe (id, demanda_id, {', '.join(detalhe)}) "
            f"VALUES (%s, (SELECT id FROM public.demanda WHERE id = %s), {', '.join(['%s'] * len(detalhe))})",
            [negociacao["negociacaoId"], demanda, *detalhe.values()],
        )
        self._inserir("negociacao.negociacao", {"id": negociacao["negociacaoId"], **interno})
        if negociacao["modo"] == "VENDA_DIRETA":
            # a oferta da direta dentro desta negociação; os itens do leilão entram em inserir_oferta_leilao
            self._inserir("public.fornecimento", {
                "negociacao_id": negociacao["negociacaoId"], "fornecedor_id": negociacao["fornecedorId"],
                "produto_id": negociacao["produtoId"], "preco_unitario": negociacao["precoOferta"],
                "quantidade_disponivel": negociacao["quantidade"]})
            # de qual oferta do Fornecimento veio esta linha; a FK exige que a oferta exista em fornecimentos.oferta
            self.conexao().execute(
                "INSERT INTO fornecimentos.fornecimento_oferta (fornecimento_id, oferta_id, negociacao_id) "
                "SELECT id, %s, negociacao_id FROM public.fornecimento WHERE negociacao_id = %s",
                (negociacao["fornecimentoId"], negociacao["negociacaoId"]))

    def obter_negociacao(self, negociacao_id, bloquear=False):
        conn = self.conexao()
        if bloquear:
            # trava antes de ler: a leitura seguinte já vê os lances, as propostas e o schema negociacao de quem
            # segurava o bloqueio, e não os do instante em que a espera começou
            conn.execute("SELECT 1 FROM public.processo_negociacao WHERE id = %s FOR UPDATE", (negociacao_id,))
        linha = conn.execute(f"{NEGOCIACAO} WHERE id = %s", (negociacao_id,)).fetchone()
        return None if linha is None else _negociacao(linha)

    def atualizar_negociacao(self, negociacao):
        for tabela, valores in zip(("public.processo_negociacao", "public.negociacao_detalhe", "negociacao.negociacao"),
                                   _gravadas(negociacao)):
            self.conexao().execute(
                f"UPDATE {tabela} SET {', '.join(f'{coluna} = %s' for coluna in valores)} WHERE id = %s",
                [*valores.values(), negociacao["negociacaoId"]],
            )
        if negociacao["modo"] == "VENDA_DIRETA":
            self.conexao().execute("UPDATE public.fornecimento SET ativo = %s WHERE negociacao_id = %s",
                                   (negociacao["reservaSituacao"] != "RECUSADA", negociacao["negociacaoId"]))

    def listar_negociacoes(self, empresa, escopo, modo, status, offset, limite):
        filtro = f"""
            FROM ({NEGOCIACAO}) n
            WHERE (modo = 'LEILAO_DIRETO' OR (%(escopo)s::text = 'BUYER' AND comprador_id = %(empresa)s)
                   OR (%(escopo)s::text = 'SUPPLIER' AND fornecedor_id::text = %(empresa)s))
              AND (%(modo)s::text IS NULL OR modo = %(modo)s)
              AND (%(status)s::text IS NULL OR status = %(status)s)
        """
        parametros = {"empresa": empresa, "escopo": escopo, "modo": modo, "status": status,
                      "offset": offset, "limite": limite}
        conn = self.conexao()
        linhas = conn.execute(
            f"SELECT * {filtro} ORDER BY data_inicio DESC, id DESC OFFSET %(offset)s LIMIT %(limite)s", parametros,
        ).fetchall()
        total = conn.execute(f"SELECT count(*) AS total {filtro}", parametros).fetchone()["total"]
        return [_negociacao(linha) for linha in linhas], total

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
        # o item vira um public.fornecimento da negociação, com o produto dela; o id gerado liga o resto do item
        fornecimento = self.conexao().execute(
            f"INSERT INTO public.fornecimento ({', '.join(FORNECIMENTO.values())}, produto_id) "
            f"SELECT {', '.join(['%s'] * len(FORNECIMENTO))}, produto_id FROM public.processo_negociacao WHERE id = %s "
            "RETURNING id",
            [*(oferta[campo] for campo in FORNECIMENTO), oferta["negociacaoId"]],
        ).fetchone()["id"]
        self._inserir("negociacao.oferta_leilao", {"fornecimento_id": fornecimento,
                                                   **{coluna: oferta[campo] for campo, coluna in OFERTA_LEILAO.items()}})
        # de qual oferta do Fornecimento veio o item; a FK exige que a oferta exista em fornecimentos.oferta
        self._inserir("fornecimentos.fornecimento_oferta", {"fornecimento_id": fornecimento,
                                                            "oferta_id": oferta["fornecimentoId"],
                                                            "negociacao_id": oferta["negociacaoId"]})

    def listar_ofertas_leilao(self, negociacao_id):
        linhas = self.conexao().execute(
            "SELECT * FROM negociacao.oferta_leilao o JOIN public.fornecimento f ON f.id = o.fornecimento_id "
            "WHERE f.negociacao_id = %s ORDER BY o.ordem", (negociacao_id,),
        ).fetchall()
        ofertas = [{**_campos(FORNECIMENTO, linha), **_campos(OFERTA_LEILAO, linha)} for linha in linhas]
        # valor do item não é gravado: quantidade × preço, 2 casas, como o Mercado calcula
        return [{**oferta, "valorItem": q2(oferta["quantidade"] * oferta["precoUnitario"])} for oferta in ofertas]

    def atualizar_oferta_leilao(self, oferta):
        # fornecedor, preço e quantidade do item não mudam; reserva recusada desativa o public.fornecimento
        campos = [campo for campo in OFERTA_LEILAO if campo != "fornecimentoId"]
        self.conexao().execute(
            f"WITH item AS (UPDATE negociacao.oferta_leilao o "
            f"SET {', '.join(f'{OFERTA_LEILAO[c]} = %s' for c in campos)} FROM public.fornecimento f "
            "WHERE f.id = o.fornecimento_id AND f.negociacao_id = %s AND o.oferta_id = %s RETURNING o.fornecimento_id) "
            "UPDATE public.fornecimento SET ativo = %s FROM item WHERE id = item.fornecimento_id",
            [*(oferta[campo] for campo in campos), oferta["negociacaoId"], oferta["fornecimentoId"],
             oferta["situacao"] != "RECUSADA"],
        )

    # lances e propostas

    def inserir_lance(self, lance):
        self._inserir_referenciando("public.negociacao_lance", LANCE, lance)

    def listar_lances(self, negociacao_id, offset, limite):
        return self._listar_por_sequencia("negociacao_lance", LANCE, negociacao_id, offset, limite)

    def inserir_proposta(self, proposta):
        self._inserir_referenciando("public.negociacao_proposta", PROPOSTA, proposta)

    def listar_propostas(self, negociacao_id, offset, limite):
        return self._listar_por_sequencia("negociacao_proposta", PROPOSTA, negociacao_id, offset, limite)

    def _inserir_referenciando(self, tabela, colunas, registro):
        try:
            self._inserir(tabela, {coluna: registro[campo] for campo, coluna in colunas.items()})
        # empresa ou demanda fora de public.empresa e public.demanda (FK), ou um id que não é UUID
        except (ForeignKeyViolation, InvalidTextRepresentation) as exc:
            raise ErroNegocio("REFERENCIA_INEXISTENTE") from exc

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
            "SELECT * FROM negociacao.idempotency_keys WHERE escopo = %s", (escopo,),
        ).fetchone()
        if linha is None:
            return None
        registro = _campos(IDEMPOTENCIA, linha)
        return {**registro, "corpo": loads(registro["corpo"])}

    def salvar_idempotencia(self, escopo, registro):
        self.conexao().execute(
            "INSERT INTO negociacao.idempotency_keys (escopo, hash_corpo, status, corpo, location, criado_em) "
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
                "DELETE FROM negociacao.idempotency_keys WHERE ctid IN ("
                "SELECT ctid FROM negociacao.idempotency_keys WHERE criado_em < %s LIMIT 1000)",
                # a janela de validade da chave de idempotência HTTP é de 24 h
                agora - timedelta(hours=24),
            ),
            (
                "DELETE FROM negociacao.processed_events WHERE ctid IN ("
                "SELECT ctid FROM negociacao.processed_events WHERE processado_em < %s LIMIT 1000)",
                # os tópicos retêm mensagens por 7 dias; apagar antes permitiria reprocessar uma reentrega
                agora - timedelta(days=8),
            ),
            (
                "DELETE FROM negociacao.outbox WHERE ctid IN ("
                "SELECT ctid FROM negociacao.outbox "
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

    def _inserir(self, tabela, valores):
        self.conexao().execute(
            f"INSERT INTO {tabela} ({', '.join(valores)}) VALUES ({', '.join(['%s'] * len(valores))})",
            list(valores.values()),
        )


def _colunas(campos, especiais):
    """Atributo do §6.1 (camelCase) → coluna (snake_case)."""
    return {campo: especiais.get(campo) or re.sub(r"([A-Z])", r"_\1", campo).lower() for campo in campos.split()}


def _gravadas(n):
    """Colunas gravadas de cada tabela da negociação, sem o id; o resto é calculado na leitura (NEGOCIACAO)."""
    direta = n["modo"] == "VENDA_DIRETA"
    processo = {"modo": n["modo"], "status": n["status"], "produto_id": n["produtoId"],
                "data_inicio": n["dataInicio"], "data_fim": n["encerradoEm"] or n["dataFim"],
                "valor_reserva": n["precoInicial"]}
    detalhe = {"quantidade_total": n["quantidade"] if direta else n["quantidadeTotal"],
               "incremento_minimo": n["incrementoMinimo"],
               "incremento_minimo_percentual": n["incrementoMinimoPercentual"],
               "compra_imediata": n["compraImediata"], "expira_em": n["expiraEm"]}
    interno = {"comprador_id": n["compradorId"] if direta else None, "oferta_id": n["fornecimentoId"],
               "reserva_situacao": n["reservaSituacao"], "pedido_id": n["pedidoId"],
               "correlation_id": n["correlationId"]}
    return processo, detalhe, interno


# As propostas da direta começam com a oferta do fornecedor (sequência 1); o melhor lance é sempre o último (RN-07).
NEGOCIACAO = """
    SELECT * FROM public.processo_negociacao p
    JOIN public.negociacao_detalhe USING (id)
    JOIN negociacao.negociacao USING (id)
    CROSS JOIN LATERAL (
        SELECT count(*) AS total_lances, (array_agg(l.id ORDER BY l.sequencia DESC))[1] AS melhor_lance_id,
               (array_agg(l.comprador_id ORDER BY l.sequencia DESC))[1] AS melhor_comprador_id
        FROM public.negociacao_lance l WHERE l.negociacao_id = p.id
    ) lances
    CROSS JOIN LATERAL (
        SELECT count(*) AS total_propostas,
               (array_agg(r.empresa_id ORDER BY r.sequencia))[1] AS fornecedor_id,
               (array_agg(r.preco_unitario ORDER BY r.sequencia))[1] AS preco_oferta,
               (array_agg(r.preco_unitario ORDER BY r.sequencia DESC))[1] AS preco_atual,
               (array_agg(r.autor ORDER BY r.sequencia DESC))[1] AS ultimo_autor
        FROM public.negociacao_proposta r WHERE r.negociacao_id = p.id
    ) propostas
"""


def _negociacao(linha):
    """Linha de NEGOCIACAO → negociação do §6.1."""
    v = {coluna: str(valor) if isinstance(valor, UUID) else valor for coluna, valor in linha.items()}
    direta = v["modo"] == "VENDA_DIRETA"
    encerrada = v["status"] in FINAIS
    return {
        "negociacaoId": v["id"], "modo": v["modo"], "status": v["status"], "produtoId": v["produto_id"],
        "dataInicio": v["data_inicio"],
        # data_fim guarda o prazo do leilão e, depois de encerrada, o instante do encerramento
        "dataFim": None if direta else v["data_fim"], "encerradoEm": v["data_fim"] if encerrada else None,
        "criadoEm": v["data_inicio"], "demandaId": v["demanda_id"],
        "quantidadeTotal": None if direta else v["quantidade_total"],
        "quantidade": v["quantidade_total"] if direta else None,
        "precoInicial": v["valor_reserva"], "incrementoMinimo": v["incremento_minimo"],
        "incrementoMinimoPercentual": v["incremento_minimo_percentual"],
        "melhorLanceId": v["melhor_lance_id"], "totalLances": v["total_lances"],
        "compradorId": v["comprador_id"] if direta else (v["melhor_comprador_id"] if v["status"] == "ENCERRADO"
                                                          else None),
        "fornecimentoId": v["oferta_id"], "fornecedorId": v["fornecedor_id"],
        "precoOferta": v["preco_oferta"], "precoAtual": v["preco_atual"],
        "vez": None if not direta else "SUPPLIER" if v["ultimo_autor"] == "BUYER" else "BUYER",
        "compraImediata": v["compra_imediata"], "expiraEm": v["expira_em"],
        "reservaSituacao": v["reserva_situacao"], "pedidoId": v["pedido_id"], "totalPropostas": v["total_propostas"],
        "correlationId": v["correlation_id"],
    }


LANCE = _colunas("lanceId negociacaoId compradorId usuarioId valor demandaId sequencia criadoEm",
                 {"lanceId": "id"})
PROPOSTA = _colunas("propostaId negociacaoId autor empresaId precoUnitario sequencia criadoEm",
                    {"propostaId": "id"})
IDEMPOTENCIA = _colunas("hashCorpo status corpo location criadoEm", {})
# item do lote do leilão: o que fica em public.fornecimento e o que fica em negociacao.oferta_leilao
FORNECIMENTO = _colunas("negociacaoId fornecedorId precoUnitario quantidade", {"quantidade": "quantidade_disponivel"})
OFERTA_LEILAO = _colunas("fornecimentoId participacao ordem situacao pedidoId", {"fornecimentoId": "oferta_id"})


def _campos(colunas, linha):
    # colunas uuid voltam como UUID; os IDs circulam como texto
    return {campo: str(linha[coluna]) if isinstance(linha[coluna], UUID) else linha[coluna]
            for campo, coluna in colunas.items()}
