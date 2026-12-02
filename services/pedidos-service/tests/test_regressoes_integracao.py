"""Falhas de entrada e recuperação identificadas na revisão de integração."""
import asyncio
import json
from decimal import Decimal
from types import SimpleNamespace

import pytest
from aiokafka.errors import KafkaConnectionError

from app import contratos
from app.adaptadores import kafka
from app.adaptadores.kafka import KafkaEventBus
from app.main import create_app, reconciliar
from app.servico import original_dlt
from app.jsonio import dumps
from tests.dubles import Chaves, Relogio, Repositorio
from tests.test_aceitacao import Ambiente, PROD


@pytest.mark.parametrize("falha", [KafkaConnectionError("broker indisponível"), TimeoutError()])
def test_prontidao_kafka_volta_quando_metadados_voltam(falha, monkeypatch):
    async def executar():
        broker_voltou = asyncio.Event()
        consulta_falhou = asyncio.Event()
        consumo_retomado = asyncio.Event()
        bus = KafkaEventBus(None, "sem-rede", "teste")

        class Consumidor:
            async def start(self):
                pass

            async def topics(self):
                if not broker_voltou.is_set():
                    consulta_falhou.set()
                    raise falha
                return set(contratos.CONSUMIDOS) | set(contratos.PUBLICADOS)

            async def getmany(self, **kwargs):
                consumo_retomado.set()
                await asyncio.Future()

            async def stop(self):
                pass

        monkeypatch.setattr(kafka, "AIOKafkaConsumer", lambda *args, **kwargs: Consumidor())
        bus._verificado_em = kafka.time.monotonic() - 4
        tarefa = asyncio.create_task(bus._consumir(None))
        try:
            await asyncio.wait_for(consulta_falhou.wait(), timeout=2)
            assert not bus.disponivel()
            broker_voltou.set()
            await asyncio.wait_for(consumo_retomado.wait(), timeout=3)
            assert bus.disponivel()
        finally:
            tarefa.cancel()
            await asyncio.gather(tarefa, return_exceptions=True)

    asyncio.run(executar())


@pytest.mark.parametrize("valor", ["1E+1000000", "0.010000000000000000000000000001", "1E-1000100"])
def test_quantidade_fora_do_contrato_e_rejeitada(valor):
    with pytest.raises(contratos.Invalido):
        contratos.numero({"quantidade": Decimal(valor)}, "quantidade", 2, contratos.MAX_QUANTIDADE)


def test_cidade_nao_persistivel_retorna_422_sem_alterar_pedido():
    amb = Ambiente().V()
    response = amb.cliente.put(f"/api/v1/pedidos/{amb.p[1]}/destino",
                               content=json.dumps({"cidade": "Anápolis\ud800", "uf": "GO"}),
                               headers={**amb.token("COMP"), "Content-Type": "application/json"})
    assert response.status_code == 422
    assert response.json()["codigo"] == "VALIDACAO_INVALIDA"
    assert amb.pedido(1)["versao"] == 3


def test_coletor_encontra_metricas_http_e_log_tem_correlacao(caplog):
    amb = Ambiente().T()
    caminho = f"/api/v1/pedidos/{amb.p[1]}"
    correlacao = "teste-correlacao-prometheus"
    with caplog.at_level("INFO", logger="pedidos"):
        resposta = amb.cliente.get(caminho, headers={**amb.token("F1"), "X-Correlation-Id": correlacao})
    assert resposta.status_code == 200
    dados = amb.cliente.get("/metrics").text
    assert ('http_requests_total{method="GET",path="/api/v1/pedidos/{pedido_id}",'
            'service="pedidos-service",status_code="200"} 1.0') in dados
    assert ('http_request_duration_seconds_count{method="GET",path="/api/v1/pedidos/{pedido_id}",'
            'service="pedidos-service"} 1.0') in dados
    assert any(getattr(registro, "correlationId", None) == correlacao for registro in caplog.records)


