"""Conversões do adaptador Postgres que a suíte em memória não exercita."""
from decimal import Decimal

from app.adaptadores.postgres import PostgresRepositorio
from app.dominio import valor_total
from app.jsonio import dumps, loads


def test_pendente_volta_do_jsonb_com_decimal():
    # Quantidade inteira (5) volta do JSON como int; sem a conversão, valor_total quebrava na reavaliação.
    detalhe = loads(dumps({"negociacaoId": "n", "fornecimentoId": "f", "eventId": "e", "correlationId": "c",
                           "causa": "PRODUTO_AUSENTE", "recebidoEm": "2026-11-28T00:00:00.000Z",
                           "payload": {"quantidade": Decimal(5), "precoUnitario": Decimal("120"), "produtoId": "p"}}))
    lido = PostgresRepositorio._pendente(detalhe)
    assert isinstance(lido["payload"]["quantidade"], Decimal) and isinstance(lido["payload"]["precoUnitario"], Decimal)
    assert valor_total(lido["payload"]["quantidade"], lido["payload"]["precoUnitario"]) == Decimal("600.00")
    assert lido["recebidoEm"].year == 2026
