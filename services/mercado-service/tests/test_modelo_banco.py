"""DG-73: o Mercado sobre o modelo do Banco — o que fica em `public.mercado` e o que é lido do resto do `public`."""
from decimal import Decimal

import pytest

from app.dominio import id_sugestao
from tests.cenarios import (
    ANAPOLIS, COMP_A, COMP_B, DEM_A, DEM_B, FORN_X, FORN_Y, FORN_Z, OF_X, OF_Y, P, Ambiente, contratos_disponiveis,
    erro, t, validar_schema,
)

D = Decimal
OF_V = "34000000-0000-4000-8000-000000000005"
COLUNAS = {"linhaId", "negociacaoId", "produtoId", "fornecimentoId", "demandaId", "modo", "status", "quantidade",
           "precoUnitario", "participacao", "duracaoHoras", "criadaEm"}


def linhas_gravadas(amb) -> list[dict]:
    return sorted(amb.repo.tabela("mercado").values(), key=lambda linha: linha["fornecimentoId"])


def test_direta_grava_uma_linha_com_a_demanda():
    amb = Ambiente().cenario_s()
    negociacao = amb.direta(COMP_A, DEM_A, OF_Y, "30", hora="12:05")["negociacaoId"]
    [linha] = linhas_gravadas(amb)
    assert set(linha) == COLUNAS
    assert {campo: linha[campo] for campo in COLUNAS - {"linhaId"}} == {
        "negociacaoId": negociacao, "produtoId": P, "fornecimentoId": OF_Y, "demandaId": DEM_A,
        "modo": "VENDA_DIRETA", "status": "ABERTO", "quantidade": D("30.00"), "precoUnitario": D("7.50"),
        "participacao": D("1.0000"), "duracaoHoras": None, "criadaEm": t("12:05")}
    amb.fechar(negociacao, "ENCERRADO", [(OF_Y, "25")], comprador=COMP_A, hora="12:30")
    [linha] = linhas_gravadas(amb)
    assert (linha["status"], linha["quantidade"]) == ("ENCERRADO", D("25.00"))
    assert amb.mercado.demanda(COMP_A, DEM_A)["saldo"] == 25


def test_lote_em_formacao_e_leilao_nas_linhas():
    amb = Ambiente().cenario_e()
    s1 = amb.sugestao_ativa()["sugestaoId"]
    amb.aceitar(FORN_X, s1, OF_X, "60", hora="12:00")
    [aceite] = linhas_gravadas(amb)
    assert (aceite["status"], aceite["modo"], aceite["demandaId"], aceite["participacao"], aceite["criadaEm"]) == (
        "FORMACAO", "LEILAO_DIRETO", None, None, t("12:00"))
    resposta = amb.aceitar(FORN_Y, s1, OF_Y, "40", hora="12:10")
    x, y = linhas_gravadas(amb)
    assert {x["negociacaoId"], y["negociacaoId"]} == {resposta["negociacaoId"]} == {aceite["negociacaoId"]}
    assert [(linha["status"], linha["quantidade"], linha["participacao"], linha["duracaoHoras"], linha["criadaEm"])
            for linha in (x, y)] == [("ABERTO", D("60.00"), D("0.6154"), 24, t("12:10")),
                                     ("ABERTO", D("40.00"), D("0.3846"), 24, t("12:10"))]


def test_fechamento_do_leilao_com_alocacao_parcial():
    """A linha sem alocação fica RECUSADO; o vencedor recebe a demanda e o saldo dela cai do alocado."""
    amb = Ambiente()
    l1 = amb.cenario_l()
    amb.fechar(l1, "ENCERRADO", [(OF_X, "60")], comprador=COMP_B, demanda=DEM_B, hora="2026-11-21T12:10:00.000Z")
    x, y = linhas_gravadas(amb)
    assert [(linha["status"], linha["quantidade"], linha["demandaId"]) for linha in (x, y)] == [
        ("ENCERRADO", D("60.00"), DEM_B), ("RECUSADO", D("40.00"), None)]
    resposta = amb.mercado.demanda(COMP_B, DEM_B)
    assert (resposta["saldo"], resposta["situacao"]) == (20, "AGUARDANDO")
    assert amb.mercado.negociacao(COMP_B, "BUYER", l1)["situacao"] == "CONCLUIDA"
    assert amb.mercado.negociacao(COMP_B, "BUYER", l1)["demandaId"] is None   # RN-12: o leilão não mostra quem venceu


