from contextlib import contextmanager
from uuid import UUID

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from . import config

pool = ConnectionPool(
    config.DATABASE_URL, open=False, min_size=1, max_size=config.DB_POOL_SIZE, timeout=5,
    check=ConnectionPool.check_connection,  # survive a database restart
    kwargs={"row_factory": dict_row, "options": "-c search_path=app"},
)


@contextmanager
def tx(user_id: UUID | None = None):
    """One transaction. With user_id, row level security shows only that user's rows."""
    with pool.connection() as conn:
        if user_id:
            conn.execute("SELECT set_config('app.user_id', %s, true)", (str(user_id),))
        yield conn
