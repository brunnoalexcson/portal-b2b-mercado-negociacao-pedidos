"""Regressões de migração e concorrência com PostgreSQL real da demo."""
import asyncio
import os
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from datetime import datetime, timedelta, timezone
from threading import Barrier, Event
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg import sql
from psycopg.conninfo import make_conninfo

from app.adaptadores.postgres import PostgresRepositorio
from app.adaptadores.kafka import KafkaEventBus
from app.jsonio import dumps
from app.main import create_app, reconciliar
from app.portas import RepositorioIndisponivel
from tests.dubles import Chaves, Relogio
from tests.test_aceitacao import Ambiente

pytestmark = pytest.mark.skipif(os.getenv("PEDIDOS_DEMO") != "1", reason="Requer PostgreSQL da demo")


@pytest.fixture
def banco_isolado(monkeypatch):
    admin_url = os.environ["TEST_DATABASE_ADMIN_URL"]
    nome = "pedidos_regressao_" + uuid4().hex
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} OWNER portal_ddl").format(sql.Identifier(nome)))
    url_ddl = make_conninfo(os.environ["MIGRATION_DATABASE_URL"], dbname=nome)
    url_app = make_conninfo(os.environ["DATABASE_URL"], dbname=nome)
    with psycopg.connect(url_ddl) as conn:
        conn.execute("CREATE SCHEMA pedidos AUTHORIZATION portal_ddl")
        conn.execute("GRANT USAGE ON SCHEMA pedidos TO svc_pedidos")
    # SQLAlchemy/Alembic precisam da URL, enquanto psycopg também aceita conninfo.
    from sqlalchemy.engine import make_url
    ddl_original = make_url(os.environ["MIGRATION_DATABASE_URL"])
    monkeypatch.setenv("MIGRATION_DATABASE_URL", ddl_original.set(database=nome).render_as_string(hide_password=False))
    try:
        yield url_ddl, url_app
    finally:
        with psycopg.connect(admin_url, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(nome)))


def migrar(revisao="head"):
    command.upgrade(Config("alembic.ini"), revisao)


def test_duas_replicas_deduplicam_criacao_e_serializam_fechamento(banco_isolado):
    _, url_app = banco_isolado
    migrar()
    repos = [PostgresRepositorio(url_app) for _ in range(2)]
    buses = [KafkaEventBus(repo, "sem-rede", "teste") for repo in repos]
    apps = [create_app(bus, Relogio(), repo, Chaves({})) for bus, repo in zip(buses, repos)]
    for repo in repos:
        repo.abrir()

    def consumir(replica, evento):
        buses[replica].handlers[evento["eventType"]](evento)

    def concorrer(*tarefas):
        barreira = Barrier(len(tarefas))

        def iniciar(tarefa):
            barreira.wait(timeout=5)
            return tarefa()

        with ThreadPoolExecutor(max_workers=len(tarefas)) as executor:
            pendentes = [executor.submit(iniciar, tarefa) for tarefa in tarefas]
            return [pendente.result(timeout=10) for pendente in pendentes]

    try:
        fixture = Ambiente()
        solicitacao = fixture.solicitar(1)
        consumir(0, fixture.oferta(1))
        consumir(0, solicitacao)
        projecao = fixture.produto()
        repos[0].salvar_produto({**projecao["payload"], "timestamp": Relogio().now()})

        copias = [solicitacao] * 5 + [{**solicitacao, "eventId": str(uuid4())}]
        concorrer(*(lambda i=i, evento=evento: consumir(i % 2, evento) for i, evento in enumerate(copias)),
                  *(lambda app=app: reconciliar(app) for app in apps))
        with psycopg.connect(url_app) as conn:
            assert conn.execute("SELECT count(*) FROM pedidos.pedido").fetchone() == (1,)
            assert conn.execute("SELECT count(*) FROM pedidos.outbox WHERE topico = 'pedido_criado'").fetchone() == (1,)

        negociacao = "deserto-concorrente"
        pedido = {**solicitacao, "aggregateId": negociacao, "eventId": str(uuid4()),
                  "payload": {**solicitacao["payload"], "negociacaoId": negociacao}}
        deserto = fixture.enviar("negociacao_fechada", {"negociacaoId": negociacao, "tipo": "LEILAO",
                                 "status": "DESERTO", "compradorId": None, "produtoId": projecao["aggregateId"],
                                 "alocacoes": []})
        concorrer(lambda: consumir(0, pedido), lambda: consumir(1, deserto))
        with psycopg.connect(url_app) as conn:
            assert conn.execute("SELECT count(*) FROM pedidos.pedido WHERE negociacao_id = %s AND status = 'CRIADO'",
                                (negociacao,)).fetchone() == (0,)
            assert conn.execute("SELECT status FROM pedidos.negociacao_encerrada WHERE negociacao_id = %s",
                                (negociacao,)).fetchone() == ("DESERTO",)
    finally:
        for repo in repos:
            repo.fechar()


