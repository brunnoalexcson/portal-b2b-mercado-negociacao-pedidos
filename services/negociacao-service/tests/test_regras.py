"""Testes unitários das funções puras de `app/dominio.py` e `app/contratos.py`."""
import copy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID

import pytest

from app.contratos import (
    MAX_QUANTIDADE, MAX_VALOR, EventoInvalido, chave_dlt, corpo_lance, corpo_proposta, corpo_vazio, evento_dlt,
    negociacao_fechada, pedido_temporario_leilao, validar_evento,
)
from app.dominio import (
    Ator, aceitando, acoes_leilao, acoes_permitidas, alocacao, detalhe_direta, detalhe_leilao, fornecedor_do_leilao,
    incremento_minimo, lance, lance_com_sigilo, leilao_aberto, oferta_leilao, participante, participacoes, ratear,
    recalcular_lote, resumo, sigilo, visivel,
)
from app.jsonio import fingerprint, loads
from tests.cenarios import (
    COMP_X, COMP_Y, CORR_L1, D1, DEM_Y, FORN_A, FORN_B, FORN_C, L1, OF_A, OF_B, OF_D, P, PT_A, PT_B, PT_D,
    confirmar_reserva, evento_d1, evento_l1, t,
)

D = Decimal
REMOVER = object()
T0 = t("12:00:00")
EXPIRA = T0 + timedelta(hours=48)


def _negociacao_direta(**alteracoes) -> dict:
    base = {
        "negociacaoId": D1,
        "modo": "VENDA_DIRETA",
        "status": "ABERTO",
        "produtoId": P,
        "dataInicio": T0,
        "dataFim": None,
        "quantidadeTotal": None,
        "precoInicial": None,
        "incrementoMinimo": None,
        "incrementoMinimoPercentual": None,
        "melhorLanceId": None,
        "totalLances": 0,
        "compradorId": COMP_X,
        "fornecimentoId": OF_B,
        "fornecedorId": FORN_B,
        "quantidade": D("10"),
        "precoOferta": D("130"),
        "precoAtual": D("125.5"),
        "vez": "BUYER",
        "compraImediata": False,
        "expiraEm": EXPIRA,
        "reservaSituacao": "PENDENTE",
        "pedidoId": PT_D,
        "totalPropostas": 1,
        "correlationId": "teste-neg-02",
        "criadoEm": T0,
        "encerradoEm": None,
    }
    base.update(alteracoes)
    return base


def _com(mensagem: dict, caminho: str, valor) -> dict:
    copia = copy.deepcopy(mensagem)
    alvo = copia
    *partes, ultimo = caminho.split(".")
    for parte in partes:
        alvo = alvo[int(parte)] if parte.isdigit() else alvo[parte]
    if valor is REMOVER:
        del alvo[ultimo]
    else:
        alvo[ultimo] = valor
    return copia


# ---------------------------------------------------------------- app/dominio.py

def test_participante_e_visivel():
    direta = _negociacao_direta()
    leilao = _negociacao_direta(negociacaoId=L1, modo="LEILAO_DIRETO")

    comprador = Ator("u1", COMP_X, "BUYER")
    fornecedor = Ator("u2", FORN_B, "SUPPLIER")
    outro_comprador = Ator("u3", COMP_Y, "BUYER")
    outro_fornecedor = Ator("u4", FORN_A, "SUPPLIER")
    escopo_invertido_comp = Ator("u5", COMP_X, "SUPPLIER")
    escopo_invertido_forn = Ator("u6", FORN_B, "BUYER")
    transportadora = Ator("u7", COMP_X, "CARRIER")

    assert participante(direta, comprador) is True
    assert participante(direta, fornecedor) is True
    assert participante(direta, outro_comprador) is False
    assert participante(direta, outro_fornecedor) is False
    assert participante(direta, escopo_invertido_comp) is False
    assert participante(direta, escopo_invertido_forn) is False
    assert participante(direta, transportadora) is False

    assert visivel(direta, comprador) is True
    assert visivel(direta, fornecedor) is True
    assert visivel(direta, outro_comprador) is False
    assert visivel(leilao, outro_comprador) is True
    assert visivel(leilao, outro_fornecedor) is True


def test_acoes_permitidas_casos_de_borda():
    comprador = Ator("u1", COMP_X, "BUYER")
    fornecedor = Ator("u2", FORN_B, "SUPPLIER")
    estranho = Ator("u3", COMP_Y, "BUYER")

    aberta_pendente = _negociacao_direta(vez="BUYER", reservaSituacao="PENDENTE")
    assert acoes_permitidas(aberta_pendente, comprador, T0) == ["PROPOR", "RECUSAR"]
    assert acoes_permitidas(aberta_pendente, fornecedor, T0) == ["RECUSAR"]
    assert acoes_permitidas(aberta_pendente, estranho, T0) == []

    aberta_confirmada = _negociacao_direta(vez="BUYER", reservaSituacao="CONFIRMADA")
    assert acoes_permitidas(aberta_confirmada, comprador, T0) == ["PROPOR", "ACEITAR", "RECUSAR"]
    assert acoes_permitidas(aberta_confirmada, fornecedor, T0) == ["RECUSAR"]

    vez_fornecedor = _negociacao_direta(vez="SUPPLIER", reservaSituacao="CONFIRMADA")
    assert acoes_permitidas(vez_fornecedor, fornecedor, T0) == ["PROPOR", "ACEITAR", "RECUSAR"]
    assert acoes_permitidas(vez_fornecedor, comprador, T0) == ["RECUSAR"]

    # Compra imediata, prazo exatamente igual a expiraEm e estados finais não permitem ações.
    assert acoes_permitidas(_negociacao_direta(compraImediata=True, reservaSituacao="CONFIRMADA"), comprador, T0) == []
    assert acoes_permitidas(aberta_confirmada, comprador, EXPIRA) == []
    assert acoes_permitidas(aberta_confirmada, comprador, EXPIRA + timedelta(seconds=1)) == []
    for status_final in ("ENCERRADO", "RECUSADO", "EXPIRADO"):
        assert acoes_permitidas(_negociacao_direta(status=status_final), comprador, T0) == []


