"""operator-maintained paper and cartridge tracking

Revision ID: 0005_printer_supplies
Revises: 0004_submission_job_index
Create Date: 2026-10-26

The ledger stores counters only: sheets added/used/remaining and page totals.
No document data is recorded here.  ``printer_usage_events`` is keyed by a
unique session so a duplicate completion poll cannot decrement twice.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0005_printer_supplies"
down_revision = "0004_submission_job_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "printer_supplies",
        sa.Column(
            "printer_id",
            sa.String(36),
            sa.ForeignKey("printers.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("sheets_capacity", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sheets_remaining", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sheets_added", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sheets_used", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("pages_printed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cartridge_state", sa.String(16), nullable=False, server_default="unknown"),
        sa.Column("cartridge_note", sa.String(255), nullable=True),
        sa.Column("last_refill_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("sheets_capacity >= 0", name="ck_supply_capacity_nonnegative"),
        sa.CheckConstraint("sheets_remaining >= 0", name="ck_supply_remaining_nonnegative"),
        sa.CheckConstraint("sheets_added >= 0", name="ck_supply_added_nonnegative"),
        sa.CheckConstraint("sheets_used >= 0", name="ck_supply_used_nonnegative"),
        sa.CheckConstraint("pages_printed >= 0", name="ck_supply_pages_nonnegative"),
    )

    op.create_table(
        "printer_usage_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "printer_id",
            sa.String(36),
            sa.ForeignKey("printers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "session_id",
            sa.String(36),
            sa.ForeignKey("sessions.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("pages", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sheets", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("pages >= 0", name="ck_usage_pages_nonnegative"),
        sa.CheckConstraint("sheets >= 0", name="ck_usage_sheets_nonnegative"),
    )
    op.create_index(
        "ix_usage_events_printer_created",
        "printer_usage_events",
        ["printer_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_usage_events_printer_created", table_name="printer_usage_events")
    op.drop_table("printer_usage_events")
    op.drop_table("printer_supplies")
