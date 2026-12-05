"""DG-72: repositório com produtos e ofertas lidos do `public` do Banco (DR-BD-002, zzMaverick/BDSD).

Cada teste cria um banco descartável com o `01_estrutura.sql` e o `02_carga_perfis.sql` do BDSD (cópias em
`tests/bdsd/`, do commit a5e92ba, conferidas pelo `SHA256SUMS.txt` de lá), aplica as migrações do Mercado com a role
`portal_ddl` e usa o repositório com um usuário da role `svc_mercado`, que só tem `SELECT` em `produto`,
`fornecimento` e `endereco` do `public`. Cada teste roda duas vezes: com o banco como está
(`fornecimento.negociacao_id` obrigatório) e com o ajuste pedido na BDSD#7 (`negociacao_id` aceitando nulo).

Precisa de `MERCADO_BDSD_ADMIN_URL`, a URL de um usuário que cria bancos e roles (no `compose.demo.yml`, o
`demo_admin`). Sem ela, só roda a conferência das cópias do BDSD.
"""
import hashlib
import os
import secrets
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg import sql
from psycopg.conninfo import make_conninfo
from sqlalchemy.engine import make_url

from app.adaptadores.bdsd import FIM, INICIO, RepositorioPostgresBdsd
from app.dominio import Mercado
from app.portas import ConfigMercado
from tests.cenarios import (COMP_A, DEM_A, FORN_X, FORN_Y, JATAI, OF_X, OF_Y, P, Q, RIO_VERDE, Ambiente,
                            contratos_disponiveis, erro, json_publicado, t, validar_schema)
from tests.dubles import EventBusMemoria, RelogioFalso

ADMIN = os.environ.get("MERCADO_BDSD_ADMIN_URL")
RAIZ = Path(__file__).resolve().parents[1]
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


# ---------------------------------------------------------------- banco descartável com o modelo do BDSD

class Banco:
    def __init__(self, dsn_admin: str, dsn_app: str, ajuste_bdsd7: bool):
        self.dsn_admin, self.dsn_app, self.ajuste_bdsd7 = dsn_admin, dsn_app, ajuste_bdsd7
        self.categoria = None

    def executar(self, comando, parametros=()):
        with psycopg.connect(self.dsn_admin, autocommit=True) as conexao:
            cursor = conexao.execute(comando, parametros)
            return cursor.fetchall() if cursor.description else None

    def empresa(self, empresa_id: str, cidade: str | None = None, uf: str | None = None):
        numero = str(UUID(empresa_id).int)[-14:]
        self.executar("INSERT INTO public.empresa (id, razao_social, cnpj, email, senha_hash) "
                      "VALUES (%s, %s, %s, %s, 'x')", (empresa_id, f"Empresa {numero}", numero, f"{numero}@teste.local"))
        if cidade is not None:
            self.executar("INSERT INTO public.endereco (empresa_id, tipo, cidade, estado, principal) "
                          "VALUES (%s, 'SEDE', %s, %s, TRUE)", (empresa_id, cidade, uf))

    def produto(self, produto_id: str, nome: str, unidade: str = "TON"):
        if self.categoria is None:
            [(self.categoria,)] = self.executar("INSERT INTO public.categoria_produto (nome) VALUES ('GRAOS') "
                                                "RETURNING id")
        self.executar("INSERT INTO public.produto (id, categoria_id, nome, unidade_medida) VALUES (%s, %s, %s, %s)",
                      (produto_id, self.categoria, nome, unidade))

    def fornecimento(self, fornecimento_id: str, fornecedor: str, produto: str, preco: str, quantidade: int):
        negociacao = None
        if not self.ajuste_bdsd7:
            # sem a BDSD#7, todo fornecimento precisa apontar para uma negociação
            [(negociacao,)] = self.executar("INSERT INTO public.processo_negociacao (produto_id) VALUES (%s) "
                                            "RETURNING id", (produto,))
        self.executar("INSERT INTO public.fornecimento (id, negociacao_id, fornecedor_id, produto_id, preco_unitario, "
                      "quantidade_disponivel) VALUES (%s, %s, %s, %s, %s, %s)",
                      (fornecimento_id, negociacao, fornecedor, produto, D(preco), quantidade))


def _migrar(nome: str):
    url = make_url(ADMIN).set(database=nome).update_query_dict({"options": "-c role=portal_ddl"})
    anterior = os.environ.get("MIGRATION_DATABASE_URL")
    os.environ["MIGRATION_DATABASE_URL"] = url.render_as_string(hide_password=False)
    try:
        command.upgrade(Config(str(RAIZ / "alembic.ini")), "head")
    finally:
        if anterior is None:
            os.environ.pop("MIGRATION_DATABASE_URL")
        else:
            os.environ["MIGRATION_DATABASE_URL"] = anterior


