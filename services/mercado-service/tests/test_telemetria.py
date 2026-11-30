"""RNF-32 do kit: o `traceparent` recebido no cabeçalho Kafka segue para o que o Mercado publica, sem tocar no envelope."""
from opentelemetry import trace

from app.adaptadores.telemetria import CABECALHO, cabecalhos_kafka, span_consumo, traceparent_atual

PAI = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"


def _trace_id(traceparent: str) -> str:
    return traceparent.split("-")[1]


def test_sem_contexto_nao_ha_traceparent():
    assert traceparent_atual() is None
    assert cabecalhos_kafka(None) is None


def test_consumo_repassa_o_traceparent_do_cabecalho_kafka():
    with span_consumo("demanda_criada", [("outro", b"x"), (CABECALHO, PAI.encode())]):
        repassado = traceparent_atual()
    assert repassado is not None and _trace_id(repassado) == _trace_id(PAI)
    assert cabecalhos_kafka(repassado) == [(CABECALHO, repassado.encode("ascii"))]
    assert traceparent_atual() is None


def test_consumo_sem_cabecalho_nao_falha():
    with span_consumo("demanda_criada", None):
        assert trace.get_current_span() is not None


def test_publicacao_inclui_o_traceparent_so_no_cabecalho(monkeypatch):
    """O publicador da outbox manda o `traceparent` gravado como cabeçalho; o envelope sai igual."""
    import asyncio

    from app.adaptadores import kafka

    enviados = []

    class Produtor:
        async def send_and_wait(self, topico, valor, key, headers):
            enviados.append((topico, valor, key, headers))

    bus = kafka.EventBusKafka.__new__(kafka.EventBusKafka)
    bus.produtor = Produtor()
    envelope = {"eventId": "e1", "eventType": "leilao_iniciado"}
    asyncio.run(bus._enviar("leilao_iniciado", "n1", envelope, PAI))
    topico, valor, chave, headers = enviados[0]
    assert headers == [(CABECALHO, PAI.encode("ascii"))]
    assert b"traceparent" not in valor and chave == b"n1"


def test_log_sem_extra_usa_o_correlation_id_da_requisicao():
    """Guia de observabilidade do kit: toda linha de log da requisição sai com o `correlationId` dela."""
    import json
    import logging

    from app.http import CORRELACAO_HTTP
    from app.main import FormatoJson

    registro = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, "GET /health 200", None, None)
    assert json.loads(FormatoJson().format(registro))["correlationId"] is None
    marca = CORRELACAO_HTTP.set("teste-obs-123")
    try:
        linha = json.loads(FormatoJson().format(registro))
    finally:
        CORRELACAO_HTTP.reset(marca)
    assert (linha["service"], linha["correlationId"], linha["level"]) == ("mercado-service", "teste-obs-123", "INFO")
