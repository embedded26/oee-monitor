"""raw signals, shared conditions and the place of a machine in the material flow

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-28
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("machines") as batch:
        batch.add_column(sa.Column("position", sa.Integer))
        batch.add_column(sa.Column("buffer_after", sa.Integer, nullable=False, server_default="0"))
        batch.add_column(sa.Column("travel_s", sa.Float, nullable=False, server_default="0"))
        batch.add_column(sa.Column("projected_until", sa.DateTime(timezone=True)))
    op.create_table(
        "line_conditions",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "line_id", sa.Integer, sa.ForeignKey("lines.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("signal", sa.String(64), nullable=False),
        sa.Column("low", sa.Float),
        sa.Column("high", sa.Float),
        sa.Column("affects", sa.JSON, nullable=False),
        sa.Column("fault_codes", sa.JSON, nullable=False),
        sa.UniqueConstraint("line_id", "signal", name="uq_condition_line_signal"),
    )
    op.create_table(
        "signal_samples",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "line_id", sa.Integer, sa.ForeignKey("lines.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("signal", sa.String(128), nullable=False),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("value", sa.Float, nullable=False),
        sa.UniqueConstraint("line_id", "signal", "ts", name="uq_sample_signal_ts"),
    )


def downgrade() -> None:
    op.drop_table("signal_samples")
    op.drop_table("line_conditions")
    with op.batch_alter_table("machines") as batch:
        for column in ("projected_until", "travel_s", "buffer_after", "position"):
            batch.drop_column(column)
