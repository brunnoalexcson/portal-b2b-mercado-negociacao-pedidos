"""DG-70 (professor, 27/11): duração do leilão de 24 h por padrão, definida pelo fornecedor no primeiro aceite.

DG-73: duração em minutos, só no primeiro aceite e quando ele já fecha o lote."""
from decimal import Decimal

from tests.cenarios import FORN_X, FORN_Y, OF_X, OF_Y, P, Ambiente, erro, t, validar_schema
from tests.test_http import api, corpo, s1  # noqa: F401  (fixture e utilitários da API)

D = Decimal


def _aceitar(amb, empresa, sugestao, oferta, quantidade, hora, duracao=None):
    amb.em(hora)
    return amb.mercado.aceitar(empresa, sugestao, oferta, D(quantidade), "teste-mrc-09", duracao_horas=duracao)


def test_primeiro_aceite_define_a_duracao_e_os_seguintes_nao_mudam():
    amb = Ambiente().cenario_e()
    s1_id = amb.sugestao_ativa()["sugestaoId"]
    assert _aceitar(amb, FORN_X, s1_id, OF_X, "60.00", "12:00", 48)["duracaoLeilaoHoras"] == 48
    fechado = _aceitar(amb, FORN_Y, s1_id, OF_Y, "40.00", "12:05", 12)
    assert (fechado["situacao"], fechado["duracaoLeilaoHoras"]) == ("CONVERTIDA", 48)
    payload = amb.publicados("leilao_iniciado")[-1]["payload"]
    assert (payload["iniciaEm"], payload["encerraEm"]) == ("2026-11-20T12:05:00.000Z", "2026-11-22T12:05:00.000Z")


def test_sem_duracao_vale_o_padrao_de_24_horas():
    amb = Ambiente().cenario_e()
    s1_id = amb.sugestao_ativa()["sugestaoId"]
    assert _aceitar(amb, FORN_X, s1_id, OF_X, "60.00", "12:00")["duracaoLeilaoHoras"] == 24
    _aceitar(amb, FORN_Y, s1_id, OF_Y, "40.00", "12:05", 72)
    assert amb.publicados("leilao_iniciado")[-1]["payload"]["encerraEm"] == "2026-11-21T12:05:00.000Z"


def test_sugestao_que_volta_a_aberta_esquece_a_duracao():
    amb = Ambiente().cenario_e()
    s1_id = amb.sugestao_ativa()["sugestaoId"]
    _aceitar(amb, FORN_X, s1_id, OF_X, "60.00", "12:00", 48)
    amb.remover(FORN_X, s1_id, OF_X, hora="12:01")
    assert amb.sugestao(s1_id)["duracaoLeilaoHoras"] is None
    assert _aceitar(amb, FORN_X, s1_id, OF_X, "60.00", "12:02")["duracaoLeilaoHoras"] == 24


def test_duracao_pela_api(api):  # noqa: F811
    api.amb.cenario_e()
    caminho = f"/api/v1/mercado/sugestoes-leilao/{s1(api)}/aceites"
    for invalido in ("0", "-1", "1.5", "48.0", "\"48\"", "true", "null", "1000000"):
        resposta = api.post(caminho, empresa=FORN_X, escopo="SUPPLIER",
                            texto=f'{{"fornecimentoId": "{OF_X}", "quantidade": 60, "duracaoLeilaoHoras": {invalido}}}')
        assert (resposta.status_code, corpo(resposta)["codigo"]) == (422, "VALIDACAO_INVALIDA"), invalido
    valido = api.post(caminho, empresa=FORN_X, escopo="SUPPLIER",
                      corpo={"fornecimentoId": OF_X, "quantidade": 60, "duracaoLeilaoHoras": 999999})
    assert (valido.status_code, corpo(valido)["duracaoLeilaoHoras"]) == (201, 999999)


# ---------------------------------------------------------------- DG-73: duração em minutos (demonstração)

