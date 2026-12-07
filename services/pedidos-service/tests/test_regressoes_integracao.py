"""Falhas de entrada e recuperação identificadas na revisão de integração."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from app.adaptadores.kafka import KafkaEventBus
from app.main import create_app, reconciliar
from app.servico import original_dlt
from app.jsonio import dumps
from tests.dubles import Chaves, Relogio, Repositorio
from tests.test_aceitacao import Ambiente, PROD


@pytest.mark.parametrize("campo", ["nome", "extra", "eventId", "aggregateId", "correlationId"])
@pytest.mark.parametrize("texto", ["Milho\ud800", "Milho\x00"])
@pytest.mark.parametrize("versao", ["1.0", "invalida"])
def test_texto_invalido_vai_para_dlt_e_confirma_offset(campo, texto, versao):
    class Produtor:
        def __init__(self):
            self.enviados = []

        async def send_and_wait(self, topico, valor, key, headers=None):
            self.enviados.append((topico, json.loads(valor), key))

    class Consumidor:
        def __init__(self):
            self.commits = []

        async def commit(self, offsets):
            self.commits.append(offsets)

    async def executar():
        repo = Repositorio()
        bus = KafkaEventBus(repo, "sem-rede", "teste")
        create_app(bus, Relogio(), repo, Chaves({}))
        entrada = Ambiente().produto()
        entrada["eventVersion"] = versao
        if campo in ("eventId", "aggregateId", "correlationId"):
            entrada[campo] = texto
        else:
            entrada["payload"][campo] = texto
        mensagem = SimpleNamespace(topic="produto_cadastrado", partition=0, offset=7,
                                   key=PROD.encode(), value=json.dumps(entrada).encode(), headers=())
        produtor, consumidor = Produtor(), Consumidor()
        assert await bus._tratar(produtor, consumidor, mensagem) is True
        assert len(produtor.enviados) == len(consumidor.commits) == 1
        topico, falha, chave = produtor.enviados[0]
        assert topico == "pedidos.dlt" and chave == PROD.encode()
        assert falha["payload"]["error"] == "EVENTO_INVALIDO"
        assert not repo.produtos
        assert list(consumidor.commits[0].values()) == [8]
        # O consumidor continua apto a tratar a mensagem seguinte.
        mensagem.offset = 8
        mensagem.value = json.dumps(Ambiente().produto()).encode()
        assert await bus._tratar(produtor, consumidor, mensagem) is True
        assert PROD in repo.produtos
        assert list(consumidor.commits[-1].values()) == [9]

    asyncio.run(executar())


def uid(prefixo, indice):
    """UUID ordenável pelo índice (os IDs do BDSD são UUID)."""
    return f"{prefixo}{indice:07d}-0000-4000-8000-000000000000"


def test_reconciliador_alcanca_pedido_apos_cem_pendencias_sem_oferta():
    ambiente = Ambiente()
    ambiente.oferta(1)
    for indice in range(100):
        ambiente.solicitar(1, negociacaoId=uid("a", indice), fornecimentoId=uid("b", indice))
    ambiente.solicitar(1, negociacaoId=uid("c", 101))
    ambiente.produto()
    assert len(ambiente.repo.pendentes) == 101
    assert reconciliar(ambiente.app) == 1
    assert len(ambiente.repo.pedidos) == 1
    assert next(iter(ambiente.repo.pedidos.values()))["negociacaoId"] == uid("c", 101)
    assert len(ambiente.repo.pendentes) == 100
    assert reconciliar(ambiente.app) == 0


def test_cursor_de_pendencias_resiste_a_remocao_do_lote_anterior():
    ambiente = Ambiente()
    for indice in range(205):
        ambiente.solicitar(1, negociacaoId=uid("d", indice))
    primeiro = ambiente.repo.listar_pendentes(100)
    ultimo = primeiro[-1]
    cursor = (ultimo["recebidoEm"], ultimo["negociacaoId"], ultimo["fornecimentoId"])
    for pendente in primeiro:
        ambiente.repo.remover_pendente(pendente["negociacaoId"], pendente["fornecimentoId"])
    segundo = ambiente.repo.listar_pendentes(100, apos=cursor)
    assert len(segundo) == 100
    assert segundo[0]["negociacaoId"] == uid("d", 100)
    assert segundo[-1]["negociacaoId"] == uid("d", 199)


def test_dlt_limita_tamanho_contando_unicode_escapado():
    original = original_dlt({"texto": "\ud800" * 15000})
    tamanho = len(dumps(original).encode("utf-8", "backslashreplace")) if isinstance(original, dict) else len(original.encode())
    assert tamanho <= 64 * 1024


def test_dlt_omite_objeto_profundo_sem_falhar_na_redacao():
    valor = {"password": "segredo"}
    for _ in range(4000):
        valor = {"extra": valor}
    original = original_dlt(valor)
    assert isinstance(original, str)
    assert "segredo" not in original