def test_alocacao_quantiza_e_arredonda_half_up():
    neg = _negociacao_direta(quantidade=D("3"), pedidoId=PT_D)
    aloc = alocacao(neg, D("10.005"))
    assert aloc == {
        "fornecimentoId": OF_B,
        "fornecedorId": FORN_B,
        "pedidoId": PT_D,
        "quantidade": 3,
        "valorUnitario": D("10.01"),
        "valorTotal": D("30.02"),
    }
    assert type(aloc["quantidade"]) is int


def test_resumo_oculta_data_inicio_na_direta_e_mantem_no_leilao():
    direta = _negociacao_direta()
    assert resumo(direta) == {
        "negociacaoId": D1,
        "modo": "VENDA_DIRETA",
        "status": "ABERTO",
        "produtoId": P,
        "dataInicio": None,
        "dataFim": None,
        "expiraEm": EXPIRA,
        "criadoEm": T0,
    }

    fim = T0 + timedelta(hours=3)
    leilao = _negociacao_direta(negociacaoId=L1, modo="LEILAO_DIRETO", status="AGUARDANDO_RESERVAS",
                                dataInicio=T0, dataFim=fim, expiraEm=None)
    assert resumo(leilao) == {
        "negociacaoId": L1,
        "modo": "LEILAO_DIRETO",
        "status": "AGUARDANDO_RESERVAS",
        "produtoId": P,
        "dataInicio": T0,
        "dataFim": fim,
        "expiraEm": None,
        "criadoEm": T0,
    }


def test_detalhe_direta_formata_decimais_e_omite_campos_internos():
    ator = Ator("u1", COMP_X, "BUYER")
    neg = _negociacao_direta(quantidade=D("10"), precoOferta=D("130"), precoAtual=D("125.5"),
                             reservaSituacao="CONFIRMADA")
    detalhe = detalhe_direta(neg, ator, T0)

    assert detalhe["quantidade"] == D("10.00")
    assert detalhe["precoOferta"] == D("130.00")
    assert detalhe["precoAtual"] == D("125.50")
    assert detalhe["acoesPermitidas"] == ["PROPOR", "ACEITAR", "RECUSAR"]
    assert "pedidoId" not in detalhe
    assert "correlationId" not in detalhe
    assert "dataInicio" not in detalhe


# ---------------------------------------------------------------- app/contratos.py

def test_validar_evento_aceita_mensagens_validas_e_modo_leilao():
    ev_direta = validar_evento("modo_negociacao_definido", evento_d1())
    assert ev_direta.payload["quantidade"] == D("10.00")
    assert ev_direta.payload["precoUnitario"] == D("130.00")
    assert ev_direta.payload["compraImediata"] is False

    # Com modo LEILAO_DIRETO, os demais campos do payload não são exigidos (RN-02).
    msg_leilao = _com(evento_d1(), "payload", {"negociacaoId": L1, "modo": "LEILAO_DIRETO"})
    assert validar_evento("modo_negociacao_definido", msg_leilao).payload == {
        "negociacaoId": L1, "modo": "LEILAO_DIRETO",
    }

    # Instante com deslocamento diferente de Z e número inteiro também são aceitos.
    msg_fuso = _com(evento_d1(), "timestamp", "2026-11-20T09:00:00-03:00")
    msg_fuso = _com(msg_fuso, "payload.ofertas.0.quantidade", 10)
    assert validar_evento("modo_negociacao_definido", msg_fuso).payload["quantidade"] == D("10")

    ev_pedido = validar_evento("pedido_atualizado", confirmar_reserva())
    assert ev_pedido.payload["reservaSituacao"] == "CONFIRMADA"


@pytest.mark.parametrize("caminho,valor", [
    ("payload.ofertas.0.quantidade", "10.00"),
    ("payload.ofertas.0.quantidade", True),
    ("payload.ofertas.0.quantidade", False),
    ("payload.ofertas.0.quantidade", 10.0),
    ("payload.ofertas.0.quantidade", float("nan")),
    ("payload.ofertas.0.quantidade", D("10.001")),
    ("payload.ofertas.0.quantidade", D("0")),
    ("payload.ofertas.0.quantidade", D("-1.00")),
    ("payload.ofertas.0.quantidade", MAX_QUANTIDADE + D("0.01")),
    ("payload.ofertas.0.quantidade", D("10.50")),
    ("payload.ofertas.0.quantidade", MAX_QUANTIDADE + 1),
    ("payload.ofertas.0.precoUnitario", "130.00"),
    ("payload.ofertas.0.precoUnitario", True),
    ("payload.ofertas.0.precoUnitario", 130.0),
    ("payload.ofertas.0.precoUnitario", D("130.999")),
    ("payload.ofertas.0.precoUnitario", MAX_VALOR + D("0.01")),
    ("payload.produtoId", "x" * 65),
    ("payload.produtoId", "   "),
    ("payload.produtoId", "milho-1"),
    ("payload.demandas.0.compradorId", "x" * 65),
    ("payload.ofertas.0.fornecimentoId", "x" * 65),
    ("payload.ofertas.0.fornecedorId", "x" * 65),
    ("payload.negociacaoId", "nao-e-uuid"),
    ("payload.modo", "LEILAO_REVERSO"),
    ("payload.compraImediata", "false"),
    ("payload.compraImediata", 1),
    ("timestamp", "2026-11-20T12:00:00"),
    ("timestamp", "data-invalida"),
    ("timestamp", 12345),
    ("campoExtra", "fora-do-envelope"),
    ("eventId", "   "),
    ("eventType", "pedido_atualizado"),
    ("eventVersion", "2.0"),
    ("source", "pedidos-service"),
    ("correlationId", "invalido com espaco"),
    ("correlationId", "a" * 129),
    ("aggregateId", ""),
    ("aggregateId", "a" * 129),
    ("payload", []),
])
def test_validar_evento_recusa_casos_de_borda(caminho, valor):
    with pytest.raises(EventoInvalido):
        validar_evento("modo_negociacao_definido", _com(evento_d1(), caminho, valor))


