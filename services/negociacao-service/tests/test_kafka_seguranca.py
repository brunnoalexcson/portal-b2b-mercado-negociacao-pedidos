import asyncio
import datetime as dt
import ssl
from unittest.mock import AsyncMock, Mock

import pytest
from aiokafka import AIOKafkaConsumer, AIOKafkaProducer
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from app.adaptadores import kafka


@pytest.fixture(scope="module")
def ca_crt(tmp_path_factory):
    """Autoridade certificadora autoassinada, como a que o `aws-setup-redpanda-cluster.sh` do kit gera."""
    chave = ec.generate_private_key(ec.SECP256R1())
    nome = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "portal-b2b-ca-teste")])
    agora = dt.datetime.now(dt.timezone.utc)
    certificado = (x509.CertificateBuilder().subject_name(nome).issuer_name(nome).public_key(chave.public_key())
                   .serial_number(x509.random_serial_number()).not_valid_before(agora)
                   .not_valid_after(agora + dt.timedelta(days=1))
                   .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
                   .sign(chave, hashes.SHA256()))
    caminho = tmp_path_factory.mktemp("certs") / "ca.crt"
    caminho.write_bytes(certificado.public_bytes(serialization.Encoding.PEM))
    return str(caminho)


def test_kafka_local_usa_plaintext():
    assert kafka.opcoes_seguranca({}) == {"security_protocol": "PLAINTEXT"}


def test_sasl_ssl_monta_scram_e_tls_com_a_ca_do_kit(ca_crt):
    opcoes = kafka.opcoes_seguranca({
        "KAFKA_SECURITY_PROTOCOL": "SASL_SSL",
        "KAFKA_SASL_USERNAME": "negociacao",
        "KAFKA_SASL_PASSWORD": "exemplo-local",
        "KAFKA_SSL_CAFILE": ca_crt,
    })

    contexto = opcoes.pop("ssl_context")
    assert opcoes == {
        "security_protocol": "SASL_SSL",
        "sasl_mechanism": "SCRAM-SHA-256",
        "sasl_plain_username": "negociacao",
        "sasl_plain_password": "exemplo-local",
    }
    assert contexto.verify_mode == ssl.CERT_REQUIRED
    assert contexto.check_hostname
    assert [ca["subject"] for ca in contexto.get_ca_certs()] == [((("commonName", "portal-b2b-ca-teste"),),)]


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
        "KAFKA_SASL_USERNAME": "negociacao",
        "KAFKA_SASL_PASSWORD": "segredo-de-teste",
        **variaveis,
    }
    with pytest.raises(ValueError, match=erro) as exc:
        kafka.opcoes_seguranca(ambiente)
    assert "segredo-de-teste" not in str(exc.value)


def test_certificado_invalido_impede_a_subida(tmp_path):
    invalido = tmp_path / "invalido.crt"
    invalido.write_text("não é um certificado")
    with pytest.raises(ValueError, match="KAFKA_SSL_CAFILE"):
        kafka.opcoes_seguranca({"KAFKA_SECURITY_PROTOCOL": "SSL", "KAFKA_SSL_CAFILE": str(invalido)})


def test_aiokafka_aceita_as_opcoes_no_produtor_e_no_consumidor(ca_crt):
    async def construir():
        sasl_ssl = {"KAFKA_SECURITY_PROTOCOL": "SASL_SSL", "KAFKA_SASL_USERNAME": "negociacao",
                    "KAFKA_SASL_PASSWORD": "exemplo-local", "KAFKA_SSL_CAFILE": ca_crt}
        for opcoes in (kafka.opcoes_seguranca({}), kafka.opcoes_seguranca(sasl_ssl)):
            # mesmos argumentos do adaptador; o construtor recusa combinações incoerentes sem conectar
            produtor = AIOKafkaProducer(bootstrap_servers="rp-0:19092", acks="all", enable_idempotence=True, **opcoes)
            consumidor = AIOKafkaConsumer("leilao_iniciado", bootstrap_servers="rp-0:19092", group_id="teste",
                                          enable_auto_commit=False, **opcoes)
            await produtor.stop()
            await consumidor.stop()
    asyncio.run(construir())


def test_produtor_e_consumidor_recebem_a_mesma_configuracao(monkeypatch):
    opcoes = kafka.opcoes_seguranca({
        "KAFKA_SECURITY_PROTOCOL": "SASL_SSL",
        "KAFKA_SASL_USERNAME": "negociacao",
        "KAFKA_SASL_PASSWORD": "exemplo-local",
    })
    barramento = kafka.Kafka(None, "broker:9092", "negociacao", seguranca=opcoes)
    cliente = Mock(start=AsyncMock(side_effect=asyncio.CancelledError), stop=AsyncMock())
    produtor = Mock(return_value=cliente)
    consumidor = Mock(return_value=cliente)
    monkeypatch.setattr(kafka, "AIOKafkaProducer", produtor)
    monkeypatch.setattr(kafka, "AIOKafkaConsumer", consumidor)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(barramento.run())
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(barramento._consumir(cliente))

    for construtor in (produtor, consumidor):
        assert {chave: construtor.call_args.kwargs[chave] for chave in opcoes} == opcoes
    assert cliente.stop.await_count == 2
