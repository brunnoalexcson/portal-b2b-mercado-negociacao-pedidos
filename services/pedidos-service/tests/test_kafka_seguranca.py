import asyncio
import ssl
from unittest.mock import AsyncMock, Mock

import pytest

from app.adaptadores import kafka


def test_kafka_local_usa_plaintext():
    assert kafka.opcoes_seguranca({}) == {"security_protocol": "PLAINTEXT"}


def test_sasl_ssl_valida_ca_e_nome_do_broker(monkeypatch):
    contexto = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    carregar_ca = Mock(return_value=contexto)
    monkeypatch.setattr(kafka.ssl, "create_default_context", carregar_ca)
    opcoes = kafka.opcoes_seguranca({
        "KAFKA_SECURITY_PROTOCOL": "SASL_SSL",
        "KAFKA_SASL_USERNAME": "pedidos",
        "KAFKA_SASL_PASSWORD": "exemplo-local",
        "KAFKA_SSL_CAFILE": "/etc/portal-certs/ca.crt",
    })

    carregar_ca.assert_called_once_with(cafile="/etc/portal-certs/ca.crt")
    assert opcoes == {
        "security_protocol": "SASL_SSL",
        "sasl_mechanism": "SCRAM-SHA-256",
        "sasl_plain_username": "pedidos",
        "sasl_plain_password": "exemplo-local",
        "ssl_context": contexto,
    }
    assert contexto.verify_mode == ssl.CERT_REQUIRED
    assert contexto.check_hostname


@pytest.mark.parametrize(("variaveis", "erro"), [
    ({"KAFKA_SECURITY_PROTOCOL": "INSEGURO"}, "KAFKA_SECURITY_PROTOCOL"),
    ({"KAFKA_SASL_MECHANISM": "INEXISTENTE"}, "KAFKA_SASL_MECHANISM"),
    ({"KAFKA_SASL_USERNAME": ""}, "KAFKA_SASL_USERNAME"),
    ({"KAFKA_SASL_PASSWORD": ""}, "KAFKA_SASL_PASSWORD"),
    ({"KAFKA_SSL_CAFILE": "/inexistente/ca.crt"}, "KAFKA_SSL_CAFILE"),
])
def test_configuracao_invalida_interrompe_subida_sem_expor_senha(variaveis, erro):
    ambiente = {
        "KAFKA_SECURITY_PROTOCOL": "SASL_SSL",
        "KAFKA_SASL_USERNAME": "pedidos",
        "KAFKA_SASL_PASSWORD": "segredo-de-teste",
        **variaveis,
    }
    with pytest.raises(ValueError, match=erro) as exc:
        kafka.opcoes_seguranca(ambiente)
    assert "segredo-de-teste" not in str(exc.value)


def test_produtor_e_consumidor_recebem_a_mesma_configuracao(monkeypatch):
    opcoes = kafka.opcoes_seguranca({
        "KAFKA_SECURITY_PROTOCOL": "SASL_SSL",
        "KAFKA_SASL_USERNAME": "pedidos",
        "KAFKA_SASL_PASSWORD": "exemplo-local",
    })
    barramento = kafka.KafkaEventBus(None, "broker:9092", "pedidos", seguranca=opcoes)
    cliente = Mock(start=AsyncMock(side_effect=asyncio.CancelledError),
                   stop=AsyncMock())
    produtor = Mock(return_value=cliente)
    consumidor = Mock(return_value=cliente)
    monkeypatch.setattr(kafka, "AIOKafkaProducer", produtor)
    monkeypatch.setattr(kafka, "AIOKafkaConsumer", consumidor)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(barramento.executar())
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(barramento._consumir(cliente))

    for construtor in (produtor, consumidor):
        assert {chave: construtor.call_args.kwargs[chave] for chave in opcoes} == opcoes
    assert cliente.stop.await_count == 2
