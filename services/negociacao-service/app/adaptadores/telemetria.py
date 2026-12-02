"""Rastreamento OpenTelemetry pedido pelo guia de observabilidade do kit.

Spans HTTP e Kafka exportados por OTLP ao ADOT Collector.

O `traceparent` (W3C) viaja só no cabeçalho da mensagem Kafka, nunca no envelope: o envelope do kit tem exatamente
os oito campos. Sem `OTEL_EXPORTER_OTLP_ENDPOINT`, nada é exportado, mas o contexto recebido continua
sendo repassado.
"""
import os
from contextlib import contextmanager

from opentelemetry import trace
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from app.http import SERVICO

CABECALHO = "traceparent"
ROTAS_SEM_SPAN = "/health,/health/ready,/metrics"

_propagador = TraceContextTextMapPropagator()


def configurar_rastreamento(app) -> None:
    """Liga o SDK no ponto de entrada real; os testes usam o provedor padrão (sem exportação)."""
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    from opentelemetry.sdk.extension.aws.trace import AwsXRayIdGenerator
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    recurso = Resource.create({"service.name": os.getenv("OTEL_SERVICE_NAME") or SERVICO,
                               "deployment.environment": os.getenv("ENVIRONMENT", "local")})
    provedor = TracerProvider(resource=recurso, id_generator=AwsXRayIdGenerator())
    destino = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
    if destino:
        url = destino if destino.endswith("/v1/traces") else f"{destino.rstrip('/')}/v1/traces"
        provedor.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=url)))
    trace.set_tracer_provider(provedor)
    FastAPIInstrumentor.instrument_app(app, excluded_urls=ROTAS_SEM_SPAN)


def traceparent_atual() -> str | None:
    """`traceparent` do span corrente, para gravar com o registro da outbox ou enviar à DLT."""
    portador: dict[str, str] = {}
    _propagador.inject(portador)
    return portador.get(CABECALHO)


def cabecalhos_kafka(traceparent: str | None) -> list[tuple[str, bytes]] | None:
    return [(CABECALHO, traceparent.encode("ascii"))] if traceparent else None


@contextmanager
def span_consumo(topico: str, cabecalhos):
    """Span de consumo filho do `traceparent` recebido no cabeçalho Kafka (se houver)."""
    portador = {}
    for nome, valor in cabecalhos or ():
        if nome.lower() == CABECALHO and valor:
            portador[CABECALHO] = bytes(valor).decode("ascii", errors="replace")
    pai = _propagador.extract(portador)
    with trace.get_tracer(SERVICO).start_as_current_span(f"kafka.consume {topico}", context=pai,
                                                         kind=trace.SpanKind.CONSUMER) as span:
        span.set_attribute("messaging.system", "kafka")
        span.set_attribute("messaging.destination.name", topico)
        yield span
