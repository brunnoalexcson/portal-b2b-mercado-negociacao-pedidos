import asyncio
import logging
import ssl
import time
from collections.abc import Mapping
from datetime import datetime, timezone
from uuid import NAMESPACE_URL, uuid5

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer, TopicPartition
from opentelemetry import trace
from psycopg.types.json import Jsonb

from app.adaptadores.telemetria import cabecalhos_kafka, span_consumo, traceparent_atual
from app.http import SERVICO
from app.jsonio import dumps, loads
from app.portas import RepositorioIndisponivel

log = logging.getLogger(__name__)
TOPICOS = {"leilao_iniciado", "modo_negociacao_definido", "pedido_atualizado", "pedido_temporario_solicitado",
           "lance_realizado", "negociacao_fechada", "negociacao.dlt"}
PROTOCOLOS = ("PLAINTEXT", "SSL", "SASL_PLAINTEXT", "SASL_SSL")
MECANISMOS_SASL = ("PLAIN", "SCRAM-SHA-256", "SCRAM-SHA-512")


def opcoes_seguranca(ambiente: Mapping[str, str]) -> dict:
    """Lê a configuração Kafka do kit de Infra antes de iniciar os clientes."""
    protocolo = (ambiente.get("KAFKA_SECURITY_PROTOCOL") or "PLAINTEXT").strip().upper()
    if protocolo not in PROTOCOLOS:
        raise ValueError(f"KAFKA_SECURITY_PROTOCOL deve ser um de: {', '.join(PROTOCOLOS)}")
    opcoes = {"security_protocol": protocolo}
    if protocolo.startswith("SASL_"):
        mecanismo = (ambiente.get("KAFKA_SASL_MECHANISM") or "SCRAM-SHA-256").strip().upper()
        if mecanismo not in MECANISMOS_SASL:
            raise ValueError(f"KAFKA_SASL_MECHANISM deve ser um de: {', '.join(MECANISMOS_SASL)}")
        usuario = ambiente.get("KAFKA_SASL_USERNAME", "").strip()
        senha = ambiente.get("KAFKA_SASL_PASSWORD", "")
        if not usuario or not senha:
            raise ValueError(f"KAFKA_SASL_USERNAME e KAFKA_SASL_PASSWORD são obrigatórias com {protocolo}")
        opcoes.update(sasl_mechanism=mecanismo, sasl_plain_username=usuario, sasl_plain_password=senha)
    if protocolo in ("SSL", "SASL_SSL"):
        cafile = ambiente.get("KAFKA_SSL_CAFILE", "").strip() or None
        try:
            opcoes["ssl_context"] = ssl.create_default_context(cafile=cafile)
        except OSError as exc:
            raise ValueError("KAFKA_SSL_CAFILE ilegível ou inválido") from exc
    return opcoes