def test_destino_vem_do_endereco_principal_do_comprador():
    amb = Ambiente().cenario_s()
    assert amb.mercado.demanda(COMP_A, DEM_A)["destino"] == ANAPOLIS
    amb.repo.gravar_endereco(COMP_A, None)
    assert amb.mercado.demanda(COMP_A, DEM_A)["destino"] is None
    amb.direta(COMP_A, DEM_A, OF_Y, "10", hora="12:05")
    [mensagem] = amb.publicados("modo_negociacao_definido")
    assert mensagem["payload"]["demandas"][0]["destino"] is None
    if contratos_disponiveis():
        validar_schema("modo_negociacao_definido", mensagem)


def test_prazo_e_o_fim_do_dia_da_data_limite():
    amb = Ambiente().cenario_s()
    resposta = amb.mercado.demanda(COMP_A, DEM_A)
    assert (resposta["prazoDesejado"], resposta["recebidaEm"]) == (t("2026-11-30T23:59:59.000Z"), t("11:55"))
    amb.direta(COMP_A, DEM_A, OF_Y, "10", hora="12:05")
    payload = amb.publicados("modo_negociacao_definido")[0]["payload"]["demandas"][0]
    assert payload["prazoDesejado"] == "2026-11-30T23:59:59.000Z"


def test_aceite_repetido_com_a_chave_devolve_o_mesmo_resultado():
    amb = Ambiente().cenario_e()
    amb.oferta(OF_V, FORN_Z, P, "8.30", "10", origem=None, hora="11:58")
    s1 = amb.sugestao_ativa()["sugestaoId"]
    primeira = amb.mercado.aceitar(FORN_X, s1, OF_X, D("60"), "c-1", idempotente=True)
    assert amb.mercado.aceitar(FORN_X, s1, OF_X, D("60"), "c-1", idempotente=True) == primeira
    assert erro(amb.mercado.aceitar, FORN_X, s1, OF_X, D("50"), "c-1", idempotente=True) == "ACEITE_JA_REGISTRADO"
    amb.aceitar(FORN_Y, s1, OF_Y, "40", hora="12:05")
    convertida = amb.mercado.aceitar(FORN_Z, s1, OF_V, D("10"), "c-2", idempotente=True)
    assert convertida["situacao"] == "CONVERTIDA"
    repetida = amb.mercado.aceitar(FORN_Z, s1, OF_V, D("10"), "c-2", idempotente=True)
    assert (repetida["situacao"], repetida["negociacaoId"], repetida["quantidadeNoLote"]) == (
        "CONVERTIDA", convertida["negociacaoId"], 110)
    assert len(amb.publicados("leilao_iniciado")) == 1
    assert erro(amb.aceitar, FORN_Z, s1, OF_V, "10") == "FORNECEDOR_EM_LEILAO"


def test_janela_continua_a_do_primeiro_aceite_quando_ele_sai():
    """RN-18: todas as linhas do lote guardam o instante do primeiro aceite; a saída dele não estende a janela."""
    amb = Ambiente().cenario_e()
    amb.oferta(OF_V, FORN_Z, P, "8.30", "10", origem=None, hora="11:58")
    s1 = amb.sugestao_ativa()["sugestaoId"]
    amb.aceitar(FORN_X, s1, OF_X, "60", hora="12:00")
    amb.aceitar(FORN_Y, s1, OF_Y, "40", hora="12:20")
    amb.remover(FORN_X, s1, OF_X, hora="12:30")
    assert amb.sugestao(s1)["janelaEncerraEm"] == t("13:00")
    assert amb.prazos("13:00") == 1
    [leilao] = amb.publicados("leilao_iniciado")
    assert [item["fornecimentoId"] for item in leilao["payload"]["itens"]] == [OF_Y]


def test_sugestao_e_a_do_produto():
    amb = Ambiente().cenario_e()
    assert amb.sugestao_ativa()["sugestaoId"] == id_sugestao(P) == amb.mercado.balanco(P)["sugestaoId"]
    assert id_sugestao(P) != id_sugestao(DEM_A)


def test_linha_respeita_as_restricoes_da_tabela():
    """As mesmas restrições do 001_mercado.sql no dublê: chave única (negociação, oferta) e quantidade > 0."""
    from tests.dubles import ViolacaoDeRestricao
    amb = Ambiente().cenario_s()
    amb.direta(COMP_A, DEM_A, OF_Y, "10", hora="12:05")
    [linha] = linhas_gravadas(amb)
    with amb.repo.transacao():
        with pytest.raises(ViolacaoDeRestricao):
            amb.repo.inserir_linha({**linha, "linhaId": "outra"})
    with amb.repo.transacao():
        with pytest.raises(ViolacaoDeRestricao):
            amb.repo.atualizar_linha({**linha, "quantidade": D("0")})
