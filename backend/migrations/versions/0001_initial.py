"""initial schema, roles' privileges and row level security"""
from pathlib import Path

from alembic import op

revision = "0001"
down_revision = None


def upgrade() -> None:
    # Raw DBAPI cursor: the SQL file holds several statements and literal % signs.
    with op.get_bind().connection.cursor() as cur:
        cur.execute(Path(__file__).with_suffix(".sql").read_text())


def downgrade() -> None:
    raise NotImplementedError("Dropping the schema destroys data. Restore a backup instead (docs/DEPLOYMENT.md).")
