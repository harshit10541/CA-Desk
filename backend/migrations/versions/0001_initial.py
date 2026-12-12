"""Initial schema: every domain table, then RLS and triggers on Postgres.

Revision ID: 0001
"""

import os

from alembic import op

from cadesk.db.schema import install_postgres_extras, metadata

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    metadata.create_all(bind)
    if bind.dialect.name == "postgresql":
        install_postgres_extras(bind, os.environ.get("DATABASE_APP_ROLE"))


def downgrade() -> None:
    metadata.drop_all(op.get_bind())
