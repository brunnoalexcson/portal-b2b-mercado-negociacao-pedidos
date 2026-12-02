"""Spans HTTP e Kafka enviados ao coletor de Infra via OTLP/HTTP."""
import os
from contextlib import contextmanager

from opentelemetry import trace
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from app.servico import NOME_SERVICO

CABECALHO = "traceparent"
_propagador = TraceContextTextMapPropagator()


def configurar(app):
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    from opentelemetry.instrumentation.urllib import URLLibInstrumentor
    from opentelemetry.sdk.extension.aws.trace import AwsXRayIdGenerator
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    recurso = Resource.create({
        "service.name": os.getenv("OTEL_SERVICE_NAME") or NOME_SERVICO,
        "deployment.environment": os.getenv("ENVIRONMENT", "local"),
    })
    provedor = TracerProvider(resource=recurso, id_generator=AwsXRayIdGenerator())
    destino = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip().rstrip("/")
    if destino:
        url = destino if destino.endswith("/v1/traces") else f"{destino}/v1/traces"
        provedor.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=url)))
    FastAPIInstrumentor.instrument_app(app, tracer_provider=provedor, excluded_urls="/health(?:/ready)?$,/metrics$")
    # PyJWKClient busca as chaves com urllib.request.
    URLLibInstrumentor().instrument(tracer_provider=provedor)
    return provedor


def traceparent_atual():
    portador = {}
    _propagador.inject(portador)
    return portador.get(CABECALHO)


def cabecalhos_kafka(traceparent):
    return [(CABECALHO, traceparent.encode("ascii"))] if traceparent else []


@contextmanager
def span_consumo(tracer, topico, cabecalhos):
    portador = {nome.lower(): valor.decode("ascii", errors="replace")
                for nome, valor in cabecalhos or () if nome.lower() == CABECALHO and valor}
    pai = _propagador.extract(portador)
    with tracer.start_as_current_span(f"kafka.consume {topico}", context=pai, kind=trace.SpanKind.CONSUMER,
                                      attributes={"messaging.system": "kafka",
                                                  "messaging.destination.name": topico}):
        yield