@pytest.fixture(params=[False, True], ids=["negociacao_id-obrigatorio", "ajuste-BDSD7"])
def banco(request):
    if not ADMIN:
        pytest.skip("sem MERCADO_BDSD_ADMIN_URL (PostgreSQL para o modelo do BDSD)")
    sufixo = uuid4().hex[:10]
    nome, usuario, senha = f"mercado_bdsd_{sufixo}", f"mercado_bdsd_{sufixo}", secrets.token_hex(16)
    with psycopg.connect(ADMIN, autocommit=True) as conexao:
        for role in ("portal_ddl", "svc_mercado"):
            if conexao.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (role,)).fetchone() is None:
                conexao.execute(sql.SQL("CREATE ROLE {}").format(sql.Identifier(role)))
        # usuário do teste com os privilégios da svc_mercado, sem mexer na senha da role do ambiente
        conexao.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} IN ROLE svc_mercado").format(
            sql.Identifier(usuario), sql.Literal(senha)))
        conexao.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(nome)))
    dsn_admin = make_conninfo(ADMIN, dbname=nome)
    try:
        with psycopg.connect(dsn_admin, autocommit=True) as conexao:
            for arquivo in ("01_estrutura.sql", "02_carga_perfis.sql"):
                conexao.execute((BDSD / arquivo).read_text(encoding="utf-8"))
            if request.param:
                conexao.execute("ALTER TABLE public.fornecimento ALTER COLUMN negociacao_id DROP NOT NULL")
            conexao.execute("CREATE SCHEMA mercado AUTHORIZATION portal_ddl")
            conexao.execute("GRANT USAGE ON SCHEMA mercado TO svc_mercado")
            conexao.execute("GRANT SELECT ON public.produto, public.fornecimento, public.endereco TO svc_mercado")
        _migrar(nome)
        yield Banco(dsn_admin, make_conninfo(ADMIN, dbname=nome, user=usuario, password=senha), request.param)
    finally:
        with psycopg.connect(ADMIN, autocommit=True) as conexao:
            conexao.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(nome)))
            conexao.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(usuario)))


@pytest.fixture
def repo(banco):
    repositorio = RepositorioPostgresBdsd(banco.dsn_app)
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
def amb(banco, repo):
    banco.empresa(FORN_X, "Rio Verde", "go")
    banco.empresa(FORN_Y)                       # sem endereço principal
    banco.empresa(COMP_A, "Anápolis", "GO")
    banco.produto(P, "Milho em grão")
    banco.fornecimento(OF_X, FORN_X, P, "8.0000", 60)
    banco.fornecimento(OF_Y, FORN_Y, P, "7.4950", 40)
    return AmbienteBdsd(repo)


def vitrine(amb) -> list[tuple]:
    return [(item["fornecimentoId"], item["preco"], item["quantidadeDisponivel"], item["origem"])
            for item in amb.mercado.vitrine(P, COMP_A, None, 1, 20)["items"]]


# ---------------------------------------------------------------- testes

def test_le_produto_e_ofertas_do_public_sem_nenhum_evento(amb):
    assert vitrine(amb) == [(OF_Y, D("7.50"), 40, None), (OF_X, D("8.00"), 60, RIO_VERDE)]
    balanco = amb.mercado.balanco(P)
    assert (balanco["unidade"], balanco["ofertaTotal"], balanco["demandaTotal"]) == ("TON", 100, 0)
    with amb.repo.transacao():
        oferta = amb.repo.obter_oferta(OF_X.upper())
        produto = amb.repo.obter_produto(P)
        preco_y = amb.repo.obter_oferta(OF_Y)["preco"]
    assert str(preco_y) == "7.50"   # DECIMAL(18,4) do public lido com 2 casas, ROUND_HALF_UP (7.4950)
    assert oferta == {"fornecimentoId": OF_X, "fornecedorId": FORN_X, "produtoId": P, "unidade": "TON",
                      "preco": D("8.00"), "quantidadeDisponivel": D("60.00"), "origem": RIO_VERDE,
                      "criadaEm": FIM, "dadosAtualizadosEm": INICIO, "estoqueAtualizadoEm": INICIO}
    assert produto == {"produtoId": P, "nome": "Milho em grão", "unidade": "TON", "atualizadoEm": INICIO}


