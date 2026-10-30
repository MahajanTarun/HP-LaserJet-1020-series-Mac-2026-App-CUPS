"""SQLAlchemy tables for the operational ledger.

This schema deliberately has no columns that could hold document bytes, paths,
filenames, previews, or extracted text.  See tests/test_privacy.py which fails
the build if a prohibited column name is introduced.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Printer(Base):
    __tablename__ = "printers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    queue_name: Mapped[str] = mapped_column(String(127), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(127), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    capabilities_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class PrinterSupply(Base):
    """Paper and cartridge tracking for one printer queue.

    These are operator-maintained counters, not document data.  A completed
    session decrements the remaining sheets using its billed page count.
    """

    __tablename__ = "printer_supplies"

    printer_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("printers.id", ondelete="CASCADE"), primary_key=True
    )
    sheets_capacity: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sheets_remaining: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sheets_added: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sheets_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pages_printed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cartridge_state: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown")
    cartridge_note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_refill_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    __table_args__ = (
        CheckConstraint("sheets_capacity >= 0", name="ck_supply_capacity_nonnegative"),
        CheckConstraint("sheets_remaining >= 0", name="ck_supply_remaining_nonnegative"),
        CheckConstraint("sheets_added >= 0", name="ck_supply_added_nonnegative"),
        CheckConstraint("sheets_used >= 0", name="ck_supply_used_nonnegative"),
        CheckConstraint("pages_printed >= 0", name="ck_supply_pages_nonnegative"),
    )


class PrinterUsageEvent(Base):
    """One physical-usage record per completed session (idempotency guard)."""

    __tablename__ = "printer_usage_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    printer_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("printers.id", ondelete="CASCADE"), nullable=False
    )
    session_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    pages: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sheets: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    __table_args__ = (
        Index("ix_usage_events_printer_created", "printer_id", "created_at"),
        CheckConstraint("pages >= 0", name="ck_usage_pages_nonnegative"),
        CheckConstraint("sheets >= 0", name="ck_usage_sheets_nonnegative"),
    )


class SessionRow(Base):
    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    public_token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    display_code: Mapped[str | None] = mapped_column(String(12), unique=True, nullable=True)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    entry_point: Mapped[str] = mapped_column(String(16), nullable=False, default="lan")
    printer_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("printers.id", ondelete="SET NULL"), nullable=True
    )
    capability_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    quote_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    amount_minor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    payment_deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    terminal_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    failure_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    __table_args__ = (
        Index("ix_sessions_state_deadline", "state", "payment_deadline"),
        Index("ix_sessions_updated_at", "updated_at"),
        CheckConstraint("amount_minor >= 0", name="ck_sessions_amount_nonnegative"),
        CheckConstraint("version >= 1", name="ck_sessions_version_positive"),
    )


class DocumentManifest(Base):
    __tablename__ = "document_manifests"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    session_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    mime_category: Mapped[str] = mapped_column(String(32), nullable=False)
    byte_count: Mapped[int] = mapped_column(Integer, nullable=False)
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Optional per-document print settings (JSON). NULL means "inherit the
    # session's print settings". Never holds document bytes/paths/filenames.
    settings_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    validation_state: Mapped[str] = mapped_column(String(16), nullable=False)
    processing_state: Mapped[str] = mapped_column(String(16), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    __table_args__ = (
        UniqueConstraint("session_id", "ordinal", name="uq_document_session_ordinal"),
        CheckConstraint("byte_count >= 0", name="ck_document_byte_count"),
        CheckConstraint("page_count IS NULL OR page_count >= 0", name="ck_document_page_count"),
    )


class PrintSettingsRow(Base):
    __tablename__ = "print_settings"

    session_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("sessions.id", ondelete="CASCADE"), primary_key=True
    )
    settings_json: Mapped[str] = mapped_column(Text, nullable=False)
    preset_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class PriceQuote(Base):
    __tablename__ = "price_quotes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    session_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    amount_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    items_json: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    __table_args__ = (
        UniqueConstraint("session_id", "version", name="uq_quote_session_version"),
        CheckConstraint("amount_minor >= 0", name="ck_quote_amount_nonnegative"),
    )


class PaymentOrder(Base):
    __tablename__ = "payment_orders"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    session_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_reference: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    amount_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    state: Mapped[str] = mapped_column(String(24), nullable=False)
    deadline_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    quote_version: Mapped[int] = mapped_column(Integer, nullable=False)
    presentation_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    __table_args__ = (
        Index("ix_payment_orders_session", "session_id"),
        CheckConstraint("amount_minor >= 0", name="ck_payment_amount_nonnegative"),
    )


class PaymentEvent(Base):
    __tablename__ = "payment_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    payment_order_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("payment_orders.id", ondelete="CASCADE"), nullable=False
    )
    provider_event_ref: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    verification_state: Mapped[str] = mapped_column(String(16), nullable=False)
    outcome: Mapped[str] = mapped_column(String(16), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    __table_args__ = (Index("ix_payment_events_order", "payment_order_id"),)


class PrintSubmission(Base):
    __tablename__ = "print_submissions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    session_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False
    )
    document_ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    cups_job_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    job_title: Mapped[str] = mapped_column(String(64), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    __table_args__ = (
        Index("ix_print_submissions_session", "session_id"),
        CheckConstraint("attempt_count >= 0", name="ck_submission_attempts"),
    )


class WorkerLease(Base):
    __tablename__ = "worker_leases"

    task_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(36), nullable=False)
    lease_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    session_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("sessions.id", ondelete="SET NULL"), nullable=True
    )
    actor_type: Mapped[str] = mapped_column(String(24), nullable=False)
    actor_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    metadata_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    __table_args__ = (Index("ix_audit_session_created", "session_id", "created_at"),)


class Operator(Base):
    __tablename__ = "operators"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(24), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AppSetting(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value_json: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