def test_validar_evento_recusa_objeto_nao_dict_e_pedido_atualizado_com_id_longo():
    with pytest.raises(EventoInvalido):
        validar_evento("pedido_atualizado", ["lista"])
    for campo in ("pedidoId", "negociacaoId", "fornecimentoId"):
        with pytest.raises(EventoInvalido):
            validar_evento("pedido_atualizado", _com(confirmar_reserva(), f"payload.{campo}", "x" * 65))


def test_chave_dlt_e_evento_dlt():
    assert chave_dlt({"aggregateId": D1, "eventId": "e-1"}) == D1
    assert chave_dlt({"aggregateId": "", "eventId": "e-1"}) == "e-1"
    assert chave_dlt({"aggregateId": "a" * 129, "eventId": 99}) == "99"
    assert chave_dlt({"eventId": "a" * 129}) == "desconhecido"
    assert chave_dlt({"eventId": ""}) == "desconhecido"
    assert chave_dlt({"eventId": None}) == "desconhecido"
    assert chave_dlt("nao-dict") == "desconhecido"

    chave, env = evento_dlt(
        "pedido_atualizado", {"aggregateId": PT_D, "correlationId": "corr-ok"},
        "EVENTO_INVALIDO", "x" * 600, "", 1, T0,
    )
    assert chave == PT_D == env["aggregateId"]
    assert env["correlationId"] == "corr-ok"
    assert len(env["payload"]["detalhe"]) == 500

    _, env_sem_corr = evento_dlt("pedido_atualizado", {"correlationId": "inválida!"}, "EVENTO_INVALIDO", "", "", 1, T0)
    assert UUID(env_sem_corr["correlationId"]).version == 4
    assert env_sem_corr["payload"]["detalhe"] == "EVENTO_INVALIDO"


def test_aceitando_status_e_limite_de_prazo():
    neg = _negociacao_direta()
    assert aceitando(neg, T0) is True
    assert aceitando(neg, EXPIRA - timedelta(milliseconds=1)) is True
    assert aceitando(neg, EXPIRA) is False
    assert aceitando(neg, EXPIRA + timedelta(seconds=1)) is False
    for status_final in ("ENCERRADO", "RECUSADO", "EXPIRADO"):
        assert aceitando(_negociacao_direta(status=status_final), T0) is False


def test_corpo_proposta_valido_e_casos_invalidos():
    assert corpo_proposta({"precoUnitario": D("125.00")}) == D("125.00")
    assert corpo_proposta({"precoUnitario": 125}) == D("125")
    assert corpo_proposta({"precoUnitario": D("0.01")}) == D("0.01")
    assert corpo_proposta({"precoUnitario": MAX_VALOR}) == MAX_VALOR

    invalidos = [
        {"precoUnitario": "125.00"},
        {"precoUnitario": True},
        {"precoUnitario": False},
        {"precoUnitario": 125.0},
        {"precoUnitario": 0},
        {"precoUnitario": D("0.00")},
        {"precoUnitario": -1},
        {"precoUnitario": D("-0.01")},
        {"precoUnitario": D("125.001")},
        {"precoUnitario": D("125.00"), "extra": 1},
        {"precoUnitario": MAX_VALOR + D("0.01")},
        {},
        None,
        [],
    ]
    for caso in invalidos:
        with pytest.raises(EventoInvalido):
            corpo_proposta(caso)


def test_corpo_vazio_aceita_none_ou_dict_vazio_e_recusa_restante():
    assert corpo_vazio(None) == {}
    assert corpo_vazio({}) == {}

    for invalido in ({"precoUnitario": D("125.00")}, {"a": 1}, [], "", 0, False):
        with pytest.raises(EventoInvalido):
            corpo_vazio(invalido)


def test_fingerprint_normaliza_decimais_e_ordem_de_chaves():
    h_int = fingerprint(loads('{"precoUnitario": 125}'))
    h_1 = fingerprint(loads('{"precoUnitario": 125.0}'))
    h_2 = fingerprint(loads('{"precoUnitario": 125.00}'))
    assert h_int == h_1 == h_2

    assert fingerprint({"a": 1, "b": [D("2.0"), {"c": 3, "d": D("4.00")}]}) == fingerprint(
        {"b": [2, {"d": 4, "c": D("3.0")}], "a": D("1.00")},
    )
    assert h_2 != fingerprint({"precoUnitario": D("125.01")})
    assert fingerprint({"v": True}) != fingerprint({"v": 1})


# ---------------------------------------------------------------- leilão: regras puras e contrato

