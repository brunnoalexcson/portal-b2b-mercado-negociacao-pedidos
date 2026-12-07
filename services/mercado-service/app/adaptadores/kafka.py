"""`EventBus` real: publicação síncrona com acks=all, consumidor `aiokafka` e DLT direta (§5.1, DG-73).

DG-73: o Banco só tem a tabela `public.mercado` para o Mercado, então não há outbox. O domínio publica no fim da
operação, ainda dentro da transação: se o broker não confirma, a publicação lança `BrokerIndisponivel`, a transação
é desfeita, a API responde 503 e a mensagem consumida é reentregue. Os eventos de uma negociação têm `eventId` fixo
(uuid5), então a repetição depois de uma falha no commit chega aos consumidores como duplicata."""
import asyncio
import logging
import ssl
import threading
from typing import Callable, Mapping

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer, TopicPartition
from aiokafka.errors import KafkaError

from app import contratos
from app.adaptadores.telemetria import cabecalhos_kafka, span_consumo, traceparent_atual
from app.jsonio import dumps, loads
from app.portas import BrokerIndisponivel, Clock, DependenciaIndisponivel, RepositorioIndisponivel

log = logging.getLogger("app.adaptadores.kafka")

TOPICOS_PUBLICADOS = ("modo_negociacao_definido", "leilao_iniciado", contratos.TOPICO_DLT)
ESPERA_REENTREGA = 5
TIMEOUT_ENVIO = 5
PROTOCOLOS = ("PLAINTEXT", "SSL", "SASL_PLAINTEXT", "SASL_SSL")
MECANISMOS_SASL = ("PLAIN", "SCRAM-SHA-256", "SCRAM-SHA-512")


def opcoes_seguranca(ambiente: Mapping[str, str]) -> dict:
    """RNF-20 do kit: argumentos de segurança do `aiokafka`, lidos das variáveis que o `docker-compose.aws.yml`
    injeta em todos os serviços. Sem `KAFKA_SECURITY_PROTOCOL`, a conexão é PLAINTEXT, como no ambiente local,
    no CI e na AWS antes do cluster seguro. Configuração incompleta impede a subida, em vez de deixar o
    serviço tentando conectar sem parar. Nenhuma mensagem de erro leva a senha (§5)."""
    protocolo = (ambiente.get("KAFKA_SECURITY_PROTOCOL") or "PLAINTEXT").strip().upper()
    if protocolo not in PROTOCOLOS:
        raise ValueError(f"KAFKA_SECURITY_PROTOCOL inválido: {protocolo}. Use um de {', '.join(PROTOCOLOS)}")
    opcoes: dict = {"security_protocol": protocolo}
    if protocolo.startswith("SASL_"):
        mecanismo = (ambiente.get("KAFKA_SASL_MECHANISM") or "SCRAM-SHA-256").strip().upper()
        if mecanismo not in MECANISMOS_SASL:
            raise ValueError(f"KAFKA_SASL_MECHANISM inválido: {mecanismo}. Use um de {', '.join(MECANISMOS_SASL)}")
        usuario = ambiente.get("KAFKA_SASL_USERNAME") or ""
        senha = ambiente.get("KAFKA_SASL_PASSWORD") or ""
        if not usuario.strip() or not senha:
            raise ValueError(f"KAFKA_SASL_USERNAME e KAFKA_SASL_PASSWORD são obrigatórias com {protocolo}")
        opcoes.update(sasl_mechanism=mecanismo, sasl_plain_username=usuario.strip(), sasl_plain_password=senha)
    if protocolo in ("SSL", "SASL_SSL"):
        # Valida o certificado do broker e o nome (os certificados do kit trazem os IPs dos nós).
        cafile = (ambiente.get("KAFKA_SSL_CAFILE") or "").strip() or None
        try:
            opcoes["ssl_context"] = ssl.create_default_context(cafile=cafile)
        except (OSError, ssl.SSLError) as exc:
            raise ValueError(f"KAFKA_SSL_CAFILE ilegível ou inválido: {cafile}") from exc
    return opcoes


