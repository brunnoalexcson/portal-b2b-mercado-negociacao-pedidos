"""RNF-20 do kit: o cliente Kafka do Mercado conecta ao cluster seguro (SASL_SSL com SCRAM-SHA-256) pelas
variáveis que o `docker-compose.aws.yml` injeta, e continua em PLAINTEXT sem elas (local, CI e AWS atual)."""
import asyncio
import datetime as dt
import ssl

import pytest
from aiokafka import AIOKafkaConsumer, AIOKafkaProducer
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from app.adaptadores import kafka
from app.adaptadores.kafka import EventBusKafka, opcoes_seguranca

SENHA = "segredo-do-redpanda"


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


def _sasl_ssl(ca_crt, **extra):
    return {"KAFKA_SECURITY_PROTOCOL": "SASL_SSL", "KAFKA_SASL_MECHANISM": "SCRAM-SHA-256",
            "KAFKA_SASL_USERNAME": "admin", "KAFKA_SASL_PASSWORD": SENHA, "KAFKA_SSL_CAFILE": ca_crt, **extra}


def test_sem_variaveis_a_conexao_e_plaintext():
    assert opcoes_seguranca({}) == {"security_protocol": "PLAINTEXT"}


def test_aws_atual_continua_plaintext_mesmo_com_as_demais_variaveis_do_kit():
    """O kit sempre injeta mecanismo, usuário, senha vazia e caminho do certificado; com PLAINTEXT, nada disso vale."""
    ambiente = {"KAFKA_SECURITY_PROTOCOL": "PLAINTEXT", "KAFKA_SASL_MECHANISM": "SCRAM-SHA-256",
                "KAFKA_SASL_USERNAME": "admin", "KAFKA_SASL_PASSWORD": "",
                "KAFKA_SSL_CAFILE": "/etc/portal-certs/ca.crt"}
    assert opcoes_seguranca(ambiente) == {"security_protocol": "PLAINTEXT"}


def test_sasl_ssl_monta_scram_e_tls_com_o_certificado_do_kit(ca_crt):
    opcoes = opcoes_seguranca(_sasl_ssl(ca_crt))
    assert opcoes["security_protocol"] == "SASL_SSL"
    assert opcoes["sasl_mechanism"] == "SCRAM-SHA-256"
    assert (opcoes["sasl_plain_username"], opcoes["sasl_plain_password"]) == ("admin", SENHA)
    contexto = opcoes["ssl_context"]
    assert isinstance(contexto, ssl.SSLContext)
    assert contexto.verify_mode == ssl.CERT_REQUIRED and contexto.check_hostname
    assert any(c["subject"] == ((("commonName", "portal-b2b-ca-teste"),),) for c in contexto.get_ca_certs())


def test_protocolo_e_mecanismo_aceitam_minusculas_e_mecanismo_tem_padrao(ca_crt):
    ambiente = _sasl_ssl(ca_crt, KAFKA_SECURITY_PROTOCOL=" sasl_ssl ")
    del ambiente["KAFKA_SASL_MECHANISM"]
    assert opcoes_seguranca(ambiente)["sasl_mechanism"] == "SCRAM-SHA-256"
    sha512 = opcoes_seguranca(_sasl_ssl(ca_crt, KAFKA_SASL_MECHANISM="scram-sha-512"))
    assert sha512["sasl_mechanism"] == "SCRAM-SHA-512"


@pytest.mark.parametrize("faltando", ["KAFKA_SASL_USERNAME", "KAFKA_SASL_PASSWORD"])
def test_sasl_sem_usuario_ou_senha_impede_a_subida_sem_vazar_a_senha(ca_crt, faltando):
    ambiente = _sasl_ssl(ca_crt, **{faltando: ""})
    with pytest.raises(ValueError, match="KAFKA_SASL_USERNAME e KAFKA_SASL_PASSWORD") as erro:
        opcoes_seguranca(ambiente)
    assert SENHA not in str(erro.value)


@pytest.mark.parametrize("ambiente, campo", [
    ({"KAFKA_SECURITY_PROTOCOL": "TLS"}, "KAFKA_SECURITY_PROTOCOL"),
    ({"KAFKA_SECURITY_PROTOCOL": "SASL_PLAINTEXT", "KAFKA_SASL_MECHANISM": "GSSAPI",
      "KAFKA_SASL_USERNAME": "admin", "KAFKA_SASL_PASSWORD": SENHA}, "KAFKA_SASL_MECHANISM"),
])
def test_valores_desconhecidos_impedem_a_subida(ambiente, campo):
    with pytest.raises(ValueError, match=campo) as erro:
        opcoes_seguranca(ambiente)
    assert SENHA not in str(erro.value)


def test_certificado_inexistente_ou_invalido_impede_a_subida(tmp_path, ca_crt):
    with pytest.raises(ValueError, match="KAFKA_SSL_CAFILE"):
        opcoes_seguranca(_sasl_ssl(ca_crt, KAFKA_SSL_CAFILE=str(tmp_path / "nao-existe.crt")))
    invalido = tmp_path / "invalido.crt"
    invalido.write_text("não é um certificado")
    with pytest.raises(ValueError, match="KAFKA_SSL_CAFILE"):
        opcoes_seguranca(_sasl_ssl(ca_crt, KAFKA_SSL_CAFILE=str(invalido)))


