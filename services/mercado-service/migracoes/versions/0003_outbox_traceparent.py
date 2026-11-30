"""`traceparent` (W3C) do registro da outbox, enviado no cabeçalho Kafka (§5.1; RNF-32 do kit)."""
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE mercado.outbox ADD COLUMN IF NOT EXISTS traceparent varchar(128)")


def downgrade():
    op.execute("ALTER TABLE mercado.outbox DROP COLUMN IF EXISTS traceparent")