def test_falha_na_outbox_reverte_reserva_e_deixa_offset_para_reentrega(banco_isolado, monkeypatch):
    _, url_app = banco_isolado
    migrar()
    repo = PostgresRepositorio(url_app)
    bus = KafkaEventBus(repo, "sem-rede", "teste")
    create_app(bus, Relogio(), repo, Chaves({}))
    repo.abrir()
    try:
        fixture = Ambiente()
        for evento in (fixture.produto(), fixture.oferta(1), fixture.solicitar(1)):
            bus.handlers[evento["eventType"]](evento)
        with psycopg.connect(url_app) as conn:
            fixture.p[1], = conn.execute("SELECT pedido_id::text FROM pedidos.pedido").fetchone()
        reserva = fixture.reservar(1)
        mensagem = SimpleNamespace(topic=reserva["eventType"], partition=0, offset=5,
                                   key=reserva["aggregateId"].encode(), value=dumps(reserva).encode())
        gravar = repo.gravar_outbox

        def falhar_depois_do_insert(*args):
            gravar(*args)
            raise RepositorioIndisponivel("falha transitória injetada após inserir na outbox")

        confirmados = []

        async def confirmar(offsets):
            confirmados.extend(offsets.values())

        consumidor = SimpleNamespace(commit=confirmar)
        with monkeypatch.context() as patch:
            patch.setattr(repo, "gravar_outbox", falhar_depois_do_insert)
            assert asyncio.run(bus._tratar(None, consumidor, mensagem)) is False
        assert confirmados == []
        with psycopg.connect(url_app) as conn:
            assert conn.execute("SELECT reserva_situacao, versao FROM pedidos.pedido").fetchone() == ("PENDENTE", 1)
            assert conn.execute("SELECT count(*) FROM pedidos.outbox").fetchone() == (1,)
            assert conn.execute("SELECT count(*) FROM pedidos.processed_events WHERE event_id=%s",
                                (reserva["eventId"],)).fetchone() == (0,)
            assert conn.execute("SELECT count(*) FROM pedidos.pedido_historico").fetchone() == (1,)
        assert asyncio.run(bus._tratar(None, consumidor, mensagem)) is True
        assert confirmados == [6]
        with psycopg.connect(url_app) as conn:
            assert conn.execute("SELECT reserva_situacao, versao FROM pedidos.pedido").fetchone() == ("CONFIRMADA", 2)
            assert conn.execute("SELECT count(*) FROM pedidos.outbox").fetchone() == (2,)
    finally:
        repo.fechar()


def test_migracao_incremental_preserva_produtos_e_exige_revisao_atual(banco_isolado):
    ddl, app = banco_isolado
    migrar("0002")
    with psycopg.connect(ddl) as conn:
        conn.execute("INSERT INTO pedidos.produto VALUES ('preservado','Milho','TON','GRANEL',NULL,now())")
    repo = PostgresRepositorio(app)
    repo.abrir()
    try:
        assert repo.disponivel() is False
        migrar()
        assert repo.disponivel() is True
        assert repo.obter_produto("preservado")["nome"] == "Milho"
        with psycopg.connect(ddl) as conn:
            assert conn.execute("SELECT version_num FROM pedidos.alembic_version").fetchone()[0] == "0003"
    finally:
        repo.fechar()


def test_schema_legado_e_recusado_sem_apagar_dados(banco_isolado):
    ddl, app = banco_isolado
    with psycopg.connect(ddl) as conn:
        conn.execute("CREATE TABLE pedidos.alembic_version (version_num varchar(32) PRIMARY KEY)")
        conn.execute("INSERT INTO pedidos.alembic_version VALUES ('0001')")
        conn.execute("GRANT SELECT ON pedidos.alembic_version TO svc_pedidos")
        conn.execute("CREATE TABLE pedidos.pedido (id uuid PRIMARY KEY, registro text)")
        conn.execute("INSERT INTO pedidos.pedido VALUES (%s,'manter-historico')", (uuid4(),))
    with pytest.raises(RuntimeError, match="Schema.*incompat"):
        migrar()
    with psycopg.connect(ddl) as conn:
        assert conn.execute("SELECT registro FROM pedidos.pedido").fetchone()[0] == "manter-historico"
        assert conn.execute("SELECT version_num FROM pedidos.alembic_version").fetchone()[0] == "0001"