def _um_fornecedor() -> Ambiente:
    """Milho só com a oferta da FORN_X (60) contra a demanda de 50 + 80: a FORN_X é a única elegível."""
    amb = Ambiente()
    amb.produto(P, "Milho em grão", hora="11:00")
    amb.oferta(OF_X)
    amb.dem_a()
    amb.dem_b()
    amb.em("12:00")
    return amb


def _aceitar_min(amb, empresa, sugestao, oferta, quantidade, hora, minutos, horas=None):
    amb.em(hora)
    return amb.mercado.aceitar(empresa, sugestao, oferta, D(quantidade), "teste-mrc-09", duracao_horas=horas,
                               duracao_minutos=minutos)


def test_minutos_com_um_so_fornecedor_fecham_o_lote_e_encerram_minutos_depois():
    amb = _um_fornecedor()
    s1_id = amb.sugestao_ativa()["sugestaoId"]
    resposta = _aceitar_min(amb, FORN_X, s1_id, OF_X, "60.00", "12:00", 3)
    assert (resposta["situacao"], resposta["duracaoLeilaoMinutos"], resposta["duracaoLeilaoHoras"]) == (
        "CONVERTIDA", 3, None)
    assert resposta["negociacaoId"] is not None
    iniciado = amb.publicados("leilao_iniciado")[-1]
    assert (iniciado["payload"]["iniciaEm"], iniciado["payload"]["encerraEm"]) == (
        "2026-11-20T12:00:00.000Z", "2026-11-20T12:03:00.000Z")
    validar_schema("leilao_iniciado", iniciado)
    validar_schema("modo_negociacao_definido", amb.publicados("modo_negociacao_definido")[-1])
    with amb.repo.transacao():
        negociacao = amb.repo.obter_negociacao(resposta["negociacaoId"])
    assert negociacao["encerraEm"] == t("12:03")


def test_minutos_com_dois_fornecedores_elegiveis_dao_422_e_nada_fica_gravado():
    amb = Ambiente().cenario_e()
    s1_id = amb.sugestao_ativa()["sugestaoId"]
    antes = amb.sugestao(s1_id)
    assert erro(_aceitar_min, amb, FORN_X, s1_id, OF_X, "60.00", "12:00", 3) == "DURACAO_EM_MINUTOS_NAO_PERMITIDA"
    depois = amb.sugestao(s1_id)
    assert (depois["situacao"], depois["janelaEncerraEm"]) == ("ABERTA", None) and depois == antes
    with amb.repo.transacao():
        assert amb.repo.listar_aceites(s1_id) == []
    assert amb.publicados("leilao_iniciado") == []
    # reenviado sem os minutos, o aceite passa como sempre
    assert _aceitar(amb, FORN_X, s1_id, OF_X, "60.00", "12:01")["situacao"] == "EM_FORMACAO"


def test_minutos_num_aceite_que_nao_e_o_primeiro_dao_422():
    amb = Ambiente().cenario_e()
    s1_id = amb.sugestao_ativa()["sugestaoId"]
    _aceitar(amb, FORN_X, s1_id, OF_X, "60.00", "12:00", 1)
    # o aceite da FORN_Y fecharia o lote, mas só o primeiro aceite define a duração (DG-70)
    assert erro(_aceitar_min, amb, FORN_Y, s1_id, OF_Y, "40.00", "12:05", 3) == "DURACAO_EM_MINUTOS_NAO_PERMITIDA"
    sugestao = amb.sugestao(s1_id)
    assert (sugestao["situacao"], sugestao["duracaoLeilaoHoras"]) == ("EM_FORMACAO", 1)
    assert amb.publicados("leilao_iniciado") == []