class Kafka:
    def __init__(self, repositorio, servidores, grupo, seguranca=None):
        self.repositorio = repositorio
        self.servidores = servidores
        self.grupo = grupo
        self.seguranca = dict(seguranca or {})
        self.handlers = {}
        self.ultima_verificacao = float("-inf")
        self.faltando = set()

    def publish(self, topic, key, message):
        traceparent = traceparent_atual()
        if traceparent is None:
            # evento sem origem, como o encerramento pelo prazo: abre um rastreamento só para ele
            with trace.get_tracer(SERVICO).start_as_current_span(f"kafka.publish {topic}",
                                                                 kind=trace.SpanKind.PRODUCER):
                traceparent = traceparent_atual()
        # grava na outbox pela conexão da transação; o publicador envia depois do commit
        self.repositorio.conexao().execute(
            "INSERT INTO public.negociacao_outbox (event_id, topico, chave, envelope, traceparent)"
            " VALUES (%s, %s, %s, %s, %s)",
            (message["eventId"], topic, key, Jsonb(message, dumps=dumps), traceparent),
        )

    def subscribe(self, topic, handler):
        self.handlers[topic] = handler

    def disponivel(self):
        # chamado de thread do FastAPI: relógio monotônico, não o do laço de eventos
        # 8 s sem resposta do broker = barramento fora; a prontidão precisa cair em até 10 s
        return time.monotonic() - self.ultima_verificacao < 8

    async def run(self):
        while True:
            try:
                produtor = AIOKafkaProducer(bootstrap_servers=self.servidores, acks="all", enable_idempotence=True,
                                            **self.seguranca)
                try:
                    await produtor.start()
                    async with asyncio.TaskGroup() as grupo:
                        grupo.create_task(self._consumir(produtor))
                        # no corpo do grupo, não em create_task: assim o 3.12 desfaz o próprio cancel() quando o
                        # consumidor falha, e cancelling() no except abaixo só conta cancelamento externo
                        await self._publicar_outbox(produtor)
                finally:
                    self.ultima_verificacao = float("-inf")
                    await produtor.stop()
            except Exception as exc:
                # um cancelamento externo absorvido no finally do consumidor sairia como ExceptionGroup e o laço seguiria
                if asyncio.current_task().cancelling():
                    raise asyncio.CancelledError from exc
                log.warning("Reiniciando consumidor e publicador Kafka: %s", type(exc).__name__)
                # broker com falha: a mensagem sem commit volta a ser entregue a cada 5 s
                await asyncio.sleep(5)

    async def _consumir(self, produtor):
        consumidor = AIOKafkaConsumer(
            *self.handlers, bootstrap_servers=self.servidores, group_id=self.grupo,
            enable_auto_commit=False, auto_offset_reset="earliest", request_timeout_ms=5000,
            # depois que o broker volta, o grupo só aceita o consumidor novo quando o antigo expira; com os 10 s
            # padrão a prontidão passa dos 10 s do RNF-12 (6 s é o mínimo que o Redpanda aceita por padrão)
            session_timeout_ms=6000, heartbeat_interval_ms=2000, **self.seguranca,
        )
        try:
            await consumidor.start()
            while True:
                # confere o broker a cada 3 s, dentro da janela de 8 s da prontidão
                if time.monotonic() - self.ultima_verificacao >= 3:
                    # metadados sem resposta em 4 s contam como broker fora
                    topicos = await asyncio.wait_for(consumidor.topics(), timeout=4)
                    # tópico faltando não derruba a prontidão: a outbox reenvia até ele existir
                    if (faltando := TOPICOS - topicos) != self.faltando:
                        if faltando:
                            log.warning("Tópicos não provisionados: %s", ", ".join(sorted(faltando)))
                        self.faltando = faltando
                    self.ultima_verificacao = time.monotonic()
                if not self.handlers:
                    # sem tópico assinado o consumidor só confere o broker para a prontidão
                    await asyncio.sleep(1)
                    continue
                try:
                    mensagem = await asyncio.wait_for(consumidor.getone(), timeout=1)
                except TimeoutError:
                    continue
                await self._entregar(consumidor, produtor, mensagem)
        finally:
            # stop() pode levantar CancelledError e substituir a falha que abortaria o TaskGroup
            try:
                await consumidor.stop()
            except asyncio.CancelledError:
                # stop() foi interrompido antes de fechar o cliente
                await consumidor._client.close()

    async def _entregar(self, consumidor, produtor, mensagem):
        # o evento publicado pelo handler herda o traceparent recebido
        with span_consumo(mensagem.topic, mensagem.headers):
            particao = TopicPartition(mensagem.topic, mensagem.partition)
            try:
                dados = loads(mensagem.value.decode("utf-8"))
            except (ValueError, RecursionError, AttributeError):
                await self._dlt(produtor, mensagem)
            else:
                try:
                    await asyncio.to_thread(self.handlers[mensagem.topic], dados)
                except RepositorioIndisponivel:
                    log.warning("Banco indisponível; mensagem reentregue em 5 s: %s:%s:%s",
                                mensagem.topic, mensagem.partition, mensagem.offset)
                    consumidor.seek(particao, mensagem.offset)
                    await asyncio.sleep(5)
                    return
            await consumidor.commit({particao: mensagem.offset + 1})

    async def _dlt(self, produtor, mensagem):
        # bytes que não são JSON: sem aggregateId nem eventId de origem, a chave é "desconhecido"
        origem = f"{mensagem.topic}:{mensagem.partition}:{mensagem.offset}"
        event_id = str(uuid5(NAMESPACE_URL, f"negociacao.dlt:{origem}"))
        falha = {
            "eventId": event_id, "eventType": "negociacao.dlt", "eventVersion": "1.0",
            "timestamp": datetime.now(timezone.utc), "source": "negociacao-service",
            "correlationId": event_id, "aggregateId": "desconhecido",
            "payload": {
                "topicoOrigem": mensagem.topic,
                # JSON só carrega Unicode: byte inválido vira \xNN, que ainda dá para recuperar
                "originalEvent": (mensagem.value or b"").decode("utf-8", errors="backslashreplace"),
                "error": "EVENTO_INVALIDO", "detalhe": "Mensagem não é JSON válido.",
                "stackTrace": "", "failedAtAttempt": 1,
            },
        }
        await asyncio.wait_for(
            produtor.send_and_wait("negociacao.dlt", dumps(falha).encode(), key=b"desconhecido",
                                   headers=cabecalhos_kafka(traceparent_atual())), timeout=5,
        )

    async def _publicar_outbox(self, produtor):
        laco = asyncio.get_running_loop()
        while True:
            try:
                enviou = await asyncio.to_thread(self._publicar_lote, laco, produtor)
            except RepositorioIndisponivel:
                enviou = False
            if not enviou:
                # outbox vazia: espera curta antes de olhar de novo
                await asyncio.sleep(0.25)

    def _publicar_lote(self, laco, produtor):
        with self.repositorio.transacao():
            conn = self.repositorio.conexao()
            # só o pendente mais antigo de cada chave entra no lote, preservando a ordem por negociação
            # 100 é o tamanho máximo do lote
            eventos = conn.execute("""
                SELECT event_id, topico, chave, envelope, tentativas, traceparent FROM public.negociacao_outbox o
                WHERE confirmado_em IS NULL AND proximo_envio <= now()
                  AND NOT EXISTS (SELECT 1 FROM public.negociacao_outbox a WHERE a.chave = o.chave
                                  AND a.confirmado_em IS NULL AND a.sequencia < o.sequencia)
                ORDER BY sequencia LIMIT 100 FOR UPDATE SKIP LOCKED
            """).fetchall()
            if not eventos:
                return False
            # prazo total para o lote inteiro, para um envio travado não multiplicar a espera
            prazo = time.monotonic() + 5
            # os registros ficam bloqueados durante o envio: a outra réplica não envia o mesmo eventId junto
            envios = [
                (evento, asyncio.run_coroutine_threadsafe(produtor.send_and_wait(
                    evento["topico"], dumps(evento["envelope"]).encode(), key=evento["chave"].encode(),
                    headers=cabecalhos_kafka(evento["traceparent"]),
                ), laco))
                for evento in eventos
            ]
            confirmados = []
            for evento, envio in envios:
                try:
                    envio.result(timeout=max(0.0, prazo - time.monotonic()))
                # qualquer falha, esperada ou não, reagenda só este evento e não desfaz o lote
                except Exception:
                    envio.cancel()
                    conn.execute("""
                        UPDATE public.negociacao_outbox
                        SET tentativas = tentativas + 1, proximo_envio = now() + %s * interval '1 second'
                        WHERE event_id = %s
                    """, (min(30, 2 ** min(evento["tentativas"], 5)), evento["event_id"]))
                    log.warning("Publicação pendente de confirmação", extra={"eventId": str(evento["event_id"])})
                else:
                    confirmados.append(evento["event_id"])
            if confirmados:
                conn.execute("UPDATE public.negociacao_outbox SET confirmado_em = now() WHERE event_id = ANY(%s)",
                             (confirmados,))
        return True