class EventBusKafka:
    def __init__(self, servidores: str, grupo: str, clock: Clock,
                 ao_dlt: Callable[[str], None] | None = None, seguranca: Mapping | None = None):
        self.servidores = servidores
        self.grupo = grupo
        # Mesmas opções no produtor e no consumidor (`opcoes_seguranca`); vazio = PLAINTEXT.
        self.seguranca = dict(seguranca or {})
        self.clock = clock
        self.ao_dlt = ao_dlt
        self.handlers: dict[str, Callable[[dict], None]] = {}
        self.loop: asyncio.AbstractEventLoop | None = None
        self.produtor: AIOKafkaProducer | None = None
        self._local = threading.local()
        self._ultima_verificacao = float("-inf")

    # ------------------------------------------------------------ porta EventBus

    def subscribe(self, topic: str, handler: Callable[[dict], None]) -> None:
        self.handlers[topic] = handler

    def publish(self, topic: str, key: str, message: dict) -> None:
        """Envia e espera a confirmação do broker (acks=all). Chamada fora do laço de eventos: das threads da API,
        do agendador e do handler de consumo."""
        try:
            if self.loop is None or self.produtor is None:
                raise RuntimeError("Produtor Kafka não iniciado")
            futuro = asyncio.run_coroutine_threadsafe(self._enviar(topic, key, message, traceparent_atual()),
                                                      self.loop)
            futuro.result(timeout=TIMEOUT_ENVIO + 1)
        except Exception as exc:
            # na DLT o domínio só registra a falha; a marca faz a mensagem consumida ser reentregue
            self._local.falha_publicacao = True
            raise BrokerIndisponivel(f"{type(exc).__name__}: {exc}") from exc

    def disponivel(self) -> bool:
        if self.loop is None or self.produtor is None:
            return False
        return self.loop.time() - self._ultima_verificacao < 8

    # ------------------------------------------------------------ ciclo de vida

    async def run(self):
        self.loop = asyncio.get_running_loop()
        while True:
            produtor = AIOKafkaProducer(bootstrap_servers=self.servidores, acks="all", enable_idempotence=True,
                                        request_timeout_ms=TIMEOUT_ENVIO * 1000, **self.seguranca)
            try:
                await produtor.start()
                self.produtor = produtor
                await self._consumir()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("Reiniciando Kafka: %s", type(exc).__name__)
                await asyncio.sleep(1)
            finally:
                self._ultima_verificacao = float("-inf")
                self.produtor = None
                await produtor.stop()

    async def _enviar(self, topico: str, chave: str, mensagem: dict, traceparent: str | None = None):
        """O `traceparent` vai no cabeçalho Kafka, nunca no envelope (§7.3)."""
        await asyncio.wait_for(self.produtor.send_and_wait(topico, dumps(mensagem).encode("utf-8", "surrogatepass"),
                                                           key=chave.encode("utf-8", "surrogatepass"),
                                                           headers=cabecalhos_kafka(traceparent)),
                               timeout=TIMEOUT_ENVIO)

    # ------------------------------------------------------------ consumidor

    async def _consumir(self):
        topicos = tuple(self.handlers)
        consumidor = AIOKafkaConsumer(*topicos, bootstrap_servers=self.servidores, group_id=self.grupo,
                                      enable_auto_commit=False, auto_offset_reset="earliest",
                                      request_timeout_ms=TIMEOUT_ENVIO * 1000, **self.seguranca)
        await consumidor.start()
        try:
            while True:
                await self._verificar_topicos(consumidor, topicos)
                try:
                    mensagem = await asyncio.wait_for(consumidor.getone(), timeout=1)
                except TimeoutError:
                    continue
                while True:
                    try:
                        if await self._processar(mensagem):
                            await consumidor.commit({TopicPartition(mensagem.topic, mensagem.partition):
                                                     mensagem.offset + 1})
                            break
                        motivo = "DLT não confirmada"
                    except RepositorioIndisponivel:
                        motivo = "banco indisponível"
                    except DependenciaIndisponivel:
                        motivo = "broker não confirmou a publicação"
                    except (KafkaError, TimeoutError) as exc:
                        motivo = f"broker: {type(exc).__name__}"
                    log.warning("Mensagem será reentregue em %ss (%s)", ESPERA_REENTREGA, motivo)
                    await asyncio.sleep(ESPERA_REENTREGA)
                    await self._verificar_topicos(consumidor, topicos)
        finally:
            await consumidor.stop()

    async def _verificar_topicos(self, consumidor, topicos):
        agora = self.loop.time()
        if agora - self._ultima_verificacao < 3:
            return
        existentes = await asyncio.wait_for(consumidor.topics(), timeout=4)
        faltando = (set(topicos) | set(TOPICOS_PUBLICADOS)) - existentes
        if faltando:
            log.warning("Tópicos não provisionados: %s", ", ".join(sorted(faltando)))
            return
        self._ultima_verificacao = agora

    async def _processar(self, mensagem) -> bool:
        """True quando o offset pode ser confirmado. Roda dentro do span de consumo (RNF-32 do kit)."""
        with span_consumo(mensagem.topic, mensagem.headers):
            return await self._processar_no_span(mensagem)

    async def _processar_no_span(self, mensagem) -> bool:
        try:
            dados = loads((mensagem.value or b"").decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            original = (mensagem.value or b"").decode("utf-8", errors="replace")
            chave, envelope = contratos.evento_dlt(mensagem.topic, original, "EVENTO_INVALIDO",
                                                   "Mensagem não é JSON em UTF-8.", "", 1, self.clock.now())
            await self._enviar(contratos.TOPICO_DLT, chave, envelope, traceparent_atual())
            if self.ao_dlt is not None:
                self.ao_dlt(mensagem.topic)
            return True
        handler = self.handlers[mensagem.topic]
        return not await asyncio.to_thread(self._executar_handler, handler, dados)

    def _executar_handler(self, handler, dados) -> bool:
        """Roda o handler fora do laço de eventos; devolve True se uma publicação na DLT falhou."""
        self._local.falha_publicacao = False
        handler(dados)
        return self._local.falha_publicacao
