"""Regressões de migração e concorrência com PostgreSQL real da demo."""
import os
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from datetime import datetime, timedelta, timezone
from threading import Event
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg import sql
from psycopg.conninfo import make_conninfo

from app.adaptadores.postgres import PostgresRepositorio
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


def test_migracao_incremental_preserva_produtos_e_exige_revisao_atual(banco_isolado):
    ddl, app = banco_isolado
    migrar("0001")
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
            assert conn.execute("SELECT version_num FROM pedidos.alembic_version").fetchone()[0] == "0002"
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