def _negociacao_leilao(**alteracoes) -> dict:
    fim = T0 + timedelta(hours=3)
    base = {
        "negociacaoId": L1,
        "modo": "LEILAO_DIRETO",
        "status": "ABERTO",
        "produtoId": P,
        "dataInicio": T0,
        "dataFim": fim,
        "quantidadeTotal": D("20"),
        "precoInicial": D("2550"),
        "incrementoMinimo": D("25.5"),
        "incrementoMinimoPercentual": D("1.00"),
        "melhorLanceId": None,
        "totalLances": 0,
        "compradorId": None,
        "fornecimentoId": None,
        "fornecedorId": None,
        "quantidade": None,
        "precoOferta": None,
        "precoAtual": None,
        "vez": None,
        "compraImediata": False,
        "expiraEm": None,
        "reservaSituacao": None,
        "pedidoId": None,
        "totalPropostas": 0,
        "correlationId": CORR_L1,
        "criadoEm": T0,
        "encerradoEm": None,
    }
    base.update(alteracoes)
    return base


def _ofertas_l1() -> list[dict]:
    return [
        {
            "negociacaoId": L1,
            "fornecimentoId": OF_A,
            "fornecedorId": FORN_A,
            "quantidade": D("5"),
            "precoUnitario": D("120"),
            "valorItem": D("600"),
            "participacao": D("0.2353"),
            "ordem": 1,
            "situacao": "CONFIRMADA",
            "pedidoId": PT_A,
        },
        {
            "negociacaoId": L1,
            "fornecimentoId": OF_B,
            "fornecedorId": FORN_B,
            "quantidade": D("15"),
            "precoUnitario": D("130"),
            "valorItem": D("1950"),
            "participacao": D("0.7647"),
            "ordem": 2,
            "situacao": "CONFIRMADA",
            "pedidoId": PT_B,
        },
    ]


def test_incremento_minimo_exemplo_rn05_piso_e_round_half_up():
    # Exemplo da RN-05: 600.00 x 1% = 6.00.
    assert incremento_minimo(D("600.00"), D("1.00")) == D("6.00")

    # Piso de 0.01 quando o produto fica abaixo de um centavo ou o percentual é zero.
    assert incremento_minimo(D("0.30"), D("1.00")) == D("0.01")
    assert incremento_minimo(D("0.01"), D("0.10")) == D("0.01")
    assert incremento_minimo(D("2550.00"), D("0")) == D("0.01")

    # Arredondamento ROUND_HALF_UP na 3ª casa decimal (0.005 sobe para 0.01; 0.0049 desce para 0.00).
    assert incremento_minimo(D("100.50"), D("1.00")) == D("1.01")
    assert incremento_minimo(D("100.49"), D("1.00")) == D("1.00")
    assert incremento_minimo(D("1000.01"), D("1.00")) == D("10.00")


def test_participacoes_soma_maior_resto_empate_piso_e_diferenca_negativa():
    # Uma oferta só dá sempre 1.0000.
    assert participacoes([D("600.00")]) == [D("1.0000")]

    # Maior resto: 110/360 = 0.30555... tem o maior resto (0.000055...), recebendo +0.0001 mesmo sendo o menor valor.
    partes_resto = participacoes([D("120.00"), D("130.00"), D("110.00")])
    assert partes_resto == [D("0.3333"), D("0.3611"), D("0.3056")]
    assert sum(partes_resto) == D("1.0000")

    # Empate de restos: o +0.0001 fica com a menor posição (índice 0).
    partes_empate = participacoes([D("100.00"), D("100.00"), D("100.00")])
    assert partes_empate == [D("0.3334"), D("0.3333"), D("0.3333")]
    assert sum(partes_empate) == D("1.0000")

    # Piso de 0.0001 e diferença negativa tirada da maior participação.
    partes_piso = participacoes([D("0.01"), D("1000.00")])
    assert partes_piso == [D("0.0001"), D("0.9999")]
    assert sum(partes_piso) == D("1.0000")

    partes_duplo_piso = participacoes([D("0.01"), D("0.01"), D("1000.00")])
    assert partes_duplo_piso == [D("0.0001"), D("0.0001"), D("0.9998")]
    assert sum(partes_duplo_piso) == D("1.0000")

    # Diferença negativa de -0.0004 em que a maior participação (0.0003) só pode ceder 0.0002 sem cair abaixo de 0.0001,
    # tirando o restante da seguinte de maior participação (empate pela menor posição).
    valores_limite = [D("3")] * 3333 + [D("0.2")] * 5
    partes_limite = participacoes(valores_limite)
    assert sum(partes_limite) == D("1.0000")
    assert min(partes_limite) == D("0.0001")
    assert partes_limite[0] == D("0.0001")
    assert partes_limite[1] == D("0.0001")
    assert partes_limite[2] == D("0.0003")
    assert partes_limite[-5:] == [D("0.0001")] * 5


def test_recalcular_lote_atualiza_negociacao_e_participacoes_do_lote():
    neg = _negociacao_leilao(incrementoMinimoPercentual=D("1.00"))
    ofertas = _ofertas_l1()
    lote = [ofertas[0]]

    recalcular_lote(neg, lote)

    assert neg["quantidadeTotal"] == D("5.00")
    assert neg["precoInicial"] == D("600.00")
    assert neg["incrementoMinimo"] == D("6.00")
    assert lote[0]["participacao"] == D("1.0000")
    # A oferta fora do lote não é alterada por recalcular_lote.
    assert ofertas[1]["participacao"] == D("0.7647")


