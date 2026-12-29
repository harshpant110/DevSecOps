import os

from alembic import context
from sqlalchemy import create_engine, text

engine = create_engine(os.environ["MIGRATION_DATABASE_URL"].replace("postgresql://", "postgresql+psycopg://", 1))
with engine.connect() as conn:
    # Objects belong to app_owner, so SECURITY DEFINER functions never run as a superuser.
    conn.execute(text("SET ROLE app_owner"))
    conn.execute(text("SET search_path = app"))
    conn.commit()
    context.configure(connection=conn, version_table_schema="app")
    with context.begin_transaction():
        context.run_migrations()
