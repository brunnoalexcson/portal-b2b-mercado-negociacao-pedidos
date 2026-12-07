"""DG-73: o Mercado sobre o modelo do Banco (DR-BD-002, zzMaverick/BDSD), num PostgreSQL de verdade.

Cada teste cria um banco descartável com o `01_estrutura.sql` e o `02_carga_perfis.sql` do BDSD (cópias em
`tests/bdsd/`, do commit a5e92ba, conferidas pelo `SHA256SUMS.txt` de lá), cria `public.mercado` com o
`banco/001_mercado.sql` (o arquivo da BDSD#12) por `app.banco.preparar` e usa o repositório com um usuário da role
`svc_mercado`, que só pode ler produto, fornecimento, endereco e demanda e gravar em `public.mercado`: se o Mercado
tentasse gravar em outra tabela, o teste falharia. As tabelas dos outros serviços são gravadas pelo teste com o
usuário administrador, como os donos gravam. Cada teste roda duas vezes: com o banco como está
(`fornecimento.negociacao_id` obrigatório) e com o ajuste pedido na BDSD#7 (`negociacao_id` aceitando nulo).

Precisa de `MERCADO_BDSD_ADMIN_URL`, a URL de um usuário que cria bancos e roles (no `compose.demo.yml`, o
`demo_admin`). Sem ela, só roda a conferência das cópias do BDSD e do `001_mercado.sql`.
"""
import hashlib
import os
import secrets
import threading
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from app.adaptadores.postgres import RepositorioPostgres
from app.banco import SQL_MERCADO, preparar
from app.dominio import Mercado, id_sugestao
from app.portas import ConfigMercado
from tests.cenarios import (
    ANAPOLIS, COMP_A, COMP_B, DEM_A, DEM_B, FORN_X, FORN_Y, FORN_Z, GOIANIA, OF_X, OF_Y, P, Q, RIO_VERDE,
    Ambiente, contratos_disponiveis, erro, json_publicado, t, validar_schema,
)
from tests.dubles import EventBusMemoria, RelogioFalso
from tests.publico import Publico

ADMIN = os.environ.get("MERCADO_BDSD_ADMIN_URL")
BDSD = Path(__file__).resolve().parent / "bdsd"
# SHA256SUMS.txt do zzMaverick/BDSD (commit a5e92ba)
SHA256 = {
    "01_estrutura.sql": "43ba446e95bb123a4b8910330b93e56c69bed9ee2d02fb7eefe889ba5ca36c4f",
    "02_carga_perfis.sql": "841aab1e809ee85499dbccb402216e9e822d92412eca6821998557ac4fd23a83",
}
D = Decimal


def test_copias_do_bdsd_conferem_com_o_sha256sums_do_repositorio_do_banco():
    for arquivo, esperado in SHA256.items():
        # o checkout no Windows pode trocar LF por CRLF; o conteúdo conferido é o do repositório do Banco
        conteudo = (BDSD / arquivo).read_bytes().replace(b"\r\n", b"\n")
        assert hashlib.sha256(conteudo).hexdigest() == esperado, arquivo


def test_001_mercado_e_a_tabela_pedida_na_bdsd12():
    texto = SQL_MERCADO.read_text(encoding="utf-8")
    assert texto.count("CREATE TABLE") == 1 and "CREATE TABLE public.mercado (" in texto
    for trecho in ("UNIQUE (negociacao_id, fornecimento_id)", "CHECK (quantidade > 0)", "REFERENCES public.produto",
                   "REFERENCES public.fornecimento", "REFERENCES public.demanda", "BEGIN;", "COMMIT;"):
        assert trecho in texto, trecho


# ---------------------------------------------------------------- banco descartável com o modelo do BDSD

class Banco(Publico):
    """O banco descartável: o `public` dos outros serviços (gravado como os donos gravam) e a DSN do usuário do
    Mercado."""

    def __init__(self, dsn_admin: str, dsn_app: str, ajuste_bdsd7: bool):
        super().__init__(dsn_admin, negociacao_obrigatoria=not ajuste_bdsd7)
        self.dsn_app = dsn_app

    def linhas(self) -> list[dict]:
        with psycopg.connect(self.dsn_admin, autocommit=True, row_factory=psycopg.rows.dict_row) as conexao:
            return conexao.execute("SELECT * FROM public.mercado ORDER BY fornecimento_id, modo DESC").fetchall()


