"""allow CUPS job identifiers to be reused after queue history is purged

Revision ID: 0004_submission_job_index
Revises: 0003_session_code
Create Date: 2026-10-26

CUPS job numbers are only unique within a queue's retained history; a host that
purges CUPS history can reuse an old number.  The ledger must still record every
job, so ``print_submissions.cups_job_id`` must not be globally unique.  The
idempotency key remains unique.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0004_submission_job_index"
down_revision = "0003_session_code"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "print_submissions_new",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "session_id",
            sa.String(36),
            sa.ForeignKey("sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("document_ordinal", sa.Integer(), nullable=False),
        sa.Column("cups_job_id", sa.String(128), nullable=True),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(128), unique=True, nullable=False),
        sa.Column("job_title", sa.String(64), nullable=False),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("attempt_count >= 0", name="ck_submission_attempts"),
    )
    op.execute(
        """
        INSERT INTO print_submissions_new
            (id, session_id, document_ordinal, cups_job_id, state, attempt_count,
             idempotency_key, job_title, error_code, next_attempt_at, created_at, updated_at)
        SELECT id, session_id, document_ordinal, cups_job_id, state, attempt_count,
               idempotency_key, job_title, error_code, next_attempt_at, created_at, updated_at
        FROM print_submissions
        """
    )
    op.drop_table("print_submissions")
    op.rename_table("print_submissions_new", "print_submissions")
    op.create_index(
        "ix_print_submissions_session",
        "print_submissions",
        ["session_id"],
    )


def downgrade() -> None:
    # A downgrade can fail if two retained CUPS job numbers collide; that is the
    # exact condition this migration exists to allow. Rebuilding the old unique
    # table is intentionally not automated.
    raise NotImplementedError("The submission job-index migration is not reversible.")
