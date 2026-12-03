"""O `traceparent` segue do que a Negociação recebe para o que ela publica, só no cabeçalho Kafka."""
import asyncio
import re
from types import SimpleNamespace

from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider

from app.adaptadores.kafka import Kafka
from app.adaptadores.telemetria import CABECALHO, cabecalhos_kafka, span_consumo, traceparent_atual

PAI = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"
ENVELOPE = {"eventId": "e1", "eventType": "negociacao_fechada"}


def _trace_id(traceparent: str) -> str:
    return traceparent.split("-")[1]


class Conexao:
    def __init__(self):
        self.parametros = []

    def execute(self, sql, parametros):
        self.parametros.append(parametros)


class Repositorio:
    def __init__(self):
        self.conn = Conexao()

    def conexao(self):
        return self.conn


def test_sem_contexto_nao_ha_traceparent():
    assert traceparent_atual() is None
    assert cabecalhos_kafka(None) is None


def test_consumo_repassa_o_traceparent_do_cabecalho_kafka():
    with span_consumo("modo_negociacao_definido", [("outro", b"x"), (CABECALHO, PAI.encode())]):
        repassado = traceparent_atual()
    assert repassado is not None and _trace_id(repassado) == _trace_id(PAI)
    assert cabecalhos_kafka(repassado) == [(CABECALHO, repassado.encode("ascii"))]
    assert traceparent_atual() is None


def test_consumo_sem_cabecalho_nao_falha():
    with span_consumo("modo_negociacao_definido", None):
        assert trace.get_current_span() is not None


def test_evento_publicado_dentro_do_consumo_grava_o_traceparent_recebido():
    repositorio = Repositorio()
    with span_consumo("modo_negociacao_definido", [(CABECALHO, PAI.encode())]):
        Kafka(repositorio, "", "").publish("pedido_temporario_solicitado", "n1", ENVELOPE)
    assert _trace_id(repositorio.conn.parametros[0][-1]) == _trace_id(PAI)


def test_evento_sem_origem_ganha_rastreamento_proprio(monkeypatch):
    """Encerramento pelo prazo: nada de fora disparou o evento, e mesmo assim ele sai com `traceparent`."""
    monkeypatch.setattr(trace, "get_tracer", TracerProvider().get_tracer)
    repositorio = Repositorio()
    Kafka(repositorio, "", "").publish("negociacao_fechada", "n1", ENVELOPE)
    gravado = repositorio.conn.parametros[0][-1]
    assert re.fullmatch(r"00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}", gravado)
    assert traceparent_atual() is None


def test_handler_roda_no_rastreamento_da_mensagem_recebida():
    """O handler roda em outra thread e ainda enxerga o `traceparent` do cabeçalho Kafka."""
    vistos, confirmados = [], []

    class Consumidor:
        async def commit(self, offsets):
            confirmados.extend(offsets.values())

    bus = Kafka(Repositorio(), "", "")
    bus.subscribe("modo_negociacao_definido", lambda dados: vistos.append(traceparent_atual()))
    mensagem = SimpleNamespace(topic="modo_negociacao_definido", partition=0, offset=7, value=b'{"a": 1}',
                               headers=[(CABECALHO, PAI.encode())])
    asyncio.run(bus._entregar(Consumidor(), None, mensagem))
    assert _trace_id(vistos[0]) == _trace_id(PAI)
    assert confirmados == [8]