class RepositorioComPublic(RepositorioPostgres):
    """O repositório real com os métodos `gravar_*` que o `Ambiente` usa para simular os outros serviços."""

    def __init__(self, dsn: str, banco: Banco):
        super().__init__(dsn)
        self.banco = banco

    def gravar_produto(self, produto_id, nome="Produto", unidade="TON"):
        self.banco.produto(produto_id.lower(), nome, unidade)

    def gravar_oferta(self, fornecimento_id, fornecedor_id, produto_id, preco, quantidade, ativo=True):
        self.banco.fornecimento(fornecimento_id.lower(), fornecedor_id.lower(), produto_id.lower(), preco, quantidade,
                                ativo)

    def alterar_oferta(self, fornecimento_id, **campos):
        for coluna, valor in campos.items():
            self.banco.executar(sql.SQL("UPDATE public.fornecimento SET {} = %s WHERE id = %s").format(
                sql.Identifier(coluna)), (valor, fornecimento_id.lower()))

    def gravar_endereco(self, empresa_id, local):
        self.banco.endereco(empresa_id.lower(), local)

    def gravar_demanda(self, demanda_id, comprador_id, produto_id, quantidade, **campos):
        self.banco.demanda(demanda_id.lower(), comprador_id.lower(), produto_id.lower(), quantidade, **campos)

    def alterar_demanda(self, demanda_id, **campos):
        for coluna, valor in campos.items():
            self.banco.executar(sql.SQL("UPDATE public.demanda SET {} = %s WHERE id = %s").format(
                sql.Identifier(coluna)), (valor, demanda_id.lower()))

    def tabela(self, nome):
        colunas = {"fornecimento": "id::text AS id, fornecedor_id::text AS fornecedor_id",
                   "demanda": "id::text AS id, comprador_id::text AS comprador_id"}[nome]
        with psycopg.connect(self.banco.dsn_admin, autocommit=True, row_factory=psycopg.rows.dict_row) as conexao:
            return {linha["id"]: linha for linha in conexao.execute(f"SELECT {colunas} FROM public.{nome}").fetchall()}


@pytest.fixture(params=[False, True], ids=["negociacao_id-obrigatorio", "ajuste-BDSD7"])
def banco(request):
    if not ADMIN:
        pytest.skip("sem MERCADO_BDSD_ADMIN_URL (PostgreSQL para o modelo do BDSD)")
    sufixo = uuid4().hex[:10]
    nome, usuario, senha = f"mercado_bdsd_{sufixo}", f"mercado_bdsd_{sufixo}", secrets.token_hex(16)
    with psycopg.connect(ADMIN, autocommit=True) as conexao:
        if conexao.execute("SELECT 1 FROM pg_roles WHERE rolname = 'svc_mercado'").fetchone() is None:
            conexao.execute("CREATE ROLE svc_mercado")
        # usuário do teste com os privilégios da svc_mercado, sem mexer na senha da role do ambiente
        conexao.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} IN ROLE svc_mercado").format(
            sql.Identifier(usuario), sql.Literal(senha)))
        conexao.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(nome)))
    dsn_admin = make_conninfo(ADMIN, dbname=nome)
    try:
        with psycopg.connect(dsn_admin, autocommit=True) as conexao:
            if request.param:
                for arquivo in ("01_estrutura.sql", "02_carga_perfis.sql"):
                    conexao.execute((BDSD / arquivo).read_text(encoding="utf-8"))
                conexao.execute("ALTER TABLE public.fornecimento ALTER COLUMN negociacao_id DROP NOT NULL")
        # sem o ajuste, o próprio preparar aplica o baseline (o caminho do volume antigo da demonstração)
        preparar(dsn_admin, None if request.param else BDSD, ("svc_mercado",))
        yield Banco(dsn_admin, make_conninfo(ADMIN, dbname=nome, user=usuario, password=senha), request.param)
    finally:
        with psycopg.connect(ADMIN, autocommit=True) as conexao:
            conexao.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(nome)))
            conexao.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(usuario)))


@pytest.fixture
def repo(banco):
    repositorio = RepositorioComPublic(banco.dsn_app, banco)
    repositorio.pool.open(wait=True, timeout=10)
    yield repositorio
    repositorio.pool.close()