def test_sigilo_comprador_fornecedor_do_leilao_terceiro_e_none():
    ofertas = _ofertas_l1()
    ofertas[1]["situacao"] = "RECUSADA"

    proprio_comprador = Ator("u1", COMP_X, "BUYER")
    outro_comprador = Ator("u2", COMP_Y, "BUYER")
    forn_confirmado = Ator("u3", FORN_A, "SUPPLIER")
    forn_recusado_como_buyer = Ator("u4", FORN_B, "BUYER")
    forn_terceiro = Ator("u5", FORN_C, "SUPPLIER")

    assert fornecedor_do_leilao(ofertas, forn_confirmado) is True
    assert fornecedor_do_leilao(ofertas, forn_recusado_como_buyer) is True
    assert fornecedor_do_leilao(ofertas, forn_terceiro) is False

    assert sigilo(COMP_X, ofertas, proprio_comprador) == COMP_X
    assert sigilo(COMP_X, ofertas, forn_confirmado) == COMP_X
    assert sigilo(COMP_X, ofertas, forn_recusado_como_buyer) == COMP_X
    assert sigilo(COMP_X, ofertas, outro_comprador) == "OCULTO"
    assert sigilo(COMP_X, ofertas, forn_terceiro) == "OCULTO"
    assert sigilo(None, ofertas, outro_comprador) is None
    assert sigilo(None, ofertas, forn_terceiro) is None


def test_acoes_leilao_escopo_status_conflito_e_prazo():
    ofertas = _ofertas_l1()
    ofertas[1]["situacao"] = "RECUSADA"
    leilao = _negociacao_leilao(status="ABERTO")
    fim = leilao["dataFim"]

    assert acoes_leilao(leilao, ofertas, Ator("u1", COMP_X, "BUYER"), T0) == ["DAR_LANCE"]
    assert acoes_leilao(leilao, ofertas, Ator("u1", COMP_X, "BUYER"), fim - timedelta(milliseconds=1)) == ["DAR_LANCE"]

    # Fornecedor do leilão (inclusive com oferta recusada e escopo BUYER), SUPPLIER, prazo vencido e outros status -> [].
    assert acoes_leilao(leilao, ofertas, Ator("u2", FORN_A, "BUYER"), T0) == []
    assert acoes_leilao(leilao, ofertas, Ator("u3", FORN_B, "BUYER"), T0) == []
    assert acoes_leilao(leilao, ofertas, Ator("u4", COMP_X, "SUPPLIER"), T0) == []
    assert acoes_leilao(leilao, ofertas, Ator("u5", FORN_C, "SUPPLIER"), T0) == []
    assert acoes_leilao(leilao, ofertas, Ator("u1", COMP_X, "BUYER"), fim) == []
    assert acoes_leilao(leilao, ofertas, Ator("u1", COMP_X, "BUYER"), fim + timedelta(seconds=1)) == []
    for status in ("AGUARDANDO_RESERVAS", "ENCERRADO", "DESERTO"):
        assert acoes_leilao(_negociacao_leilao(status=status), ofertas, Ator("u1", COMP_X, "BUYER"), T0) == []


def test_leilao_aberto_status_e_limites_de_data_fim():
    leilao = _negociacao_leilao(status="ABERTO")
    fim = leilao["dataFim"]

    assert leilao_aberto(leilao, T0) is True
    assert leilao_aberto(leilao, fim - timedelta(milliseconds=1)) is True
    assert leilao_aberto(leilao, fim) is False
    assert leilao_aberto(leilao, fim + timedelta(milliseconds=1)) is False
    for status in ("AGUARDANDO_RESERVAS", "ENCERRADO", "DESERTO"):
        assert leilao_aberto(_negociacao_leilao(status=status), T0) is False


def test_lance_e_lance_com_sigilo_formatam_valor_omitem_campos_internos_e_mascaram_concorrente():
    ofertas = _ofertas_l1()
    ofertas[1]["situacao"] = "RECUSADA"
    registro = {
        "lanceId": "33000000-0000-4000-8000-000000000002",
        "negociacaoId": L1,
        "compradorId": COMP_Y,
        "usuarioId": "c3000000-0000-4000-8000-000000000002",
        "valor": D("2600"),
        "demandaId": "36000000-0000-4000-8000-000000000002",
        "sequencia": 2,
        "criadoEm": T0,
    }

    sem_mascara = lance(registro)
    assert sem_mascara == {
        "lanceId": "33000000-0000-4000-8000-000000000002",
        "negociacaoId": L1,
        "compradorId": COMP_Y,
        "valor": D("2600.00"),
        "sequencia": 2,
        "criadoEm": T0,
    }
    assert "usuarioId" not in sem_mascara
    assert "demandaId" not in sem_mascara

    assert lance_com_sigilo(registro, ofertas, Ator("u1", COMP_Y, "BUYER"))["compradorId"] == COMP_Y
    assert lance_com_sigilo(registro, ofertas, Ator("u2", FORN_A, "SUPPLIER"))["compradorId"] == COMP_Y
    assert lance_com_sigilo(registro, ofertas, Ator("u3", FORN_B, "BUYER"))["compradorId"] == COMP_Y
    assert lance_com_sigilo(registro, ofertas, Ator("u4", COMP_X, "BUYER")) == {
        **sem_mascara,
        "compradorId": "OCULTO",
    }
    assert lance_com_sigilo(registro, ofertas, Ator("u5", FORN_C, "SUPPLIER"))["compradorId"] == "OCULTO"