def test_ssl_sem_sasl_nao_exige_usuario(ca_crt):
    opcoes = opcoes_seguranca({"KAFKA_SECURITY_PROTOCOL": "SSL", "KAFKA_SSL_CAFILE": ca_crt})
    assert set(opcoes) == {"security_protocol", "ssl_context"}


def test_aiokafka_aceita_as_opcoes_no_produtor_e_no_consumidor(ca_crt):
    """O construtor do `aiokafka` recusa combinações incoerentes (SASL_SSL sem contexto TLS, mecanismo sem senha)."""
    async def construir():
        for opcoes in (opcoes_seguranca({}), opcoes_seguranca(_sasl_ssl(ca_crt))):
            produtor = AIOKafkaProducer(bootstrap_servers="rp-0:19092", acks="all", enable_idempotence=True, **opcoes)
            consumidor = AIOKafkaConsumer("demanda_criada", bootstrap_servers="rp-0:19092", group_id="teste",
                                          enable_auto_commit=False, **opcoes)
            await produtor.stop()
            await consumidor.stop()
    asyncio.run(construir())


class _Parar(Exception):
    pass


def _cliente_falso(capturados):
    class Cliente:
        def __init__(self, *topicos, **kwargs):
            capturados.append(kwargs)

        async def start(self):
            raise _Parar

        async def stop(self):
            pass
    return Cliente


def test_event_bus_passa_as_mesmas_opcoes_ao_produtor_e_ao_consumidor(monkeypatch, ca_crt):
    capturados = []
    monkeypatch.setattr(kafka, "AIOKafkaProducer", _cliente_falso(capturados))
    monkeypatch.setattr(kafka, "AIOKafkaConsumer", _cliente_falso(capturados))
    opcoes = opcoes_seguranca(_sasl_ssl(ca_crt))
    bus = EventBusKafka("rp-0:19092,rp-1:19092", "mercado-service-v1", None, seguranca=opcoes)
    bus.subscribe("demanda_criada", lambda mensagem: None)
    monkeypatch.setattr(kafka.asyncio, "sleep", _parar_no_sleep)

    with pytest.raises(_Parar):
        asyncio.run(bus._consumir())
    with pytest.raises(_Parar):
        asyncio.run(bus.run())

    assert len(capturados) == 2
    for kwargs in capturados:
        assert kwargs["bootstrap_servers"] == "rp-0:19092,rp-1:19092"
        assert {chave: kwargs[chave] for chave in opcoes} == opcoes


async def _parar_no_sleep(_segundos):
    raise _Parar


def test_event_bus_sem_opcoes_mantem_o_comportamento_anterior(monkeypatch):
    capturados = []
    monkeypatch.setattr(kafka, "AIOKafkaConsumer", _cliente_falso(capturados))
    bus = EventBusKafka("broker:9092", "mercado-demo", None)
    bus.subscribe("demanda_criada", lambda mensagem: None)
    with pytest.raises(_Parar):
        asyncio.run(bus._consumir())
    assert not {"security_protocol", "sasl_mechanism", "ssl_context"} & set(capturados[0])


def test_publicacao_espera_o_broker_e_a_falha_vira_broker_indisponivel():
    """DG-73: sem outbox, `publish` envia e espera o acks=all; sem confirmação, lança `BrokerIndisponivel` (a API
    responde 503 e a mensagem consumida volta) e marca a falha para o consumidor reentregar."""
    import threading

    from aiokafka.errors import KafkaError

    from app.portas import BrokerIndisponivel, DependenciaIndisponivel

    bus = EventBusKafka("broker:9092", "mercado-demo", None)
    with pytest.raises(BrokerIndisponivel):
        bus.publish("leilao_iniciado", "n1", {"eventId": "e1"})   # produtor ainda não iniciado
    assert issubclass(BrokerIndisponivel, DependenciaIndisponivel) and not bus.disponivel()
    laco = asyncio.new_event_loop()
    thread = threading.Thread(target=laco.run_forever, daemon=True)
    thread.start()
    enviados = []

    class Produtor:
        async def send_and_wait(self, topico, valor, key, headers):
            enviados.append((topico, key))

    class ProdutorFalho:
        async def send_and_wait(self, topico, valor, key, headers):
            raise KafkaError("sem líder")
    try:
        bus.loop, bus.produtor = laco, Produtor()
        bus.publish("leilao_iniciado", "n1", {"eventId": "e1"})
        assert enviados == [("leilao_iniciado", b"n1")]
        bus.produtor = ProdutorFalho()
        bus._local.falha_publicacao = False
        with pytest.raises(BrokerIndisponivel):
            bus.publish("mercado.dlt", "n1", {"eventId": "e2"})
        assert bus._local.falha_publicacao is True
    finally:
        laco.call_soon_threadsafe(laco.stop)
        thread.join(timeout=5)