class AmbienteBdsd(Ambiente):
    """O `Ambiente` da suíte de aceitação com o repositório real no lugar do dublê em memória."""

    def __init__(self, repositorio):
        self.repo = repositorio
        self.bus = EventBusMemoria()
        self.clock = RelogioFalso(t("12:00"))
        self.config = ConfigMercado()
        self.mercado = Mercado(repositorio, self.bus, self.clock, self.config)


@pytest.fixture
def amb(repo):
    return AmbienteBdsd(repo)


def vitrine(amb, produto=P) -> list[tuple]:
    return [(item["fornecimentoId"], item["preco"], item["quantidadeDisponivel"], item["origem"])
            for item in amb.mercado.vitrine(produto, COMP_A, None, 1, 20)["items"]]


# ---------------------------------------------------------------- leitura do public

def test_le_produto_ofertas_e_demandas_do_public_sem_nenhum_evento(amb, banco):
    banco.produto(P, "Milho em grão")
    banco.endereco(FORN_X, {"cidade": "Rio Verde", "uf": "go"})
    banco.empresa(FORN_Y)                                    # sem endereço principal
    banco.fornecimento(OF_X, FORN_X, P, "8.0000", 60)
    banco.fornecimento(OF_Y, FORN_Y, P, "7.4950", 40)
    banco.endereco(COMP_A, ANAPOLIS)
    banco.demanda(DEM_A, COMP_A, P, 50, preco_maximo="9.0000", data_limite=date(2026, 11, 30),
                  criada_em=t("11:55"))
    assert vitrine(amb) == [(OF_Y, D("7.50"), 40, None), (OF_X, D("8.00"), 60, RIO_VERDE)]
    balanco = amb.mercado.balanco(P)
    assert (balanco["unidade"], balanco["ofertaTotal"], balanco["demandaTotal"]) == ("TON", 100, 50)
    with amb.repo.transacao():
        oferta = amb.repo.obter_oferta(OF_X.upper())
        assert str(amb.repo.obter_oferta(OF_Y)["preco"]) == "7.50"   # DECIMAL(18,4) com 2 casas, ROUND_HALF_UP
        bruta = amb.repo.obter_demanda(DEM_A)
    assert oferta == {"fornecimentoId": OF_X, "fornecedorId": FORN_X, "produtoId": P, "unidade": "TON",
                      "preco": D("8.00"), "quantidadeDisponivel": D("60.00"), "origem": RIO_VERDE}
    assert bruta == {"demandaId": DEM_A, "compradorId": COMP_A, "produtoId": P, "unidade": "TON", "tipo": "UNICA",
                     "status": "ATIVA", "quantidade": D("50.00"), "precoMaximo": D("9.00"), "destino": ANAPOLIS,
                     "prazoDesejado": t("2026-11-30T23:59:59.000Z"), "recebidaEm": t("11:55")}


def test_filtros_do_public(amb, banco):
    banco.produto(P, "Milho")
    banco.produto(Q, "Café", "SACA")                         # unidade fora do contrato
    banco.fornecimento(OF_X, FORN_X, P, "8.00", 60, ativo=False)
    banco.fornecimento(OF_Y, FORN_Y, Q, "7.50", 40)
    banco.demanda(DEM_A, COMP_A, P, 50)
    banco.demanda(DEM_B, COMP_B, P, 80, status="CANCELADA")
    banco.demanda("36000000-0000-4000-8000-000000000003", COMP_A, P, 10, tipo="RECORRENTE")
    with amb.repo.transacao():
        assert amb.repo.obter_oferta(OF_X)["quantidadeDisponivel"] == 0
        assert amb.repo.obter_oferta(OF_Y) is None and amb.repo.obter_produto(Q) is None
        assert [d["demandaId"] for d in amb.repo.listar_demandas_ativas(P)] == [DEM_A]
        assert amb.repo.listar_produtos_ativos() == [P]
        assert amb.repo.obter_oferta("of-x") is None and amb.repo.listar_ofertas_do_produto("p-1") == []
        assert amb.repo.listar_linhas(produto_id="p-1") == []
    assert erro(amb.mercado.demanda, COMP_A, "36000000-0000-4000-8000-000000000003") == "DEMANDA_NAO_ENCONTRADA"
    assert amb.mercado.demanda(COMP_B, DEM_B)["situacao"] == "CANCELADA"


