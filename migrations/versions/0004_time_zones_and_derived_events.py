"""time zone per line, marked derived events, 64-bit sample ids

On PostgreSQL this rewrites signal_samples and locks it meanwhile.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-29
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def _set_sample_id(name: str) -> None:
    # SQLite integers are 64-bit already.
    if op.get_bind().dialect.name == "postgresql":
        op.execute(f"ALTER TABLE signal_samples ALTER COLUMN id TYPE {name}")
        op.execute(f"ALTER SEQUENCE signal_samples_id_seq AS {name}")


def upgrade() -> None:
    op.add_column(
        "lines", sa.Column("timezone", sa.String(64), nullable=False, server_default="UTC")
    )
    op.add_column("lines", sa.Column("samples_since", sa.DateTime(timezone=True)))
    for table in ("state_events", "count_events"):
        op.add_column(
            table, sa.Column("derived", sa.Boolean, nullable=False, server_default=sa.false())
        )
    op.execute("UPDATE state_events SET derived = true WHERE note = 'derived from PLC signals'")
    # Count events have no note. Of a machine with signals, they were derived.
    op.execute(
        "UPDATE count_events SET derived = true WHERE machine_id IN "
        "(SELECT id FROM machines WHERE projected_until IS NOT NULL)"
    )
    _set_sample_id("bigint")


def downgrade() -> None:
    _set_sample_id("integer")
    for table in ("count_events", "state_events"):
        with op.batch_alter_table(table) as batch:
            batch.drop_column("derived")
    with op.batch_alter_table("lines") as batch:
        batch.drop_column("samples_since")
        batch.drop_column("timezone")