@pytest.mark.parametrize("selecao_primeiro", [False, True])
def test_rodada_adiantada_conclui_entrega_apos_indisponibilidade(selecao_primeiro):
    amb = Ambiente().A()
    dados = {"pedidoId": amb.p[1], "solicitacaoFreteId": "sol-segunda"}
    escolha = {**dados, "entregaId": "ent-go-31", "cotacaoId": "cot-go-18",
               "transportadoraId": "tra-go-8", "tentativa": 1, "preco": 150,
               "prazoDias": 2, "status": "FRETE_SELECIONADO"}
    if selecao_primeiro:
        selecao = amb.enviar("frete_selecionado", escolha, correlacao="selecao-adiantada")
    amb.enviar("solicitacao_frete_criada", {**dados, "status": "ABERTA"})
    if not selecao_primeiro:
        selecao = amb.enviar("frete_selecionado", escolha, correlacao="selecao-adiantada")
    amb.entregar()
    assert amb.pedido(1)["status"] == "AGUARDANDO_FRETE"

    # A mensagem seguinte pode cair numa réplica diferente.
    amb.app = create_app(amb.bus, amb.relogio, amb.repo, amb.chaves)
    amb.enviar("frete_indisponivel", {"pedidoId": amb.p[1], "solicitacaoFreteId": "sol-go-21",
                                     "motivo": "SEM_COTACAO", "ocorridoEm": "2026-11-21T02:00:00Z"})
    historico = [m for _, m in amb.bus.de("pedido_atualizado") if m["aggregateId"] == amb.p[1]]
    assert [m["payload"]["status"] for m in historico[-2:]] == ["FRETE_SELECIONADO", "ENTREGUE"]
    assert historico[-2]["correlationId"] == "selecao-adiantada"
    assert amb.pedido(1)["status"] == "ENTREGUE"
    assert amb.pedido(1)["frete"]["solicitacaoFreteId"] == "sol-segunda"
    amb.bus.handlers["frete_selecionado"](selecao)
    assert len(amb.atualizados(1)) == len(historico)


@pytest.mark.parametrize("campo", ["nome", "extra", "eventId", "aggregateId", "correlationId"])
@pytest.mark.parametrize("texto", ["Milho\ud800", "Milho\x00"])
@pytest.mark.parametrize("versao", ["1.0", "invalida"])
def test_texto_invalido_vai_para_dlt_e_confirma_offset(campo, texto, versao):
    class Produtor:
        def __init__(self):
            self.enviados = []

        async def send_and_wait(self, topico, valor, key):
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
                                   key=PROD.encode(), value=json.dumps(entrada).encode())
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


def test_reconciliador_alcanca_pedido_apos_cem_pendencias_sem_oferta():
    ambiente = Ambiente()
    ambiente.oferta(1)
    for indice in range(100):
        ambiente.solicitar(1, negociacaoId=f"antiga-{indice:03d}", fornecimentoId=f"ausente-{indice:03d}")
    ambiente.solicitar(1, negociacaoId="pronta-101")
    ambiente.produto()
    assert len(ambiente.repo.pendentes) == 101
    assert reconciliar(ambiente.app) == 1
    assert len(ambiente.repo.pedidos) == 1
    assert next(iter(ambiente.repo.pedidos.values()))["negociacaoId"] == "pronta-101"
    assert len(ambiente.repo.pendentes) == 100
    assert reconciliar(ambiente.app) == 0


def test_cursor_de_pendencias_resiste_a_remocao_do_lote_anterior():
    ambiente = Ambiente()
    for indice in range(205):
        ambiente.solicitar(1, negociacaoId=f"n-{indice:03d}")
    primeiro = ambiente.repo.listar_pendentes(100)
    ultimo = primeiro[-1]
    cursor = (ultimo["recebidoEm"], ultimo["negociacaoId"], ultimo["fornecimentoId"])
    for pendente in primeiro:
        ambiente.repo.remover_pendente(pendente["negociacaoId"], pendente["fornecimentoId"])
    segundo = ambiente.repo.listar_pendentes(100, apos=cursor)
    assert len(segundo) == 100
    assert segundo[0]["negociacaoId"] == "n-100"
    assert segundo[-1]["negociacaoId"] == "n-199"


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
