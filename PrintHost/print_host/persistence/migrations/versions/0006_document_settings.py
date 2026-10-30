"""per-document print settings

Revision ID: 0006_document_settings
Revises: 0005_printer_supplies
Create Date: 2026-10-28

Adds an optional ``settings_json`` column to ``document_manifests`` so a single
uploaded document can override the session print settings.  The column stores
validated print settings only; it never holds document bytes, paths, filenames,
previews, or extracted text.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0006_document_settings"
down_revision = "0005_printer_supplies"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "document_manifests",
        sa.Column("settings_json", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("document_manifests", "settings_json")