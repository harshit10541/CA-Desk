"""Alembic environment. Run as the schema owner:

    DATABASE_ADMIN_URL=postgresql://owner@host/db DATABASE_APP_ROLE=cadesk_app alembic upgrade head
"""

import os

from alembic import context

from cadesk.db.schema import metadata
from cadesk.db.sql_repository import make_engine

url = os.environ.get("DATABASE_ADMIN_URL") or os.environ["DATABASE_URL"]
engine = make_engine(url)

with engine.connect() as connection:
    context.configure(connection=connection, target_metadata=metadata)
    with context.begin_transaction():
        context.run_migrations()
