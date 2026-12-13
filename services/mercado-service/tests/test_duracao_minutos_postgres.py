"""DG-73 contra o PostgreSQL real: duração em minutos com o repositório do schema `mercado` (migrações do serviço).

Usa o banco descartável do `test_bdsd.py` (precisa de `MERCADO_BDSD_ADMIN_URL`; sem ela, os testes são pulados), mas
com o repositório de sempre, que recebe produtos e ofertas pelos eventos, como na AWS.
"""
from decimal import Decimal

import pytest

from app.adaptadores.postgres import RepositorioPostgres
from tests.cenarios import FORN_X, OF_X, P, erro, t, validar_schema
from tests.test_bdsd import AmbienteBdsd, banco  # noqa: F401  (fixture do banco descartável)

D = Decimal


@pytest.fixture
def amb(banco):  # noqa: F811
    repositorio = RepositorioPostgres(banco.dsn_app)
    repositorio.pool.open(wait=True, timeout=10)
    ambiente = AmbienteBdsd(repositorio)
    ambiente.produto(P, "Milho em grão", hora="11:00")
    ambiente.oferta(OF_X)        # só a FORN_X tem oferta: é a única elegível
    ambiente.dem_a()
    ambiente.dem_b()
    ambiente.em("12:00")
    yield ambiente
    repositorio.pool.close()


def test_minutos_fecham_o_lote_e_gravam_o_fim_no_banco(amb):
    sugestao = amb.sugestao_ativa()["sugestaoId"]
    resposta = amb.mercado.aceitar(FORN_X, sugestao, OF_X, D("60"), "teste-mrc-09", duracao_minutos=3)
    assert (resposta["situacao"], resposta["duracaoLeilaoMinutos"]) == ("CONVERTIDA", 3)
    with amb.repo.transacao():
        negociacao = amb.repo.obter_negociacao(resposta["negociacaoId"])
    assert (negociacao["iniciaEm"], negociacao["encerraEm"]) == (t("12:00"), t("12:03"))
    iniciado = amb.publicados("leilao_iniciado")[-1]
    assert iniciado["payload"]["encerraEm"] == "2026-11-20T12:03:00.000Z"
    validar_schema("leilao_iniciado", iniciado)


def test_minutos_recusados_nao_deixam_nada_no_banco(amb):
    amb.oferta("34000000-0000-4000-8000-0000000000aa", fornecedor="30000000-0000-4000-8000-0000000000bb",
               produto=P, preco="7.90", quantidade="10.00", origem=None, hora="11:50")   # segunda elegível
    sugestao = amb.sugestao_ativa()["sugestaoId"]
    assert erro(amb.mercado.aceitar, FORN_X, sugestao, OF_X, D("60"), "teste-mrc-09",
                duracao_minutos=3) == "DURACAO_EM_MINUTOS_NAO_PERMITIDA"
    with amb.repo.transacao():
        assert amb.repo.listar_aceites(sugestao) == []
        assert amb.repo.obter_sugestao(sugestao)["situacao"] == "ABERTA"
    assert amb.publicados("leilao_iniciado") == []
