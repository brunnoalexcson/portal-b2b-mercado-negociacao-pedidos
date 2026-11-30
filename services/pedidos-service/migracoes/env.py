import os

from alembic import context
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

# Mesmas tabelas que a revisão publicada 0001 remove. Não alterar essa revisão
# para proteger instalações novas: a inspeção ocorre antes de qualquer DDL dela.
LEGADAS = ("pedido_historico", "audit_log", "processed_events", "outbox", "idempotency_keys", "pedido",
           "produto_referencia", "fornecimento_referencia", "resultado_negociacao")


def verificar_primeira_instalacao(connection):
    existentes = set(inspect(connection).get_table_names(schema="pedidos"))
    legadas = sorted(existentes.intersection(LEGADAS))
    try:
        # Evita interpretar como vazia uma tabela com linhas ocultas por RLS.
        connection.execute(text("SET LOCAL row_security=off"))
        # Mantém a inspeção e o DROP da 0001 na mesma transação, sem uma janela
        # em que uma gravação concorrente possa entrar após conferir a tabela.
        for tabela in legadas:
            connection.execute(text(f'LOCK TABLE pedidos."{tabela}" IN ACCESS EXCLUSIVE MODE'))
        preenchidas = [tabela for tabela in legadas if connection.execute(
            text(f'SELECT 1 FROM pedidos."{tabela}" LIMIT 1')).first() is not None]
    except SQLAlchemyError as exc:
        raise RuntimeError(
            "Não foi possível inspecionar as tabelas legadas com segurança. Dados preservados. "
            "Combine com Banco/Infra a inspeção pelo proprietário e a conversão antes de migrar."
        ) from exc
    if preenchidas:
        raise RuntimeError(
            "Instalação inicial recusada: tabelas legadas contêm dados: " + ", ".join(preenchidas) + ". "
            "Dados preservados. Combine a conversão com Banco/Infra antes de executar a primeira migração."
        )

url = make_url(os.environ["MIGRATION_DATABASE_URL"]).set(drivername="postgresql+psycopg")
options = {"version_table_schema": "pedidos"}
if context.is_offline_mode():
    raise RuntimeError(
        "Migração offline recusada: não é possível inspecionar dados legados antes do DDL. "
        "Execute alembic upgrade com conexão ao banco para preservar a verificação de segurança."
    )
else:
    with create_engine(url).connect() as connection:
        context.configure(connection=connection, **options)
        with context.begin_transaction():
            # app1 e app2 sobem juntas e as duas migram ao iniciar: a trava serializa, e a segunda já encontra a versão nova.
            connection.execute(text("SELECT pg_advisory_xact_lock(hashtext('pedidos-migracao'))"))
            migracao = context.get_context()
            if not migracao.opts.get("dont_mutate", False) and migracao.get_current_revision() is None:
                verificar_primeira_instalacao(connection)
            context.run_migrations()
