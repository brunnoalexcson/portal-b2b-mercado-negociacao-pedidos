"""Contrato de listagem para as telas de UX, incluindo o snapshot do produto."""
import pytest

from tests.test_aceitacao import Ambiente, N, PROD


@pytest.mark.parametrize("perfil,total", [("COMP", 2), ("F1", 1), ("ADMIN", 3)])
def test_lista_inclui_nome_do_produto_preservando_visibilidade(perfil, total):
    amb = Ambiente().V()
    resposta = amb.get(f"/api/v1/pedidos?negociacaoId={N}", perfil)
    assert resposta.status_code == 200
    pagina = resposta.json()
    assert pagina["total"] == total
    for item in pagina["items"]:
        detalhe = amb.get(f"/api/v1/pedidos/{item['pedidoId']}", perfil).json()
        assert item["produtoNome"] == detalhe["produtoNome"] == "Milho em grão"
        assert {"pedidoId", "negociacaoId", "fornecimentoId", "compradorId", "fornecedorId",
                "status", "valorTotal", "criadoEm"} <= item.keys()


def test_lista_usa_nome_do_pedido_mesmo_apos_mudanca_do_catalogo():
    amb = Ambiente().T()
    amb.produto("produto_atualizado", nome="Milho com novo nome", timestamp="2026-11-20T12:00:01.000Z")
    assert amb.repo.produtos[PROD]["nome"] == "Milho com novo nome"
    resposta = amb.get("/api/v1/pedidos", "F1")
    assert resposta.status_code == 200
    assert resposta.json()["items"][0]["produtoNome"] == "Milho em grão"


def test_nome_do_produto_preserva_paginacao_e_pagina_vazia():
    amb = Ambiente().V()
    primeira = amb.get("/api/v1/pedidos?page=1&size=1", "COMP").json()
    segunda = amb.get("/api/v1/pedidos?page=2&size=1", "COMP").json()
    assert primeira["total"] == segunda["total"] == 2
    assert primeira["items"][0]["produtoNome"] == segunda["items"][0]["produtoNome"] == "Milho em grão"
    assert primeira["items"][0]["pedidoId"] != segunda["items"][0]["pedidoId"]
    assert amb.get("/api/v1/pedidos?page=3&size=1", "COMP").json() == {
        "items": [], "page": 3, "size": 1, "total": 2}
