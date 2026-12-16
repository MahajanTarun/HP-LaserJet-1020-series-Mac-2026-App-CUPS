"""record kiosk handoff claim

Revision ID: 0002_kiosk_claim
Revises: 0001_initial
Create Date: 2026-10-26

A kiosk session starts with a short handoff deadline.  When the customer's
phone opens the session, ``claimed_at`` records the handoff and the session
deadline is extended to the normal customer TTL.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002_kiosk_claim"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("sessions") as batch:
        batch.add_column(sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("sessions") as batch:
        batch.drop_column("claimed_at")