def test_eventos_gravam_so_os_metadados_e_os_valores_vem_do_public(amb):
    assert amb.produto(P, "Nome que veio no evento", hora="11:00") == "aplicado"
    assert amb.oferta(OF_X, preco="9.00", quantidade="10", origem=JATAI, hora="11:40") == "aplicado"
    assert amb.oferta(OF_Y, origem=JATAI, hora="11:45") == "aplicado"
    # preço, disponível e origem do endereço principal valem mais que o evento; sem endereço, vale a origem do evento
    assert vitrine(amb) == [(OF_Y, D("7.50"), 40, JATAI), (OF_X, D("8.00"), 60, RIO_VERDE)]
    with amb.repo.transacao():
        assert amb.repo.obter_produto(P)["nome"] == "Milho em grão"
        assert amb.repo.obter_produto(P)["atualizadoEm"] == t("11:00")
        assert amb.repo.obter_oferta(OF_X)["criadaEm"] == t("11:40")
    # a ordem dos eventos continua valendo (RN-01 e RN-02)
    assert amb.oferta(OF_X, hora="11:30", topico="fornecimento_atualizado") == "ignorado"
    assert amb.produto(P, hora="10:00", topico="produto_atualizado") == "ignorado"


def test_oferta_conhecida_so_pelo_public_ganha_a_data_do_primeiro_evento(amb):
    assert amb.estoque(OF_Y, "40", "12:10") == "aplicado"
    with amb.repo.transacao():
        oferta = amb.repo.obter_oferta(OF_Y)
    assert (oferta["criadaEm"], oferta["estoqueAtualizadoEm"], oferta["dadosAtualizadosEm"]) == (
        t("12:10"), t("12:10"), INICIO)


def test_estoque_mudado_no_public_e_avisado_pelo_evento_recalcula_o_balanco(amb, banco):
    amb.produto(P, hora="11:00")
    amb.oferta(OF_X)
    amb.oferta(OF_Y)
    amb.dem_a()
    amb.dem_b()
    assert amb.mercado.balanco(P)["situacao"] == "DEMANDA_EXCEDENTE"
    assert amb.sugestao_ativa() is not None
    banco.executar("UPDATE public.fornecimento SET quantidade_disponivel = 100 WHERE id = %s", (OF_X,))
    assert amb.estoque(OF_X, "100", "12:20") == "aplicado"
    balanco = amb.mercado.balanco(P)
    assert (balanco["ofertaTotal"], balanco["demandaTotal"], balanco["situacao"]) == (140, 130, "OFERTA_SUFICIENTE")
    assert amb.estoque(OF_X, "5", "12:15") == "ignorado"


def test_oferta_inativa_no_public_fica_com_disponivel_zero(amb, banco):
    banco.executar("UPDATE public.fornecimento SET ativo = FALSE WHERE id = %s", (OF_Y,))
    with amb.repo.transacao():
        assert amb.repo.obter_oferta(OF_Y)["quantidadeDisponivel"] == 0
    assert vitrine(amb) == [(OF_X, D("8.00"), 60, RIO_VERDE)]
    assert amb.mercado.balanco(P)["ofertaTotal"] == 60


def test_venda_direta_publica_preco_e_origem_do_public_com_quantidade_inteira(amb):
    amb.produto(P, hora="11:00")
    amb.oferta(OF_X, preco="9.00", origem=JATAI)
    amb.dem_a()
    negociacao = amb.direta(COMP_A, DEM_A, OF_X, "50", hora="12:05")["negociacaoId"]
    [mensagem] = amb.publicados("modo_negociacao_definido")
    publicado = json_publicado(mensagem)["payload"]
    assert publicado["negociacaoId"] == negociacao
    assert publicado["quantidadeTotal"] == 50 and publicado["valorReferencia"] == 400
    [item] = publicado["ofertas"]
    assert (item["fornecimentoId"], item["quantidade"], item["precoUnitario"], item["origem"]) == (
        OF_X, 50, 8, RIO_VERDE)
    if contratos_disponiveis():
        validar_schema("modo_negociacao_definido", mensagem)
    assert amb.mercado.negociacao(COMP_A, "BUYER", negociacao)["situacao"] == "ABERTA"


def test_unidade_do_evento_diferente_da_unidade_do_public_vai_para_a_dlt(amb):
    assert amb.oferta(OF_X, unidade="KG") == "dlt"


def test_produto_fora_do_public_nao_existe_para_o_mercado(amb):
    assert amb.produto(Q, "Soja", hora="11:00") == "aplicado"
    assert erro(amb.mercado.balanco, Q) == "PRODUTO_NAO_ENCONTRADO"


def test_id_fora_do_formato_uuid_nao_consulta_o_public(repo):
    with repo.transacao():
        assert repo.obter_oferta("of-x") is None
        assert repo.obter_produto("prod-1") is None
        assert repo.listar_ofertas_do_produto("prod-1") == []


def test_prontidao_exige_leitura_das_tres_tabelas_do_public(repo, banco):
    assert repo.disponivel()
    banco.executar("REVOKE SELECT ON public.endereco FROM svc_mercado")
    assert not repo.disponivel()
    banco.executar("GRANT SELECT ON public.endereco TO svc_mercado")
    assert repo.disponivel()
