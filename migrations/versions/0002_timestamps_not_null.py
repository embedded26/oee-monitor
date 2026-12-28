"""make server-set timestamps NOT NULL, as the models declare

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-28
"""
import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

COLUMNS = [
    ("findings", "created_at"),
    ("lines", "created_at"),
    ("machines", "created_at"),
    ("products", "created_at"),
    ("threshold_rules", "created_at"),
]


def _set_nullable(nullable: bool) -> None:
    for table, column in COLUMNS:
        # Batch mode rebuilds the table on SQLite, which cannot alter a column in place.
        with op.batch_alter_table(table) as batch:
            batch.alter_column(
                column, existing_type=sa.DateTime(timezone=True), nullable=nullable
            )


def upgrade() -> None:
    for table, column in COLUMNS:
        t = sa.table(table, sa.column(column))
        op.execute(t.update().where(t.c[column].is_(None)).values({column: sa.func.now()}))
    _set_nullable(False)


def downgrade() -> None:
    _set_nullable(True)
