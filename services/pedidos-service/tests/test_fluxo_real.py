"""Fluxo completo na stack de demonstração (Postgres, Redpanda, duas réplicas e Nginx)."""
import asyncio
import os

import httpx
import psycopg
import pytest

from tests.demo_eventos import COMP, abrir_kafka, esperar, esperar_com_headers, publicar, semear, token

pytestmark = pytest.mark.skipif(os.getenv("PEDIDOS_DEMO") != "1", reason="Requer compose.demo.yml")
TRACE_HTTP = "00-11111111111111111111111111111111-2222222222222222-01"
TRACE_KAFKA = b"00-33333333333333333333333333333333-4444444444444444-01"


def test_fluxo_do_pedido_temporario_ate_a_entrega_com_nova_rodada_e_tracing():
    asyncio.run(_fluxo())


async def esperar_processamento(*eventos):
    ids = [e["eventId"] for e in eventos]
    async with await psycopg.AsyncConnection.connect(os.environ["DATABASE_URL"], autocommit=True) as banco:
        async with asyncio.timeout(15):
            while True:
                cursor = await banco.execute(
                    "SELECT count(*) FROM pedidos.processed_events WHERE source='logistica-service' "
                    "AND event_id=ANY(%s::uuid[])", (ids,))
                if await cursor.fetchone() == (len(ids),):
                    return
                await asyncio.sleep(0.1)


async def _fluxo():
    api = os.environ["PEDIDOS_API_URL"] + "/api/v1/pedidos"
    produtor, observador = await abrir_kafka()
    try:
        negociacao, p = await semear(produtor, observador)
        async with httpx.AsyncClient(timeout=10) as cliente:
            comprador = {"Authorization": "Bearer " + await token(cliente, "usr-comp", COMP, "BUYER")}
            fornecedor = {"Authorization": "Bearer " + await token(
                cliente, "usr-f1", "a1000000-0000-4000-8000-000000000001", "SUPPLIER")}
            suporte = {"Authorization": "Bearer " + await token(cliente, "usr-admin", admin=True)}

            assert (await cliente.get(api)).status_code == 401
            lista = (await cliente.get(api, params={"negociacaoId": negociacao}, headers=comprador)).json()
            assert lista["total"] == 2
            assert all(item["produtoNome"] == "Milho em grão" for item in lista["items"])
            assert (await cliente.get(api, params={"negociacaoId": negociacao}, headers=suporte)).json()["total"] == 3
            assert (await cliente.get(f"{api}/{p[3]}", headers=comprador)).status_code == 404
            assert (await cliente.get(f"{api}/{p[1]}", headers=fornecedor)).json()["status"] == "VENDA_CONCLUIDA"

            r = await cliente.put(f"{api}/{p[1]}/destino", headers={**comprador, "Idempotency-Key": "e2e-1",
                                                                     "X-Correlation-Id": "e2e-destino",
                                                                     "traceparent": TRACE_HTTP},
                                  json={"cidade": "Anápolis", "uf": "GO"})
            assert r.status_code == 200 and r.json()["status"] == "AGUARDANDO_FRETE"
            assert r.headers["x-correlation-id"] == "e2e-destino"
            atualizado, headers = await esperar_com_headers(observador, "pedido_atualizado",
                lambda c: c["pedidoId"] == p[1] and c["status"] == "AGUARDANDO_FRETE")
            assert atualizado["correlationId"] == "e2e-destino" and atualizado["payload"]["destino"]["uf"] == "GO"
            assert headers["traceparent"].split(b"-")[1] == TRACE_HTTP.encode().split(b"-")[1]
            assert "traceparent" not in atualizado

            rodada1, rodada2 = "sol-e2e-1-" + p[1][:8], "sol-e2e-2-" + p[1][:8]
            primeira = await publicar(produtor, "solicitacao_frete_criada", rodada1, {
                "solicitacaoFreteId": rodada1, "pedidoId": p[1], "status": "ABERTA"})
            await esperar_processamento(primeira)
            segunda = await publicar(produtor, "solicitacao_frete_criada", rodada2, {
                "solicitacaoFreteId": rodada2, "pedidoId": p[1], "status": "ABERTA"})
            selecao = await publicar(produtor, "frete_selecionado", p[1], {
                "pedidoId": p[1], "solicitacaoFreteId": rodada2, "entregaId": "ent-e2e",
                "cotacaoId": "cot-e2e", "transportadoraId": "tra-e2e", "tentativa": 1, "preco": 150.00,
                "prazoDias": 2, "status": "FRETE_SELECIONADO"}, correlacao="selecao-antes-da-indisponibilidade")
            await esperar_processamento(segunda, selecao)
            assert (await cliente.get(f"{api}/{p[1]}", headers=comprador)).json()["status"] == "AGUARDANDO_FRETE"
            await publicar(produtor, "frete_indisponivel", p[1], {
                "pedidoId": p[1], "solicitacaoFreteId": rodada1, "motivo": "SEM_COTACAO",
                "ocorridoEm": "2026-11-21T02:00:00Z"}, headers=[("traceparent", TRACE_KAFKA)])
            atualizado, headers = await esperar_com_headers(observador, "pedido_atualizado",
                lambda c: c["pedidoId"] == p[1] and c["status"] == "FRETE_SELECIONADO")
            assert atualizado["payload"]["frete"]["solicitacaoFreteId"] == rodada2
            assert atualizado["correlationId"] == "selecao-antes-da-indisponibilidade"
            assert headers["traceparent"].split(b"-")[1] == TRACE_KAFKA.split(b"-")[1]
            await publicar(produtor, "entrega_concluida", p[1], {
                "pedidoId": p[1], "entregaId": "ent-e2e", "transportadoraId": "tra-e2e",
                "entregueEm": "2026-11-23T16:00:00.000Z"})
            await esperar(observador, "pedido_atualizado",
                          lambda c: c["pedidoId"] == p[1] and c["status"] == "ENTREGUE")

            historico = (await cliente.get(f"{api}/{p[1]}/historico", headers=comprador)).json()
            assert [h["status"] for h in historico["items"]] == [
                "CRIADO", "CRIADO", "VENDA_CONCLUIDA", "AGUARDANDO_FRETE", "FRETE_SELECIONADO", "ENTREGUE"]

            await produtor.send_and_wait("frete_selecionado", b"{nao e json", key=p[1].encode())
            dlt = await esperar(observador, "pedidos.dlt", lambda c: c["error"] == "EVENTO_INVALIDO")
            assert dlt["aggregateId"] == p[1] and dlt["payload"]["failedAtAttempt"] == 1

            metricas = (await cliente.get(os.environ["PEDIDOS_API_URL"] + "/metrics")).text
            assert "pedidos_eventos_consumidos_total" in metricas
            assert (await cliente.get(os.environ["PEDIDOS_API_URL"] + "/health/ready")).json() == {"status": "ready"}
    finally:
        await observador.stop()
        await produtor.stop()
