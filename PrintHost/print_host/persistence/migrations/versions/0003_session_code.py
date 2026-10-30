"""add a short human-friendly session code

Revision ID: 0003_session_code
Revises: 0002_kiosk_claim
Create Date: 2026-10-26

Existing sessions keep a NULL code and fall back to an ID prefix on screen.
New sessions receive a unique ``PH-XXXX`` code used on the customer page and
the appliance display.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003_session_code"
down_revision = "0002_kiosk_claim"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("sessions") as batch:
        batch.add_column(sa.Column("display_code", sa.String(12), nullable=True))
        batch.create_index("ux_sessions_display_code", ["display_code"], unique=True)


def downgrade() -> None:
    with op.batch_alter_table("sessions") as batch:
        batch.drop_index("ux_sessions_display_code")
        batch.drop_column("display_code")
