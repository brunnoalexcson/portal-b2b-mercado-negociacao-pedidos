"""Tracing OpenTelemetry e propagação de correlação em HTTP e Kafka."""
import os
from contextlib import contextmanager
from contextvars import ContextVar

from opentelemetry import trace
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

SERVICO = "pedidos-service"
CABECALHO = "traceparent"
ROTAS_SEM_SPAN = "/health,/health/live,/health/ready,/metrics"

_propagador = TraceContextTextMapPropagator()
_correlation_id = ContextVar("pedidos_correlation_id", default=None)


def configurar_rastreamento(app) -> None:
    """Inicializa spans HTTP/Kafka e exporta por OTLP quando a Infra fornece o endpoint."""
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    from opentelemetry.instrumentation.urllib import URLLibInstrumentor
    from opentelemetry.sdk.extension.aws.trace import AwsXRayIdGenerator
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    recurso = Resource.create({
        "service.name": os.getenv("OTEL_SERVICE_NAME") or SERVICO,
        "deployment.environment": os.getenv("ENVIRONMENT", "local"),
    })
    provedor = TracerProvider(resource=recurso, id_generator=AwsXRayIdGenerator())
    destino = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
    if destino:
        url = destino if destino.endswith("/v1/traces") else f"{destino.rstrip('/')}/v1/traces"
        provedor.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=url)))

    trace.set_tracer_provider(provedor)
    FastAPIInstrumentor.instrument_app(app, excluded_urls=ROTAS_SEM_SPAN)
    # PyJWT busca as chaves JWKS com urllib.request; instrumentamos o cliente realmente usado pelo serviço.
    URLLibInstrumentor().instrument()


def traceparent_atual() -> str | None:
    portador: dict[str, str] = {}
    _propagador.inject(portador)
    return portador.get(CABECALHO)


def traceparent_para_publicacao(topico: str) -> str | None:
    """Abre um trace próprio para publicações sem requisição ou evento de origem."""
    atual = traceparent_atual()
    if atual:
        return atual
    with trace.get_tracer(SERVICO).start_as_current_span(
        f"kafka.publish {topico}", kind=trace.SpanKind.PRODUCER
    ):
        return traceparent_atual()


def cabecalhos_kafka(traceparent: str | None) -> list[tuple[str, bytes]] | None:
    return [(CABECALHO, traceparent.encode("ascii"))] if traceparent else None


@contextmanager
def span_consumo(topico: str, cabecalhos):
    """Cria um span filho do `traceparent` recebido no header da mensagem Kafka."""
    portador = {}
    for nome, valor in cabecalhos or ():
        if nome.lower() == CABECALHO and valor:
            portador[CABECALHO] = bytes(valor).decode("ascii", errors="replace")
    pai = _propagador.extract(portador)
    with trace.get_tracer(SERVICO).start_as_current_span(
        f"kafka.consume {topico}", context=pai, kind=trace.SpanKind.CONSUMER
    ) as span:
        span.set_attribute("messaging.system", "kafka")
        span.set_attribute("messaging.destination.name", topico)
        yield span


@contextmanager
def contexto_correlacao(valor):
    """Disponibiliza o correlationId do request/evento para os logs da mesma execução."""
    if not isinstance(valor, str) or not valor:
        yield
        return
    token = _correlation_id.set(valor)
    try:
        yield
    finally:
        _correlation_id.reset(token)


def correlacao_atual() -> str | None:
    return _correlation_id.get()