# ---------------------------------------------------------------- fluxo completo sobre public.mercado

def test_direta_aceites_leilao_e_fechamentos_no_banco(amb, banco):
    amb.cenario_e()
    direta = amb.direta(COMP_A, DEM_A, OF_Y, "10", hora="12:05")["negociacaoId"]
    s1 = amb.sugestao_ativa()["sugestaoId"]
    assert s1 == id_sugestao(P)
    amb.aceitar(FORN_X, s1, OF_X, "60", hora="12:06")
    resposta = amb.aceitar(FORN_Y, s1, OF_Y, "40", hora="12:10", correlacao="teste-mrc-10")
    assert resposta["situacao"] == "CONVERTIDA"
    leilao = resposta["negociacaoId"]
    linhas = banco.linhas()
    assert [(str(linha["negociacao_id"]), linha["modo"], linha["status"], linha["quantidade"],
             linha["preco_unitario"], linha["participacao"], linha["duracao_horas"]) for linha in linhas] == [
        (leilao, "LEILAO_DIRETO", "ABERTO", 60, D("8.0000"), D("0.6154"), 24),
        (direta, "VENDA_DIRETA", "ABERTO", 10, D("7.5000"), D("1.0000"), None),
        (leilao, "LEILAO_DIRETO", "ABERTO", 40, D("7.5000"), D("0.3846"), 24)]
    modo, leilao_iniciado = amb.publicados()[1:]
    if contratos_disponiveis():
        for mensagem in amb.publicados():
            validar_schema(mensagem["eventType"], mensagem)
    assert json_publicado(leilao_iniciado)["payload"]["itens"][0]["origem"] == RIO_VERDE
    assert modo["payload"]["negociacaoId"] == leilao
    # fechamentos (RN-25 a RN-27)
    assert amb.fechar(direta, "ENCERRADO", [(OF_Y, "10")], comprador=COMP_A, hora="12:30") == "aplicado"
    assert amb.fechar(leilao, "ENCERRADO", [(OF_X, "60"), (OF_Y, "40")], comprador=COMP_B, demanda=DEM_B,
                      hora="2026-11-21T12:10:00.000Z") == "aplicado"
    assert amb.fechar(leilao, "DESERTO", []) == "ignorado"
    assert (amb.mercado.demanda(COMP_A, DEM_A)["saldo"], amb.mercado.demanda(COMP_B, DEM_B)["situacao"]) == (
        40, "ATENDIDA")
    assert {(linha["status"], str(linha["demanda_id"])) for linha in banco.linhas()} == {
        ("ENCERRADO", DEM_A), ("ENCERRADO", DEM_B)}
    listagem = amb.mercado.negociacoes(COMP_A, "BUYER", None, None, 1, 10)
    assert [(item["modo"], item["situacao"]) for item in listagem["items"]] == [
        ("LEILAO_DIRETO", "CONCLUIDA"), ("VENDA_DIRETA", "CONCLUIDA")]
    assert amb.mercado.negociacoes(COMP_B, "BUYER", "VENDA_DIRETA", None, 1, 10)["total"] == 0
    assert amb.mercado.negociacoes(FORN_Y, "SUPPLIER", None, "CONCLUIDA", 2, 1)["total"] == 2
    assert erro(amb.mercado.negociacao, COMP_B, "BUYER", direta) == "NEGOCIACAO_NAO_ENCONTRADA"


def test_lote_na_janela_saida_do_aceite_e_agendador_no_banco(amb, banco):
    amb.cenario_e()
    amb.oferta("34000000-0000-4000-8000-000000000005", FORN_Z, P, "8.30", "10", origem=GOIANIA, hora="11:58")
    s1 = amb.sugestao_ativa()["sugestaoId"]
    amb.aceitar(FORN_X, s1, OF_X, "60", hora="12:00")
    amb.aceitar(FORN_Y, s1, OF_Y, "40", hora="12:20")
    amb.alterar(FORN_Y, s1, OF_Y, "30", hora="12:21")
    amb.remover(FORN_X, s1, OF_X, hora="12:30")
    [linha] = banco.linhas()
    assert (linha["status"], linha["quantidade"], linha["data_criacao"]) == ("FORMACAO", 30, t("12:00"))
    assert amb.prazos("12:59") == 0
    assert amb.prazos("13:00") == 1
    [leilao] = amb.publicados("leilao_iniciado")
    assert [(i["fornecimentoId"], i["quantidade"]) for i in leilao["payload"]["itens"]] == [(OF_Y, 30)]
    assert leilao["correlationId"] == leilao["payload"]["negociacaoId"]
    assert {linha["status"] for linha in banco.linhas()} == {"ABERTO"}


