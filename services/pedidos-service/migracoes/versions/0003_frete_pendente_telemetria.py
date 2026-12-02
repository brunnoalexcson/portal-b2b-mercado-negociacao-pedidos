"""Guarda eventos de frete fora de ordem e o contexto de tracing da outbox."""
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE pedidos.evento_frete_pendente (
            pedido_id uuid NOT NULL REFERENCES pedidos.pedido (pedido_id),
            event_id uuid NOT NULL,
            topico text NOT NULL CHECK (topico IN (
                'solicitacao_frete_criada', 'frete_selecionado', 'frete_indisponivel'
            )),
            correlation_id text NOT NULL,
            timestamp timestamptz NOT NULL,
            payload jsonb NOT NULL,
            PRIMARY KEY (pedido_id, event_id)
        )
    """)
    op.execute("GRANT SELECT, INSERT, DELETE ON pedidos.evento_frete_pendente TO svc_pedidos")
    op.execute("ALTER TABLE pedidos.outbox ADD COLUMN traceparent text")


def downgrade():
    op.execute("ALTER TABLE pedidos.outbox DROP COLUMN traceparent")
    op.execute("DROP TABLE pedidos.evento_frete_pendente")