def test_minutos_pela_api(api):  # noqa: F811
    api.amb.cenario_e()
    caminho = f"/api/v1/mercado/sugestoes-leilao/{s1(api)}/aceites"
    for invalido in ("0", "60", "-1", "1.5", "3.0", "\"3\"", "true", "null"):
        texto = f'{{"fornecimentoId": "{OF_X}", "quantidade": 60, "duracaoLeilaoMinutos": {invalido}}}'
        resposta = api.post(caminho, empresa=FORN_X, escopo="SUPPLIER", texto=texto)
        assert (resposta.status_code, corpo(resposta)["codigo"]) == (422, "VALIDACAO_INVALIDA"), invalido
    juntos = api.post(caminho, empresa=FORN_X, escopo="SUPPLIER",
                      corpo={"fornecimentoId": OF_X, "quantidade": 60, "duracaoLeilaoHoras": 1,
                             "duracaoLeilaoMinutos": 3})
    assert (juntos.status_code, corpo(juntos)["codigo"]) == (422, "VALIDACAO_INVALIDA")
    # dois elegíveis no cenário E: os minutos são recusados com a mensagem própria
    recusado = api.post(caminho, empresa=FORN_X, escopo="SUPPLIER",
                        corpo={"fornecimentoId": OF_X, "quantidade": 60, "duracaoLeilaoMinutos": 3})
    assert (recusado.status_code, corpo(recusado)["codigo"]) == (422, "DURACAO_EM_MINUTOS_NAO_PERMITIDA")
    assert "única fornecedora elegível" in corpo(recusado)["detail"]
    sem_minutos = api.post(caminho, empresa=FORN_X, escopo="SUPPLIER",
                           corpo={"fornecimentoId": OF_X, "quantidade": 60})
    assert (sem_minutos.status_code, corpo(sem_minutos)["duracaoLeilaoMinutos"]) == (201, None)


def test_minutos_no_segundo_aceite_sao_recusados_antes_de_fechar_o_lote(caplog):
    amb = Ambiente().cenario_e()
    s1_id = amb.sugestao_ativa()["sugestaoId"]
    _aceitar(amb, FORN_X, s1_id, OF_X, "60.00", "12:00")
    with caplog.at_level("INFO"):
        assert erro(_aceitar_min, amb, FORN_Y, s1_id, OF_Y, "40.00", "12:05", 3) == "DURACAO_EM_MINUTOS_NAO_PERMITIDA"
    # a recusa vem antes do aceite ser gravado: o lote nem chega a fechar, e o log não fala em leilão iniciado
    assert "Leilão iniciado" not in caplog.text


def test_dominio_tambem_valida_os_minutos():
    amb = _um_fornecedor()
    s1_id = amb.sugestao_ativa()["sugestaoId"]
    for invalido in (0, -1, 60, True, 1.5, "3"):
        codigo = erro(_aceitar_min, amb, FORN_X, s1_id, OF_X, "60.00", "12:00", invalido)
        assert codigo == "VALIDACAO_INVALIDA", invalido
    assert erro(_aceitar_min, amb, FORN_X, s1_id, OF_X, "60.00", "12:00", 3, horas=1) == "VALIDACAO_INVALIDA"
    assert amb.sugestao(s1_id)["situacao"] == "ABERTA"
    assert _aceitar_min(amb, FORN_X, s1_id, OF_X, "60.00", "12:00", 59)["situacao"] == "CONVERTIDA"
    assert amb.publicados("leilao_iniciado")[-1]["payload"]["encerraEm"] == "2026-11-20T12:59:00.000Z"


def test_openapi_documenta_a_exclusividade(api):  # noqa: F811
    schema = api.cliente.get("/openapi.json").json()
    corpo_aceite = schema["paths"]["/api/v1/mercado/sugestoes-leilao/{sugestaoId}/aceites"]["post"]["requestBody"]
    json_schema = corpo_aceite["content"]["application/json"]["schema"]
    assert json_schema["not"] == {"required": ["duracaoLeilaoHoras", "duracaoLeilaoMinutos"]}
    assert "DG-73" in json_schema["properties"]["duracaoLeilaoMinutos"]["description"]