def test_oferta_que_muda_de_produto_sai_do_lote_no_banco(amb, banco):
    amb.cenario_e()
    s1 = amb.sugestao_ativa()["sugestaoId"]
    amb.aceitar(FORN_X, s1, OF_X, "50", hora="12:00")
    amb.atualizar_oferta(OF_X, "12:02", produto=Q)
    assert banco.linhas() == []
    assert amb.sugestao(s1)["situacao"] == "ABERTA"


# ---------------------------------------------------------------- restrições, permissões e prontidão

def test_restricoes_da_tabela_mercado(amb, banco):
    amb.cenario_s()
    amb.direta(COMP_A, DEM_A, OF_Y, "10", hora="12:05")
    with amb.repo.transacao():
        [linha] = amb.repo.listar_linhas()
    for mudanca, erro_esperado in (({"linhaId": str(uuid4())}, psycopg.errors.UniqueViolation),
                                    ({"linhaId": str(uuid4()), "negociacaoId": str(uuid4()), "quantidade": D("0")},
                                     psycopg.errors.CheckViolation),
                                    ({"linhaId": str(uuid4()), "negociacaoId": str(uuid4()), "demandaId": str(uuid4())},
                                     psycopg.errors.ForeignKeyViolation)):
        with pytest.raises(erro_esperado):
            with amb.repo.transacao():
                amb.repo.inserir_linha({**linha, **mudanca})
    assert len(banco.linhas()) == 1


def test_role_do_mercado_so_grava_em_public_mercado(banco):
    with psycopg.connect(banco.dsn_app, autocommit=True) as conexao:
        conexao.execute("SELECT count(*) FROM public.produto, public.fornecimento, public.endereco, public.demanda")
        for comando in ("DELETE FROM public.demanda", "UPDATE public.fornecimento SET ativo = FALSE",
                        "DELETE FROM public.produto"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conexao.execute(comando)
        conexao.execute("DELETE FROM public.mercado")


def test_prontidao_exige_as_cinco_tabelas_e_escrita_em_public_mercado(repo, banco):
    assert repo.disponivel()
    banco.executar("REVOKE SELECT ON public.endereco FROM svc_mercado")
    assert not repo.disponivel()
    banco.executar("GRANT SELECT ON public.endereco TO svc_mercado")
    banco.executar("REVOKE DELETE ON public.mercado FROM svc_mercado")
    assert not repo.disponivel()
    banco.executar("GRANT DELETE ON public.mercado TO svc_mercado")
    assert repo.disponivel()


def test_preparar_e_idempotente(banco):
    assert preparar(banco.dsn_admin, BDSD, ()) == []
    assert preparar(banco.dsn_admin, BDSD, ("svc_mercado",)) == ["permissões do Mercado concedidas a svc_mercado"]


def test_bloqueio_do_produto_vale_entre_conexoes(repo, banco):
    """Duas réplicas não mexem nas linhas do mesmo produto ao mesmo tempo: a segunda espera o fim da transação."""
    tomado, solto = threading.Event(), threading.Event()

    def outra_replica():
        with repo.transacao():
            repo.bloquear_produto(P)
            tomado.set()
            solto.wait(10)
    thread = threading.Thread(target=outra_replica)
    thread.start()
    assert tomado.wait(10)
    try:
        with psycopg.connect(banco.dsn_app, autocommit=False) as conexao:
            conexao.execute("SET lock_timeout = '300ms'")
            with pytest.raises(psycopg.errors.LockNotAvailable):
                conexao.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", ("mercado.produto:" + P,))
    finally:
        solto.set()
        thread.join(10)
    with repo.transacao():
        repo.bloquear_produto(P)