def test_corpo_lance_valido_e_casos_invalidos():
    assert corpo_lance({"valor": D("2550.00")}) == (D("2550.00"), None)
    assert corpo_lance({"valor": 2550, "demandaId": None}) == (D("2550"), None)
    assert corpo_lance({"valor": D("0.01"), "demandaId": "dem_1.a-B"}) == (D("0.01"), "dem_1.a-B")
    assert corpo_lance({"valor": MAX_VALOR, "demandaId": "d" * 64}) == (MAX_VALOR, "d" * 64)

    invalidos = [
        {"valor": D("2550.00"), "demandaId": ""},
        {"valor": D("2550.00"), "demandaId": "d" * 65},
        {"valor": D("2550.00"), "demandaId": "dem 1"},
        {"valor": D("2550.00"), "demandaId": " "},
        {"valor": D("2550.00"), "demandaId": 1},
        {"valor": D("2550.00"), "demandaId": True},
        {"valor": D("2550.00"), "demandaId": []},
        {"valor": "2550.00"},
        {"valor": 0},
        {"valor": D("0.00")},
        {"valor": -1},
        {"valor": D("-0.01")},
        {"valor": D("2550.001")},
        {"valor": 2550.0},
        {"valor": True},
        {"valor": False},
        {"valor": MAX_VALOR + D("0.01")},
        {"valor": D("2550.00"), "extra": 1},
        {"demandaId": "dem-1"},
        {},
        None,
        [],
    ]
    for caso in invalidos:
        with pytest.raises(EventoInvalido):
            corpo_lance(caso)


def test_oferta_leilao_e_detalhe_leilao_formatam_campos_e_aplicam_sigilo():
    ofertas = _ofertas_l1()
    proj_oferta = oferta_leilao(ofertas[0])
    assert proj_oferta == {
        "negociacaoId": L1,
        "fornecimentoId": OF_A,
        "fornecedorId": FORN_A,
        "quantidade": D("5.00"),
        "precoUnitario": D("120.00"),
        "valorItem": D("600.00"),
        "participacao": D("0.2353"),
        "situacao": "CONFIRMADA",
    }
    assert "ordem" not in proj_oferta
    assert "pedidoId" not in proj_oferta

    leilao = _negociacao_leilao(compradorId=COMP_Y)
    detalhe_terceiro = detalhe_leilao(leilao, ofertas, None, Ator("u1", COMP_X, "BUYER"), T0)
    assert detalhe_terceiro["quantidadeTotal"] == D("20.00")
    assert detalhe_terceiro["precoInicial"] == D("2550.00")
    assert detalhe_terceiro["incrementoMinimo"] == D("25.50")
    assert detalhe_terceiro["melhorLance"] is None
    assert detalhe_terceiro["totalLances"] == 0
    assert detalhe_terceiro["compradorId"] == "OCULTO"
    assert detalhe_terceiro["acoesPermitidas"] == ["DAR_LANCE"]
    assert len(detalhe_terceiro["ofertas"]) == 2
    assert "incrementoMinimoPercentual" not in detalhe_terceiro
    assert "melhorLanceId" not in detalhe_terceiro
    assert "correlationId" not in detalhe_terceiro

    detalhe_fornecedor = detalhe_leilao(leilao, ofertas, None, Ator("u2", FORN_A, "SUPPLIER"), T0)
    assert detalhe_fornecedor["compradorId"] == COMP_Y
    assert detalhe_fornecedor["acoesPermitidas"] == []

    melhor = {
        "lanceId": "33000000-0000-4000-8000-000000000002",
        "negociacaoId": L1,
        "compradorId": COMP_Y,
        "usuarioId": "c3000000-0000-4000-8000-000000000002",
        "valor": D("2600"),
        "demandaId": "36000000-0000-4000-8000-000000000002",
        "sequencia": 2,
        "criadoEm": T0,
    }
    leilao_com_lance = _negociacao_leilao(melhorLanceId=melhor["lanceId"], totalLances=2)
    detalhe_concorrente = detalhe_leilao(leilao_com_lance, ofertas, melhor, Ator("u1", COMP_X, "BUYER"), T0)
    assert detalhe_concorrente["melhorLance"] == {
        "lanceId": melhor["lanceId"],
        "negociacaoId": L1,
        "compradorId": "OCULTO",
        "valor": D("2600.00"),
        "sequencia": 2,
        "criadoEm": T0,
    }
    detalhe_autor = detalhe_leilao(leilao_com_lance, ofertas, melhor, Ator("u3", COMP_Y, "BUYER"), T0)
    assert detalhe_autor["melhorLance"]["compradorId"] == COMP_Y
    detalhe_forn_com_lance = detalhe_leilao(leilao_com_lance, ofertas, melhor, Ator("u2", FORN_A, "SUPPLIER"), T0)
    assert detalhe_forn_com_lance["melhorLance"]["compradorId"] == COMP_Y

    assert pedido_temporario_leilao(leilao, ofertas[0]) == {
        "negociacaoId": L1,
        "tipo": "LEILAO",
        "fornecimentoId": OF_A,
        "fornecedorId": FORN_A,
        "produtoId": P,
        "quantidade": D("5.00"),
        "precoUnitario": D("120.00"),
    }


def test_validar_evento_leilao_iniciado_aceita_percentual_com_muitas_casas_e_zero():
    ev = validar_evento("leilao_iniciado", _com(evento_l1(), "payload.incrementoMinimoPercentual", D("1.23456789")))
    assert ev.payload["incrementoMinimoPercentual"] == D("1.23456789")
    assert ev.payload["quantidadeTotal"] == D("20.00")
    assert len(ev.payload["itens"]) == 2

    ev_zero = validar_evento("leilao_iniciado", _com(evento_l1(), "payload.incrementoMinimoPercentual", 0))
    assert ev_zero.payload["incrementoMinimoPercentual"] == D("0")


