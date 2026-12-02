"""Primeira instalação sobre estruturas legadas: nenhum dado pode ser descartado."""
import os
from io import StringIO
import time
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from tests.test_postgres_integracao import banco_isolado, migrar

pytestmark = pytest.mark.skipif(os.getenv("PEDIDOS_DEMO") != "1", reason="Requer PostgreSQL da demo")

LEGADAS = ("pedido_historico", "audit_log", "processed_events", "outbox", "idempotency_keys", "pedido",
           "produto_referencia", "fornecimento_referencia", "resultado_negociacao")


def test_geracao_offline_recusa_sql_que_contornaria_a_inspecao(monkeypatch):
    monkeypatch.setenv("MIGRATION_DATABASE_URL", "postgresql://ddl:teste@sem-rede/descartavel")
    saida = StringIO()
    with pytest.raises(RuntimeError, match="offline"):
        command.upgrade(Config("alembic.ini", output_buffer=saida), "0001", sql=True)
    assert "DROP TABLE" not in saida.getvalue()


def criar_legado(conn, tabelas=LEGADAS):
    for tabela in tabelas:
        conn.execute(sql.SQL("CREATE TABLE pedidos.{} (registro text)").format(sql.Identifier(tabela)))


@pytest.mark.parametrize("preenchida", LEGADAS)
def test_primeira_migracao_recusa_legado_com_dados_sem_apagar_outras_tabelas(banco_isolado, preenchida):
    ddl, _ = banco_isolado
    with psycopg.connect(ddl) as conn:
        criar_legado(conn)
        conn.execute(sql.SQL("INSERT INTO pedidos.{} VALUES ('preservar')").format(sql.Identifier(preenchida)))
    with pytest.raises(RuntimeError, match="legad.*dados"):
        migrar()
    with psycopg.connect(ddl) as conn:
        for tabela in LEGADAS:
            linhas = conn.execute(sql.SQL("SELECT registro FROM pedidos.{}").format(sql.Identifier(tabela))).fetchall()
            assert linhas == ([("preservar",)] if tabela == preenchida else [])
        assert conn.execute("SELECT to_regclass('pedidos.alembic_version')").fetchone()[0] is None


def test_primeira_migracao_aceita_todas_as_tabelas_legadas_vazias(banco_isolado):
    ddl, _ = banco_isolado
    with psycopg.connect(ddl) as conn:
        criar_legado(conn)
    migrar()
    with psycopg.connect(ddl) as conn:
        assert conn.execute("SELECT version_num FROM pedidos.alembic_version").fetchone()[0] == "0003"
        assert conn.execute("SELECT count(*) FROM pedidos.pedido").fetchone()[0] == 0
        assert conn.execute("SELECT to_regclass('pedidos.produto_referencia')").fetchone()[0] is None


def test_consulta_da_revisao_continua_disponivel_para_legado_com_dados(banco_isolado):
    ddl, _ = banco_isolado
    with psycopg.connect(ddl) as conn:
        criar_legado(conn, ("pedido",))
        conn.execute("INSERT INTO pedidos.pedido VALUES ('inspecao-do-operador')")
    command.current(Config("alembic.ini"))
    with psycopg.connect(ddl) as conn:
        assert conn.execute("SELECT registro FROM pedidos.pedido").fetchall() == [("inspecao-do-operador",)]
        assert conn.execute("SELECT to_regclass('pedidos.alembic_version')").fetchone()[0] is None


def test_insercao_concorrente_nao_e_apagada_pela_primeira_migracao(banco_isolado):
    ddl, _ = banco_isolado
    with psycopg.connect(ddl) as conn:
        criar_legado(conn, ("pedido",))
    with ThreadPoolExecutor(max_workers=1) as pool, psycopg.connect(ddl) as gravacao:
        gravacao.execute("INSERT INTO pedidos.pedido VALUES ('gravacao-concorrente')")
        futura = pool.submit(migrar)
        try:
            limite = time.monotonic() + 8
            with psycopg.connect(ddl, autocommit=True) as observador:
                while time.monotonic() < limite:
                    espera = observador.execute("""
                        SELECT query FROM pg_stat_activity
                        WHERE datname=current_database() AND pid<>pg_backend_pid()
                          AND wait_event_type='Lock'
                    """).fetchall()
                    if any("pedidos." in consulta for (consulta,) in espera):
                        break
                    if futura.done():
                        pytest.fail("Migração não aguardou a transação concorrente")
                    time.sleep(0.05)
                else:
                    pytest.fail("Migração não atingiu a espera pela tabela legada")
        finally:
            gravacao.commit()
        with pytest.raises(RuntimeError, match="legad.*dados"):
            futura.result(timeout=10)
    with psycopg.connect(ddl) as conn:
        assert conn.execute("SELECT registro FROM pedidos.pedido").fetchall() == [("gravacao-concorrente",)]


def test_sem_permissao_de_inspecao_interrompe_sem_descartar_dados(banco_isolado):
    ddl, _ = banco_isolado
    admin_url = make_conninfo(os.environ["TEST_DATABASE_ADMIN_URL"], dbname=conninfo_to_dict(ddl)["dbname"])
    with psycopg.connect(admin_url) as conn:
        criar_legado(conn, ("pedido",))
        conn.execute("INSERT INTO pedidos.pedido VALUES ('dados-do-outro-proprietario')")
    with pytest.raises(RuntimeError, match="inspecionar"):
        migrar()
    with psycopg.connect(admin_url) as conn:
        assert conn.execute("SELECT registro FROM pedidos.pedido").fetchall() == [("dados-do-outro-proprietario",)]


def test_rls_nao_esconde_dados_da_verificacao_de_legado(banco_isolado):
    ddl, _ = banco_isolado
    with psycopg.connect(ddl) as conn:
        criar_legado(conn, ("pedido",))
        conn.execute("INSERT INTO pedidos.pedido VALUES ('preservar-com-rls')")
        conn.execute("ALTER TABLE pedidos.pedido ENABLE ROW LEVEL SECURITY")
        conn.execute("ALTER TABLE pedidos.pedido FORCE ROW LEVEL SECURITY")
        assert conn.execute("SELECT count(*) FROM pedidos.pedido").fetchone()[0] == 0
    with pytest.raises(RuntimeError, match="inspecionar"):
        migrar()
    with psycopg.connect(ddl) as conn:
        conn.execute("ALTER TABLE pedidos.pedido DISABLE ROW LEVEL SECURITY")
        assert conn.execute("SELECT registro FROM pedidos.pedido").fetchall() == [("preservar-com-rls",)]
