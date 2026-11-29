import asyncio
import contextlib

from aiokafka.errors import KafkaError

import app.adaptadores.kafka as modulo_kafka
from app.adaptadores.kafka import TOPICOS, Kafka
from app.portas import RepositorioIndisponivel


class RepositorioFalso:
    def transacao(self):
        raise RepositorioIndisponivel


class ProdutorFalso:
    def __init__(self, **opcoes):
        pass

    async def start(self):
        pass

    async def stop(self):
        pass


class ClienteFalso:
    def __init__(self):
        self.fechado = False

    async def close(self):
        self.fechado = True


def test_consumidor_recriado_quando_stop_levanta_cancelled_error(monkeypatch):
    consumidores = []
    reconectou = asyncio.Event()
    sleep_real = asyncio.sleep

    class ConsumidorFalso:
        def __init__(self, *topicos, **opcoes):
            self._client = ClienteFalso()
            consumidores.append(self)

        async def start(self):
            pass

        async def topics(self):
            if len(consumidores) == 1:
                raise KafkaError("broker fora")
            reconectou.set()
            return TOPICOS

        async def stop(self):
            raise asyncio.CancelledError

    monkeypatch.setattr(modulo_kafka, "AIOKafkaProducer", ProdutorFalso)
    monkeypatch.setattr(modulo_kafka, "AIOKafkaConsumer", ConsumidorFalso)
    monkeypatch.setattr(asyncio, "sleep", lambda s: sleep_real(0 if s == 5 else s))

    async def executar():
        kafka = Kafka(RepositorioFalso(), "broker:9092", "grupo")
        tarefa = asyncio.create_task(kafka.run())
        try:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(reconectou.wait(), timeout=0.2)
            assert len(consumidores) == 2
            assert consumidores[0]._client.fechado
            assert kafka.disponivel()
        finally:
            tarefa.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await tarefa

    asyncio.run(executar())


def test_cancelamento_durante_stop_do_consumidor_encerra_run(monkeypatch):
    parando = asyncio.Event()

    class ConsumidorFalso:
        def __init__(self, *topicos, **opcoes):
            self._client = ClienteFalso()

        async def start(self):
            pass

        async def topics(self):
            raise KafkaError("broker fora")

        async def stop(self):
            parando.set()
            await asyncio.sleep(10)

    monkeypatch.setattr(modulo_kafka, "AIOKafkaProducer", ProdutorFalso)
    monkeypatch.setattr(modulo_kafka, "AIOKafkaConsumer", ConsumidorFalso)

    async def executar():
        kafka = Kafka(RepositorioFalso(), "broker:9092", "grupo")
        tarefa = asyncio.create_task(kafka.run())
        try:
            await asyncio.wait_for(parando.wait(), timeout=0.2)
            tarefa.cancel()
            await asyncio.wait([tarefa], timeout=0.2)
            assert tarefa.done()
        finally:
            tarefa.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await tarefa

    asyncio.run(executar())