@pytest.mark.parametrize("caminho,valor", [
    ("payload.itens.0.participacao", D("0.23531")),
    ("payload.itens.0.participacao", D("0")),
    ("payload.itens.0.participacao", 0),
    ("payload.itens.0.participacao", D("1.0001")),
    ("payload.itens.0.participacao", "0.2353"),
    ("payload.itens.0.participacao", True),
    ("payload.incrementoMinimoPercentual", D("-0.01")),
    ("payload.incrementoMinimoPercentual", -1),
    ("payload.incrementoMinimoPercentual", "1.00"),
    ("payload.incrementoMinimoPercentual", True),
    ("payload.encerraEm", "2026-11-20T15:00:00"),
    ("payload.iniciaEm", "2026-11-20T12:00:00"),
    ("payload.itens.0.valorItem", REMOVER),
    ("payload.quantidadeTotal", D("20.50")),
    ("payload.itens.0.quantidade", D("5.50")),
    ("payload.itens.0.quantidade", MAX_QUANTIDADE + 1),
    ("payload.produtoId", "milho-1"),
])
def test_validar_evento_leilao_iniciado_recusa_casos_invalidos(caminho, valor):
    with pytest.raises(EventoInvalido):
        validar_evento("leilao_iniciado", _com(evento_l1(), caminho, valor))


# ---------------------------------------------------------------- rateio e negociacao_fechada (RN-10, RN-11)

def _oferta_rateio(fornecimento_id: str, fornecedor_id: str, pedido_id: str, quantidade: str, valor_item: str,
                   ordem: int) -> dict:
    return {
        "negociacaoId": L1,
        "fornecimentoId": fornecimento_id,
        "fornecedorId": fornecedor_id,
        "pedidoId": pedido_id,
        "quantidade": D(quantidade),
        "precoUnitario": D(valor_item) / D(quantidade),
        "valorItem": D(valor_item),
        "participacao": D("0.5000"),
        "ordem": ordem,
        "situacao": "CONFIRMADA",
    }


def test_ratear_tres_exemplos_da_rn11():
    # Exemplo 1 da RN-11 (CA-20): V = 2600.00 com 600.00 (5.00 x 120.00) e 1950.00 (15.00 x 130.00) -> 611.76 e 1988.24.
    lote_l1 = _ofertas_l1()
    aloc_1 = ratear(D("2600.00"), D("2550.00"), lote_l1)
    assert aloc_1 == [
        {
            "fornecimentoId": OF_A,
            "fornecedorId": FORN_A,
            "pedidoId": PT_A,
            "quantidade": D("5.00"),
            "valorUnitario": D("122.35"),
            "valorTotal": D("611.76"),
        },
        {
            "fornecimentoId": OF_B,
            "fornecedorId": FORN_B,
            "pedidoId": PT_B,
            "quantidade": D("15.00"),
            "valorUnitario": D("132.55"),
            "valorTotal": D("1988.24"),
        },
    ]
    assert sum(a["valorTotal"] for a in aloc_1) == D("2600.00")

    # Exemplo 2 da RN-11 (CA-23): V = 1000.01 com 120.00, 130.00 e 110.00 -> 333.33, 361.13 (recebe +0.02) e 305.55.
    lote_l3 = [
        _oferta_rateio(OF_A, FORN_A, PT_A, "1.00", "120.00", 1),
        _oferta_rateio(OF_B, FORN_B, PT_B, "1.00", "130.00", 2),
        _oferta_rateio(OF_D, FORN_C, PT_D, "1.00", "110.00", 3),
    ]
    aloc_2 = ratear(D("1000.01"), D("360.00"), lote_l3)
    assert [a["valorTotal"] for a in aloc_2] == [D("333.33"), D("361.13"), D("305.55")]
    assert [a["valorUnitario"] for a in aloc_2] == [D("333.33"), D("361.13"), D("305.55")]
    assert sum(a["valorTotal"] for a in aloc_2) == D("1000.01")

    # Exemplo 3 da RN-11 (D36): V = 780.00 com 480.00 e 300.00 -> 480.00 e 300.00 (proporção exata evita 299.98).
    lote_780 = [
        _oferta_rateio(OF_A, FORN_A, PT_A, "4.00", "480.00", 1),
        _oferta_rateio(OF_B, FORN_B, PT_B, "3.00", "300.00", 2),
    ]
    aloc_3 = ratear(D("780.00"), D("780.00"), lote_780)
    assert [a["valorTotal"] for a in aloc_3] == [D("480.00"), D("300.00")]
    assert [a["valorUnitario"] for a in aloc_3] == [D("120.00"), D("100.00")]
    assert sum(a["valorTotal"] for a in aloc_3) == D("780.00")