def test_upsert_nao_regride_produto_nem_sobrescreve_empate(banco_isolado):
    _, app = banco_isolado
    migrar()
    repo = PostgresRepositorio(app)
    repo.abrir()
    momento = datetime(2026, 11, 28, tzinfo=timezone.utc)
    produto = {"produtoId": "p", "nome": "atual", "unidade": "TON", "tipoTransporte": "GRANEL",
               "pesoUnitarioKg": None, "timestamp": momento}
    try:
        repo.salvar_produto(produto)
        repo.salvar_produto({**produto, "nome": "antigo", "timestamp": momento - timedelta(seconds=1)})
        repo.salvar_produto({**produto, "nome": "conflitante"})
        assert repo.obter_produto("p")["nome"] == "atual"
    finally:
        repo.fechar()


def test_leitura_para_aplicar_produto_serializa_duas_transacoes(banco_isolado):
    _, app = banco_isolado
    migrar()
    repo = PostgresRepositorio(app)
    repo.abrir()
    iniciou = Event()

    def concorrente():
        with repo.transacao():
            iniciou.set()
            return repo.obter_produto("novo", bloquear=True)

    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            with repo.transacao():
                assert repo.obter_produto("novo", bloquear=True) is None
                futura = executor.submit(concorrente)
                assert iniciou.wait(timeout=3)
                with pytest.raises(FutureTimeout):
                    futura.result(timeout=0.2)
                repo.salvar_produto({"produtoId": "novo", "nome": "Milho", "unidade": "TON",
                                     "tipoTransporte": "GRANEL", "pesoUnitarioKg": None,
                                     "timestamp": datetime.now(timezone.utc)})
            assert futura.result(timeout=3)["nome"] == "Milho"
    finally:
        repo.fechar()


def test_cursores_postgres_percorrem_pendencias_e_entregas_com_empates(banco_isolado):
    _, app = banco_isolado
    migrar()
    repo = PostgresRepositorio(app)
    repo.abrir()
    ambiente = Ambiente()
    ambiente.B()
    ambiente.solicitar(1)
    pedido = next(iter(ambiente.repo.pedidos.values()))
    momento = datetime(2026, 11, 28, tzinfo=timezone.utc)
    try:
        with repo.transacao():
            repo.inserir_pedido(pedido)
            for indice in range(105):
                repo.salvar_pendente({"negociacaoId": f"n-{indice:03d}", "fornecimentoId": "f", "causa": "OFERTA_AUSENTE",
                                      "payload": {"produtoId": "p", "quantidade": 5, "precoUnitario": 10},
                                      "eventId": str(uuid4()), "correlationId": "cursor", "recebidoEm": momento})
                repo.salvar_entrega_pendente({"pedidoId": pedido["pedidoId"], "entregaId": f"e-{indice:03d}",
                                              "transportadoraId": "t", "entregueEm": momento, "eventId": str(uuid4()),
                                              "correlationId": "cursor", "recebidoEm": momento})
        pendentes = repo.listar_pendentes(100)
        ultimo = pendentes[-1]
        cursor = (ultimo["recebidoEm"], ultimo["negociacaoId"], ultimo["fornecimentoId"])
        with repo.transacao():
            for item in pendentes:
                repo.remover_pendente(item["negociacaoId"], item["fornecimentoId"])
        assert [p["negociacaoId"] for p in repo.listar_pendentes(100, apos=cursor)] == [f"n-{i:03d}" for i in range(100, 105)]
        entregas = repo.listar_entregas_pendentes(None, 100)
        ultima = entregas[-1]
        cursor = (ultima["recebidoEm"], ultima["pedidoId"], ultima["entregaId"])
        assert [e["entregaId"] for e in repo.listar_entregas_pendentes(None, 100, apos=cursor)] == [f"e-{i:03d}" for i in range(100, 105)]
    finally:
        repo.fechar()