def test_ratear_ca51_ca23_uma_oferta_empate_e_quatro_casas_do_banco():
    # CA-51: lance 0.30 sobre lote 0.10 + 0.20 -> 0.10 e 0.20.
    lote_ca51 = [
        _oferta_rateio(OF_A, FORN_A, PT_A, "1.00", "0.10", 1),
        _oferta_rateio(OF_B, FORN_B, PT_B, "1.00", "0.20", 2),
    ]
    aloc_ca51 = ratear(D("0.30"), D("0.30"), lote_ca51)
    assert [a["valorTotal"] for a in aloc_ca51] == [D("0.10"), D("0.20")]
    assert [a["valorUnitario"] for a in aloc_ca51] == [D("0.10"), D("0.20")]
    assert sum(a["valorTotal"] for a in aloc_ca51) == D("0.30")

    # CA-23 (lote recalculado com uma única oferta): V = 700.00 sobre OF-A (5.00 x 120.00 = 600.00) -> 700.00 e 140.00.
    aloc_unica = ratear(D("700.00"), D("600.00"), [_ofertas_l1()[0]])
    assert aloc_unica == [
        {
            "fornecimentoId": OF_A,
            "fornecedorId": FORN_A,
            "pedidoId": PT_A,
            "quantidade": D("5.00"),
            "valorUnitario": D("140.00"),
            "valorTotal": D("700.00"),
        }
    ]

    # Empate de maior valorItem: a sobra vai para a oferta de menor posição (ordem).
    lote_empate = [
        _oferta_rateio(OF_A, FORN_A, PT_A, "1.00", "100.00", 1),
        _oferta_rateio(OF_B, FORN_B, PT_B, "1.00", "100.00", 2),
        _oferta_rateio(OF_D, FORN_C, PT_D, "1.00", "100.00", 3),
    ]
    aloc_empate = ratear(D("300.01"), D("300.00"), lote_empate)
    assert [a["valorTotal"] for a in aloc_empate] == [D("100.01"), D("100.00"), D("100.00")]
    assert sum(a["valorTotal"] for a in aloc_empate) == D("300.01")

    # Lance e valores com 4 casas vindos do banco (NUMERIC(18,4)) saem com exatamente 2 casas.
    lote_4_casas = [
        {**_ofertas_l1()[0], "valorItem": D("600.0000")},
        {**_ofertas_l1()[1], "valorItem": D("1950.0000")},
    ]
    aloc_4_casas = ratear(D("2600.0000"), D("2550.0000"), lote_4_casas)
    assert [a["valorTotal"] for a in aloc_4_casas] == [D("611.76"), D("1988.24")]
    for item in aloc_4_casas:
        assert type(item["quantidade"]) is int
        for campo in ("valorUnitario", "valorTotal"):
            assert item[campo].as_tuple().exponent == -2


@pytest.mark.parametrize("lote,lances", [
    (
        [("1.00", "0.10"), ("1.00", "0.20")],
        [D("0.30"), D("0.31"), D("0.35"), D("1.00")],
    ),
    (
        [("5.00", "600.00"), ("15.00", "1950.00")],
        [D("2550.00"), D("2550.01"), D("2600.00"), D("2777.77")],
    ),
    (
        [("1.00", "120.00"), ("1.00", "130.00"), ("1.00", "110.00")],
        [D("360.00"), D("360.01"), D("360.02"), D("1000.01")],
    ),
    (
        [("4.00", "480.00"), ("3.00", "300.00")],
        [D("780.00"), D("780.01"), D("999.99")],
    ),
    (
        [("1.00", "0.01"), ("1.00", "1000.00")],
        [D("1000.01"), D("1000.02"), D("1500.00")],
    ),
])
def test_ratear_soma_igual_ao_lance_e_nenhuma_oferta_abaixo_do_valor_item(lote, lances):
    ofertas = [
        _oferta_rateio(f"of-{i}", f"forn-{i}", f"pt-{i}", qtd, valor_item, i)
        for i, (qtd, valor_item) in enumerate(lote, start=1)
    ]
    preco_inicial = sum((o["valorItem"] for o in ofertas), D("0.00"))
    for valor_lance in lances:
        assert valor_lance >= preco_inicial
        alocacoes = ratear(valor_lance, preco_inicial, ofertas)
        assert sum(a["valorTotal"] for a in alocacoes) == valor_lance
        for oferta, aloc in zip(ofertas, alocacoes):
            assert aloc["valorTotal"] >= oferta["valorItem"]


def test_negociacao_fechada_com_e_sem_demanda_id():
    alocacoes = ratear(D("2600.00"), D("2550.00"), _ofertas_l1())
    leilao_encerrado = _negociacao_leilao(status="ENCERRADO", compradorId=COMP_Y)

    # Leilão ENCERRADO com demanda_id do lance vencedor.
    com_demanda = negociacao_fechada(leilao_encerrado, alocacoes, DEM_Y)
    assert com_demanda == {
        "negociacaoId": L1,
        "tipo": "LEILAO",
        "status": "ENCERRADO",
        "compradorId": COMP_Y,
        "demandaId": DEM_Y,
        "produtoId": P,
        "alocacoes": alocacoes,
    }

    # Leilão ENCERRADO sem demanda_id (None).
    sem_demanda = negociacao_fechada(leilao_encerrado, alocacoes)
    assert sem_demanda["compradorId"] == COMP_Y
    assert sem_demanda["demandaId"] is None
    assert sem_demanda["alocacoes"] == alocacoes

    # Leilão DESERTO: compradorId e demandaId saem sempre None.
    leilao_deserto = _negociacao_leilao(status="DESERTO", compradorId=COMP_Y)
    assert negociacao_fechada(leilao_deserto, [], DEM_Y) == {
        "negociacaoId": L1,
        "tipo": "LEILAO",
        "status": "DESERTO",
        "compradorId": None,
        "demandaId": None,
        "produtoId": P,
        "alocacoes": [],
    }

    # Direta ENCERRADO (sem demanda_id) e RECUSADO.
    direta_encerrada = _negociacao_direta(status="ENCERRADO", compradorId=COMP_X)
    aloc_direta = [alocacao(direta_encerrada, D("125.00"))]
    assert negociacao_fechada(direta_encerrada, aloc_direta) == {
        "negociacaoId": D1,
        "tipo": "VENDA_DIRETA",
        "status": "ENCERRADO",
        "compradorId": COMP_X,
        "demandaId": None,
        "produtoId": P,
        "alocacoes": aloc_direta,
    }
    direta_recusada = _negociacao_direta(status="RECUSADO", compradorId=COMP_X)
    assert negociacao_fechada(direta_recusada, [], DEM_Y)["compradorId"] is None
    assert negociacao_fechada(direta_recusada, [], DEM_Y)["demandaId"] is None


