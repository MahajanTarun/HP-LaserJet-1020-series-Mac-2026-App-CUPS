"""Session lifecycle: tokens, documents, settings, quotes, status, cancellation."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, BinaryIO, Iterator

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from ..config import AppConfig
from ..domain.enums import (
    ActorType,
    AuditAction,
    CapabilityMode,
    DocumentCategory,
    EntryPoint,
    PaymentState,
    ProcessingState,
    SessionState,
    ValidationState,
)
from ..domain.errors import (
    CapabilityError,
    DomainError,
    DocumentLimitExceeded,
    DocumentNotFound,
    QuoteUnavailable,
    SessionExpired,
    SessionNotFound,
    SettingsInvalid,
    UploadRejected,
)
from ..domain.customer_messages import customer_notice
from ..domain.ids import uuid7
from ..domain.pricing import (
    PrintSettings,
    QuoteSnapshot,
    calculate_quote,
    format_minor,
    parse_page_range,
)
from ..domain.state_machine import (
    SessionEvent,
    is_terminal,
    spool_must_be_deleted,
    target_state,
)
from ..logging import get_logger
from ..persistence.database import normalize_datetime
from ..persistence.orm import (
    DocumentManifest,
    PaymentOrder,
    PriceQuote,
    PrintSettingsRow,
    PrintSubmission,
    Printer,
    SessionRow,
)
from .audit_service import AuditService
from .capabilities import CapabilityService, formats_for_mode
from .clock import Clock
from .conversion import ConversionService
from .cups_gateway import PrinterGateway
from .document_inspection import inspect_document
from .pricing_service import PricingService
from .qr_service import QrService
from .spool import EphemeralSpool

logger = get_logger(__name__)

_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{20,200}$")
_CODE_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"

_FAILURE_MESSAGES = {
    "cups_unavailable": "The printer is not available. The job is held for staff.",
    "cups_timeout": "The printer did not respond in time. The job is held for staff.",
    "cups_submit_failed": "The printer rejected the job. Staff have been notified.",
    "cups_missing_job_id": "The printer did not return a job reference. Staff have been notified.",
    "cups_status_unavailable": "The printer status could not be read. Staff have been notified.",
    "printer_offline": "The printer is offline. The job is held for staff.",
    "printer_disabled": "The printer is paused. The job is held for staff.",
    "printer_fault": "The printer reported a hardware fault. Staff have been notified.",
    "queue_disabled": "The printer queue is paused. The job is held for staff.",
    "queue_unavailable": "The printer queue is unavailable. Staff have been notified.",
    "submission_failed": "The job could not be prepared for printing. Staff have been notified.",
    "submission_incomplete": "The print job records are incomplete. Staff have been notified.",
    "spool_missing": "The print file was no longer available. Staff have been notified.",
    "spool_expired": "The print file exceeded its safe retention time. Staff have been notified.",
    "spool_max_age": "The print file exceeded its safe retention time. Staff have been notified.",
    "job_canceled": "The printer job was cancelled. Staff have been notified.",
    "print_status_unknown": "The printer status could not be confirmed. Staff have been notified.",
    "print_failed": "The print job did not complete. Staff have been notified.",
    "payment_review": "This payment needs a manual check. No print job was released.",
    "payment_amount_mismatch": "The paid amount did not match the quote. This needs a manual check.",
    "payment_not_verified": "The payment could not be verified. No print job was released.",
    "payment_reference_invalid": "The payment reference was not valid. No print job was released.",
    "payment_qr_missing": "The payment QR could not be created. Start a new session or ask staff.",
}


def utc(value: datetime | None) -> datetime | None:
    return normalize_datetime(value)


class SessionService:
    def __init__(
        self,
        *,
        config: AppConfig,
        session_factory: sessionmaker[Session],
        spool: EphemeralSpool,
        gateway: PrinterGateway,
        capabilities: CapabilityService,
        conversion: ConversionService,
        qr: QrService,
        audit: AuditService,
        pricing: PricingService,
        clock: Clock | None = None,
    ) -> None:
        self.config = config
        self.session_factory = session_factory
        self.spool = spool
        self.gateway = gateway
        self.capabilities = capabilities
        self.conversion = conversion
        self.qr = qr
        self.audit = audit
        self.pricing = pricing
        self.clock = clock or Clock()
        self._locks: dict[str, threading.RLock] = {}
        self._locks_guard = threading.Lock()

    # -- token helpers ---------------------------------------------------
    def token_hash(self, token: str) -> str:
        return hmac.new(
            self.config.security.token_secret.encode("utf-8"),
            token.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

    def _new_token(self) -> str:
        return secrets.token_urlsafe(self.config.security.session_token_bytes)

    @staticmethod
    def _new_code_attempt() -> str:
        return "PH-" + "".join(secrets.choice(_CODE_ALPHABET) for _ in range(4))

    def _new_display_code(self, db: Session) -> str:
        for _ in range(32):
            code = self._new_code_attempt()
            if db.scalar(select(SessionRow.id).where(SessionRow.display_code == code)) is None:
                return code
        raise RuntimeError("Unable to allocate a session code.")

    @contextmanager
    def lock_for(self, session_id: str) -> Iterator[None]:
        with self._locks_guard:
            lock = self._locks.setdefault(session_id, threading.RLock())
        with lock:
            yield

    # -- transition helper ----------------------------------------------
    def transition(
        self,
        db: Session,
        row: SessionRow,
        event: str,
        *,
        actor_type: ActorType | str = ActorType.SYSTEM,
        actor_id: str | None = None,
        correlation_id: str | None = None,
        metadata: dict[str, Any] | None = None,
        failure_code: str | None = None,
    ) -> SessionState:
        previous = SessionState(row.state)
        target = target_state(previous, event)
        now = self.clock.now()
        row.state = target.value
        row.version = int(row.version) + 1
        row.updated_at = now
        if failure_code is not None:
            row.failure_code = failure_code
        if target in {SessionState.COMPLETED, SessionState.CANCELLED, SessionState.EXPIRED, SessionState.PAYMENT_FAILED, SessionState.RECONCILED}:
            row.terminal_at = now
        audit_metadata = {"from_state": previous.value, "to_state": target.value}
        if metadata:
            audit_metadata.update(metadata)
        self.audit.record(
            db,
            action=AuditAction.SESSION_STATE,
            actor_type=actor_type,
            actor_id=actor_id,
            session_id=row.id,
            correlation_id=correlation_id,
            metadata=audit_metadata,
        )
        return target

    def _delete_spool_after_commit(self, row: SessionRow) -> None:
        if spool_must_be_deleted(row.state):
            self.spool.delete_session(row.id)

    def _raise_if_expired(self, db: Session, row: SessionRow) -> None:
        state = SessionState(row.state)
        if state not in {SessionState.DRAFT, SessionState.QUOTED}:
            return
        expires_at = utc(row.expires_at)
        if expires_at is not None and self.clock.now() >= expires_at:
            self.expire_if_due(db, row, reason="operation_after_deadline")
            raise SessionExpired("This session has expired.")

    # -- lookup ----------------------------------------------------------
    def find_by_token(self, db: Session, token: str) -> SessionRow | None:
        if not token or not _TOKEN_RE.fullmatch(token):
            return None
        digest = self.token_hash(token)
        return db.scalar(select(SessionRow).where(SessionRow.public_token_hash == digest))

    def require_by_token(self, db: Session, token: str) -> SessionRow:
        row = self.find_by_token(db, token)
        if row is None:
            # Generic response prevents session enumeration.
            raise SessionNotFound("Session not found.")
        return row

    def printer_for(self, db: Session, row: SessionRow) -> Printer | None:
        if row.printer_id:
            return db.get(Printer, row.printer_id)
        return None

    def capabilities_for_session(self, db: Session, row: SessionRow):
        printer = self.printer_for(db, row)
        if printer is None:
            raise CapabilityError("No printer is configured for this session.", code="printer_unconfigured")
        try:
            return self.gateway.capabilities(printer.queue_name)
        except Exception as exc:
            raise CapabilityError("Printer capabilities are unavailable.", code="capabilities_unavailable") from exc

    # -- create ----------------------------------------------------------
    def create_session(
        self,
        *,
        entry_point: EntryPoint | str = EntryPoint.LAN,
        printer_id: str | None = None,
        correlation_id: str | None = None,
    ) -> tuple[SessionRow, str]:
        profile = self.capabilities.current
        if not profile.allow_new_intake:
            raise CapabilityError(
                "This printer host cannot accept new print jobs right now. Try again shortly.",
                code="host_degraded",
            )
        entry = EntryPoint(str(entry_point))
        now = self.clock.now()
        with self.session_factory() as db:
            printer = None
            if printer_id:
                printer = db.get(Printer, printer_id) or db.scalar(
                    select(Printer).where(Printer.queue_name == printer_id)
                )
                if printer is None or not printer.enabled:
                    raise CapabilityError("That printer is not available.", code="printer_unavailable")
            else:
                printer = db.scalar(
                    select(Printer).where(Printer.queue_name == self.config.printing.default_queue)
                )
                if printer is None:
                    raise CapabilityError("No printer is configured.", code="printer_unconfigured")
            if printer.queue_name not in self.config.printing.eligible_queues:
                raise CapabilityError("That printer is not eligible.", code="printer_unavailable")
            try:
                queue = self.gateway.queue_info(printer.queue_name)
            except Exception as exc:
                raise CapabilityError(
                    "The printer is not reachable right now. Ask staff for help.",
                    code="printer_unavailable",
                ) from exc
            if not queue.available:
                raise CapabilityError(
                    "The printer is not available right now. Ask staff for help.",
                    code="printer_unavailable",
                    details={"reason": queue.unavailable_reason, "state": queue.state},
                )

            token = self._new_token()
            session_id = uuid7()
            ttl = (
                self.config.session.kiosk_handoff_seconds
                if entry == EntryPoint.KIOSK
                else self.config.session.ttl_seconds
            )
            row = SessionRow(
                id=session_id,
                public_token_hash=self.token_hash(token),
                display_code=self._new_display_code(db),
                state=SessionState.DRAFT.value,
                entry_point=entry.value,
                printer_id=printer.id,
                capability_mode=profile.mode.value,
                quote_version=0,
                amount_minor=0,
                currency=self.config.pricing.currency,
                expires_at=now + timedelta(seconds=ttl),
                version=1,
            )
            db.add(row)
            db.flush()
            self.spool.create_session(session_id)
            self.audit.record(
                db,
                action=AuditAction.SESSION_CREATED,
                actor_type=ActorType.CUSTOMER,
                session_id=session_id,
                correlation_id=correlation_id,
                metadata={
                    "entry_point": entry.value,
                    "capability_mode": profile.mode.value,
                    "printer_queue": printer.queue_name,
                },
            )
            try:
                db.commit()
            except Exception:
                db.rollback()
                self.spool.delete_session(session_id)
                raise
            db.refresh(row)
            return row, token

    # -- kiosk handoff ---------------------------------------------------
    def claim_session(
        self,
        *,
        token: str,
        correlation_id: str | None = None,
    ) -> SessionRow:
        """Record that the customer's device opened a kiosk handoff session.

        The kiosk display creates a session with a short handoff deadline.  The
        customer page calls this once so an active checkout gets the normal
        session TTL.  The operation is idempotent and never changes the state.
        """
        with self.session_factory() as db:
            row = self.require_by_token(db, token)
            with self.lock_for(row.id):
                row = db.get(SessionRow, row.id)
                assert row is not None
                if row.claimed_at is None:
                    now = self.clock.now()
                    row.claimed_at = now
                    if (
                        SessionState(row.state) in {SessionState.DRAFT, SessionState.QUOTED}
                        and row.entry_point == EntryPoint.KIOSK.value
                    ):
                        extended = now + timedelta(seconds=self.config.session.ttl_seconds)
                        current = utc(row.expires_at)
                        if current is None or current < extended:
                            row.expires_at = extended
                    self.audit.record(
                        db,
                        action=AuditAction.SESSION_CLAIMED,
                        actor_type=ActorType.CUSTOMER,
                        session_id=row.id,
                        correlation_id=correlation_id,
                        metadata={"entry_point": row.entry_point},
                    )
                    db.commit()
                    db.refresh(row)
                return row

    # -- documents -------------------------------------------------------
    def add_document(
        self,
        *,
        token: str,
        stream: BinaryIO,
        correlation_id: str | None = None,
    ) -> DocumentManifest:
        with self.session_factory() as db:
            row = self.require_by_token(db, token)
            with self.lock_for(row.id):
                row = db.get(SessionRow, row.id)
                assert row is not None
                if SessionState(row.state) != SessionState.DRAFT:
                    raise DomainError(
                        "Documents are locked once payment has started.",
                        code="session_locked",
                        details={"state": row.state},
                    )
                self._raise_if_expired(db, row)
                row = db.get(SessionRow, row.id)
                assert row is not None
                if row.entry_point == EntryPoint.KIOSK.value:
                    # A kiosk handoff becomes a normal checkout as soon as the
                    # first document arrives, even if the page could not claim.
                    extended = self.clock.now() + timedelta(seconds=self.config.session.ttl_seconds)
                    current = utc(row.expires_at)
                    if current is None or current < extended:
                        row.expires_at = extended
                manifests = list(
                    db.scalars(
                        select(DocumentManifest)
                        .where(DocumentManifest.session_id == row.id)
                        .order_by(DocumentManifest.ordinal)
                    )
                )
                if len(manifests) >= self.config.limits.max_files_per_session:
                    raise DocumentLimitExceeded(
                        f"A session can contain at most {self.config.limits.max_files_per_session} documents.",
                        code="too_many_documents",
                    )
                existing_total = sum(int(item.byte_count) for item in manifests)
                ordinal = (max((int(item.ordinal) for item in manifests), default=0)) + 1
                profile = self.capabilities.current
                saved = False
                try:
                    byte_count, _path = self.spool.save_upload(
                        row.id,
                        ordinal,
                        stream,
                        max_bytes=self.config.limits.max_file_bytes,
                    )
                    saved = True
                    if existing_total + byte_count > self.config.limits.max_total_bytes:
                        raise DocumentLimitExceeded(
                            "The session upload limit has been reached.",
                            code="session_upload_limit",
                        )
                    inspection = inspect_document(
                        self.spool.path_for(row.id, ordinal),
                        mode=CapabilityMode(row.capability_mode),
                        max_image_bytes=self.config.capabilities.lean_max_image_bytes,
                        converter_available=profile.office_conversion,
                    )
                    if inspection.validation_state == ValidationState.REJECTED:
                        raise UploadRejected(inspection.public_message, code=inspection.error_code or "upload_rejected")
                    if inspection.needs_conversion:
                        record = self.spool.get(row.id)
                        if record is None:
                            raise UploadRejected("The document workspace expired.", code="spool_missing")
                        converted = self.conversion.convert_to_pdf(
                            self.spool.path_for(row.id, ordinal),
                            record.path / "convert",
                        )
                        self.spool.replace_with(row.id, ordinal, converted, "pdf")
                        inspection = inspect_document(
                            self.spool.path_for(row.id, ordinal),
                            mode=CapabilityMode.ENHANCED,
                            max_image_bytes=self.config.capabilities.lean_max_image_bytes,
                            converter_available=True,
                        )
                        if inspection.validation_state == ValidationState.REJECTED:
                            raise UploadRejected(
                                inspection.public_message,
                                code=inspection.error_code or "conversion_failed",
                            )
                    else:
                        self.spool.finalize_name(row.id, ordinal, inspection.extension)
                    if inspection.page_count > self.config.limits.max_pages_per_session:
                        raise UploadRejected(
                            f"A document can contain at most {self.config.limits.max_pages_per_session} pages.",
                            code="page_limit_exceeded",
                        )
                    manifest = DocumentManifest(
                        id=uuid7(),
                        session_id=row.id,
                        ordinal=ordinal,
                        mime_category=(inspection.category or DocumentCategory.PDF).value,
                        byte_count=byte_count,
                        page_count=inspection.page_count,
                        validation_state=ValidationState.ACCEPTED.value,
                        processing_state=ProcessingState.READY.value,
                    )
                    db.add(manifest)
                    self.transition(
                        db,
                        row,
                        SessionEvent.DOCUMENT_ACCEPTED,
                        actor_type=ActorType.CUSTOMER,
                        correlation_id=correlation_id,
                        metadata={"ordinal": ordinal, "page_count": inspection.page_count},
                    )
                    self.audit.record(
                        db,
                        action=AuditAction.DOCUMENT_ACCEPTED,
                        actor_type=ActorType.CUSTOMER,
                        session_id=row.id,
                        correlation_id=correlation_id,
                        metadata={
                            "ordinal": ordinal,
                            "page_count": inspection.page_count,
                            "byte_count": byte_count,
                            "mime_category": manifest.mime_category,
                        },
                    )
                    db.commit()
                    db.refresh(manifest)
                    return manifest
                except Exception:
                    db.rollback()
                    if saved:
                        self.spool.remove_document(row.id, ordinal)
                    raise

    def remove_document(
        self,
        *,
        token: str,
        ordinal: int,
        correlation_id: str | None = None,
    ) -> None:
        with self.session_factory() as db:
            row = self.require_by_token(db, token)
            with self.lock_for(row.id):
                row = db.get(SessionRow, row.id)
                assert row is not None
                if SessionState(row.state) != SessionState.DRAFT:
                    raise DomainError("Documents are locked once payment has started.", code="session_locked")
                self._raise_if_expired(db, row)
                row = db.get(SessionRow, row.id)
                assert row is not None
                manifest = db.scalar(
                    select(DocumentManifest).where(
                        DocumentManifest.session_id == row.id,
                        DocumentManifest.ordinal == ordinal,
                    )
                )
                if manifest is None:
                    raise DocumentNotFound("Document not found.")
                db.delete(manifest)
                self.spool.remove_document(row.id, ordinal)
                self.transition(
                    db,
                    row,
                    SessionEvent.DOCUMENT_REMOVED,
                    actor_type=ActorType.CUSTOMER,
                    correlation_id=correlation_id,
                    metadata={"ordinal": ordinal},
                )
                self.audit.record(
                    db,
                    action=AuditAction.DOCUMENT_REMOVED,
                    actor_type=ActorType.CUSTOMER,
                    session_id=row.id,
                    correlation_id=correlation_id,
                    metadata={"ordinal": ordinal},
                )
                db.commit()

    # -- settings --------------------------------------------------------
    def get_settings(self, db: Session, row: SessionRow) -> PrintSettings:
        stored = db.get(PrintSettingsRow, row.id)
        if stored is None:
            return PrintSettings()
        try:
            raw = json.loads(stored.settings_json)
            caps = self.capabilities_for_session(db, row)
            return PrintSettings.from_dict(
                raw,
                capabilities=caps,
                max_copies=self.config.limits.max_copies,
            )
        except (json.JSONDecodeError, DomainError):
            return PrintSettings()

    def save_settings(
        self,
        *,
        token: str,
        raw_settings: dict[str, Any],
        correlation_id: str | None = None,
    ) -> PrintSettings:
        with self.session_factory() as db:
            row = self.require_by_token(db, token)
            with self.lock_for(row.id):
                row = db.get(SessionRow, row.id)
                assert row is not None
                state = SessionState(row.state)
                if state not in {SessionState.DRAFT, SessionState.QUOTED}:
                    raise DomainError(
                        "Settings are locked once payment has started.",
                        code="session_locked",
                        details={"state": row.state},
                    )
                self._raise_if_expired(db, row)
                row = db.get(SessionRow, row.id)
                assert row is not None
                caps = self.capabilities_for_session(db, row)
                settings = PrintSettings.from_dict(
                    raw_settings,
                    capabilities=caps,
                    max_copies=self.config.limits.max_copies,
                )
                stored = db.get(PrintSettingsRow, row.id)
                payload = json.dumps(settings.to_dict(), separators=(",", ":"), sort_keys=True)
                if stored is None:
                    db.add(
                        PrintSettingsRow(
                            session_id=row.id,
                            settings_json=payload,
                            preset_id=settings.preset,
                        )
                    )
                else:
                    stored.settings_json = payload
                    stored.preset_id = settings.preset
                if state == SessionState.QUOTED:
                    row.amount_minor = 0
                self.transition(
                    db,
                    row,
                    SessionEvent.SETTINGS_UPDATED,
                    actor_type=ActorType.CUSTOMER,
                    correlation_id=correlation_id,
                    metadata={"media": settings.media, "color": settings.color, "copies": settings.copies},
                )
                self.audit.record(
                    db,
                    action=AuditAction.SETTINGS_UPDATED,
                    actor_type=ActorType.CUSTOMER,
                    session_id=row.id,
                    correlation_id=correlation_id,
                    metadata={"media": settings.media, "color": settings.color, "copies": settings.copies},
                )
                db.commit()
                return settings

    # -- per-document settings -------------------------------------------
    def get_document_settings(
        self,
        db: Session,
        manifest: DocumentManifest,
        row: SessionRow,
    ) -> PrintSettings:
        """Effective settings for one document: its own override or the session default."""
        if manifest.settings_json:
            try:
                raw = json.loads(manifest.settings_json)
                caps = self.capabilities_for_session(db, row)
                return PrintSettings.from_dict(
                    raw,
                    capabilities=caps,
                    max_copies=self.config.limits.max_copies,
                )
            except (json.JSONDecodeError, DomainError):
                pass
        return self.get_settings(db, row)

    def save_document_settings(
        self,
        *,
        token: str,
        ordinal: int,
        raw_settings: dict[str, Any],
        correlation_id: str | None = None,
    ) -> PrintSettings:
        with self.session_factory() as db:
            row = self.require_by_token(db, token)
            with self.lock_for(row.id):
                row = db.get(SessionRow, row.id)
                assert row is not None
                state = SessionState(row.state)
                if state not in {SessionState.DRAFT, SessionState.QUOTED}:
                    raise DomainError(
                        "Settings are locked once payment has started.",
                        code="session_locked",
                        details={"state": row.state},
                    )
                self._raise_if_expired(db, row)
                row = db.get(SessionRow, row.id)
                assert row is not None
                manifest = db.scalar(
                    select(DocumentManifest).where(
                        DocumentManifest.session_id == row.id,
                        DocumentManifest.ordinal == ordinal,
                    )
                )
                if manifest is None:
                    raise DocumentNotFound("Document not found.")
                caps = self.capabilities_for_session(db, row)
                settings = PrintSettings.from_dict(
                    raw_settings,
                    capabilities=caps,
                    max_copies=self.config.limits.max_copies,
                )
                manifest.settings_json = json.dumps(
                    settings.to_dict(), separators=(",", ":"), sort_keys=True
                )
                if state == SessionState.QUOTED:
                    row.amount_minor = 0
                self.transition(
                    db,
                    row,
                    SessionEvent.SETTINGS_UPDATED,
                    actor_type=ActorType.CUSTOMER,
                    correlation_id=correlation_id,
                    metadata={"ordinal": ordinal, "media": settings.media, "color": settings.color, "copies": settings.copies},
                )
                self.audit.record(
                    db,
                    action=AuditAction.SETTINGS_UPDATED,
                    actor_type=ActorType.CUSTOMER,
                    session_id=row.id,
                    correlation_id=correlation_id,
                    metadata={"ordinal": ordinal, "media": settings.media, "color": settings.color, "copies": settings.copies},
                )
                db.commit()
                return settings

    def clear_document_settings(
        self,
        *,
        token: str,
        ordinal: int,
        correlation_id: str | None = None,
    ) -> PrintSettings:
        with self.session_factory() as db:
            row = self.require_by_token(db, token)
            with self.lock_for(row.id):
                row = db.get(SessionRow, row.id)
                assert row is not None
                state = SessionState(row.state)
                if state not in {SessionState.DRAFT, SessionState.QUOTED}:
                    raise DomainError("Settings are locked once payment has started.", code="session_locked", details={"state": row.state})
                self._raise_if_expired(db, row)
                row = db.get(SessionRow, row.id)
                assert row is not None
                manifest = db.scalar(
                    select(DocumentManifest).where(
                        DocumentManifest.session_id == row.id,
                        DocumentManifest.ordinal == ordinal,
                    )
                )
                if manifest is None:
                    raise DocumentNotFound("Document not found.")
                manifest.settings_json = None
                if state == SessionState.QUOTED:
                    row.amount_minor = 0
                db.commit()
                return self.get_settings(db, row)

    # -- quote -----------------------------------------------------------
    def create_quote(
        self,
        *,
        token: str,
        correlation_id: str | None = None,
    ) -> tuple[PriceQuote, QuoteSnapshot]:
        with self.session_factory() as db:
            row = self.require_by_token(db, token)
            with self.lock_for(row.id):
                row = db.get(SessionRow, row.id)
                assert row is not None
                state = SessionState(row.state)
                if state not in {SessionState.DRAFT, SessionState.QUOTED}:
                    raise DomainError("This session can no longer be quoted.", code="session_locked")
                self._raise_if_expired(db, row)
                row = db.get(SessionRow, row.id)
                assert row is not None
                manifests = list(
                    db.scalars(
                        select(DocumentManifest)
                        .where(DocumentManifest.session_id == row.id)
                        .order_by(DocumentManifest.ordinal)
                    )
                )
                if not manifests:
                    raise QuoteUnavailable("Add at least one document first.", code="documents_missing")
                for manifest in manifests:
                    if (
                        manifest.validation_state != ValidationState.ACCEPTED.value
                        or manifest.processing_state != ProcessingState.READY.value
                        or manifest.page_count is None
                    ):
                        raise QuoteUnavailable(
                            "One or more documents are still being prepared.",
                            code="documents_processing",
                        )
                session_settings = self.get_settings(db, row)
                doc_settings_map: dict[int, PrintSettings] = {}
                selected_total = 0
                for manifest in manifests:
                    document_settings = self.get_document_settings(db, manifest, row)
                    doc_settings_map[int(manifest.ordinal)] = document_settings
                    selected_total += len(
                        parse_page_range(document_settings.page_range, int(manifest.page_count or 0))
                    )
                if selected_total == 0:
                    raise SettingsInvalid("The selected page range matches no pages.")
                if selected_total > self.config.limits.max_pages_per_session:
                    raise SettingsInvalid(
                        f"Select at most {self.config.limits.max_pages_per_session} pages per copy."
                    )
                pricing = self.pricing.for_db(db)
                snapshot = calculate_quote(
                    [(int(item.ordinal), int(item.page_count or 0)) for item in manifests],
                    session_settings,
                    document_settings=doc_settings_map,
                    currency=pricing.currency,
                    per_page_bw_minor=pricing.per_page_bw_minor,
                    per_page_color_minor=pricing.per_page_color_minor,
                    service_fee_minor=pricing.service_fee_minor,
                    tax_basis_points=pricing.tax_basis_points,
                    rounding_minor=pricing.rounding_minor,
                )
                version = int(row.quote_version) + 1
                now = self.clock.now()
                expires_at = min(
                    now + timedelta(seconds=self.config.session.quote_ttl_seconds),
                    utc(row.expires_at) or now,
                )
                quote = PriceQuote(
                    id=uuid7(),
                    session_id=row.id,
                    version=version,
                    currency=snapshot.currency,
                    amount_minor=snapshot.total_minor,
                    items_json=json.dumps(snapshot.to_dict(), separators=(",", ":"), sort_keys=True),
                    expires_at=expires_at,
                )
                db.add(quote)
                row.quote_version = version
                row.amount_minor = snapshot.total_minor
                row.currency = snapshot.currency
                row.payment_deadline = None
                self.transition(
                    db,
                    row,
                    SessionEvent.QUOTE_CREATED,
                    actor_type=ActorType.CUSTOMER,
                    correlation_id=correlation_id,
                    metadata={
                        "quote_version": version,
                        "amount_minor": snapshot.total_minor,
                        "billing_pages": snapshot.billing_pages,
                    },
                )
                self.audit.record(
                    db,
                    action=AuditAction.QUOTE_CREATED,
                    actor_type=ActorType.CUSTOMER,
                    session_id=row.id,
                    correlation_id=correlation_id,
                    metadata={
                        "quote_version": version,
                        "amount_minor": snapshot.total_minor,
                        "billing_pages": snapshot.billing_pages,
                        "currency": snapshot.currency,
                    },
                )
                db.commit()
                db.refresh(quote)
                return quote, snapshot

    def invalidate_pending_orders(
        self,
        db: Session,
        session_id: str,
        *,
        new_state: PaymentState = PaymentState.INVALIDATED,
        correlation_id: str | None = None,
    ) -> int:
        orders = list(
            db.scalars(
                select(PaymentOrder).where(
                    PaymentOrder.session_id == session_id,
                    PaymentOrder.state == PaymentState.PENDING.value,
                )
            )
        )
        now = self.clock.now()
        for order in orders:
            order.state = new_state.value
            order.updated_at = now
        return len(orders)

    # -- expiry / cancel -------------------------------------------------
    def _deadline_for(self, row: SessionRow) -> datetime | None:
        if SessionState(row.state) == SessionState.AWAITING_PAYMENT:
            return utc(row.payment_deadline)
        if SessionState(row.state) in {SessionState.DRAFT, SessionState.QUOTED}:
            return utc(row.expires_at)
        return None

    def expire_if_due(
        self,
        db: Session,
        row: SessionRow,
        *,
        correlation_id: str | None = None,
        reason: str = "deadline",
    ) -> bool:
        with self.lock_for(row.id):
            row = db.get(SessionRow, row.id)
            if row is None:
                return False
            state = SessionState(row.state)
            if state not in {SessionState.DRAFT, SessionState.QUOTED, SessionState.AWAITING_PAYMENT}:
                return False
            deadline = self._deadline_for(row)
            now = self.clock.now()
            if deadline is None or now < deadline:
                return False
            self.invalidate_pending_orders(
                db,
                row.id,
                new_state=PaymentState.EXPIRED,
                correlation_id=correlation_id,
            )
            self.transition(
                db,
                row,
                SessionEvent.EXPIRE,
                actor_type=ActorType.SYSTEM,
                correlation_id=correlation_id,
                metadata={"reason": reason},
            )
            self.audit.record(
                db,
                action=AuditAction.SESSION_EXPIRED,
                actor_type=ActorType.SYSTEM,
                session_id=row.id,
                correlation_id=correlation_id,
                metadata={"reason": reason},
            )
            db.commit()
            self.spool.delete_session(row.id)
            return True

    def expire_due_sessions(self, *, limit: int = 50, correlation_id: str | None = None) -> int:
        now = self.clock.now()
        count = 0
        with self.session_factory() as db:
            candidates = list(
                db.scalars(
                    select(SessionRow)
                    .where(
                        SessionRow.state.in_(
                            [
                                SessionState.DRAFT.value,
                                SessionState.QUOTED.value,
                                SessionState.AWAITING_PAYMENT.value,
                            ]
                        )
                    )
                    .order_by(SessionRow.updated_at)
                    .limit(limit)
                )
            )
            for candidate in candidates:
                deadline = self._deadline_for(candidate)
                if deadline is not None and deadline <= now:
                    if self.expire_if_due(db, candidate, correlation_id=correlation_id):
                        count += 1
        return count

    def cancel_session(
        self,
        *,
        token: str,
        correlation_id: str | None = None,
    ) -> SessionRow:
        with self.session_factory() as db:
            row = self.require_by_token(db, token)
            with self.lock_for(row.id):
                row = db.get(SessionRow, row.id)
                assert row is not None
                self.invalidate_pending_orders(db, row.id, correlation_id=correlation_id)
                self.transition(
                    db,
                    row,
                    SessionEvent.CANCEL,
                    actor_type=ActorType.CUSTOMER,
                    correlation_id=correlation_id,
                    metadata={"reason": "customer_cancelled"},
                )
                self.audit.record(
                    db,
                    action=AuditAction.SESSION_CANCELLED,
                    actor_type=ActorType.CUSTOMER,
                    session_id=row.id,
                    correlation_id=correlation_id,
                    metadata={"reason": "customer_cancelled"},
                )
                db.commit()
                self.spool.delete_session(row.id)
                db.refresh(row)
                return row

    # -- status ----------------------------------------------------------
    def status_payload(self, db: Session, row: SessionRow) -> dict[str, Any]:
        row = db.get(SessionRow, row.id)
        assert row is not None
        now = self.clock.now()
        if SessionState(row.state) in {
            SessionState.DRAFT,
            SessionState.QUOTED,
            SessionState.AWAITING_PAYMENT,
        }:
            self.expire_if_due(db, row, reason="status_check")
            row = db.get(SessionRow, row.id)
            assert row is not None

        state = SessionState(row.state)
        manifests = list(
            db.scalars(
                select(DocumentManifest)
                .where(DocumentManifest.session_id == row.id)
                .order_by(DocumentManifest.ordinal)
            )
        )
        settings = self.get_settings(db, row)
        printer = self.printer_for(db, row)
        quote = db.scalar(
            select(PriceQuote)
            .where(PriceQuote.session_id == row.id)
            .order_by(PriceQuote.version.desc())
            .limit(1)
        )
        order = db.scalar(
            select(PaymentOrder)
            .where(PaymentOrder.session_id == row.id)
            .order_by(PaymentOrder.created_at.desc())
            .limit(1)
        )
        submissions = list(
            db.scalars(select(PrintSubmission).where(PrintSubmission.session_id == row.id))
        )
        progress = {
            "total": len(submissions),
            "submitted": sum(1 for item in submissions if item.state == "SUBMITTED"),
            "printing": sum(1 for item in submissions if item.state == "PRINTING"),
            "completed": sum(1 for item in submissions if item.state == "COMPLETED"),
            "failed": sum(1 for item in submissions if item.state in {"FAILED", "UNKNOWN"}),
        }
        deadline = self._deadline_for(row)
        remaining = max(int((deadline - now).total_seconds()), 0) if deadline else None

        payment_payload = None
        if order is not None:
            order_deadline = normalize_datetime(order.deadline_at)
            is_order_expired = order_deadline is not None and now >= order_deadline
            order_state = (
                PaymentState.EXPIRED.value
                if (is_order_expired and order.state == PaymentState.PENDING.value)
                else order.state
            )
            payment_payload = {
                "provider": order.provider,
                "state": order_state,
                "deadlineAt": _iso(utc(order.deadline_at)),
                "testMode": order.provider == "mock",
            }
            if (
                state == SessionState.AWAITING_PAYMENT
                and order.state == PaymentState.PENDING.value
                and not is_order_expired
            ):
                try:
                    presentation = json.loads(order.presentation_json)
                except json.JSONDecodeError:
                    presentation = {}
                payment_payload.update(
                    {
                        "qrContent": presentation.get("qrContent"),
                        "qrImageDataUrl": presentation.get("qrImageDataUrl"),
                        "url": presentation.get("url"),
                        "instructions": presentation.get("instructions"),
                    }
                )
        failure = None
        if row.failure_code:
            failure = {
                "code": row.failure_code,
                "message": _FAILURE_MESSAGES.get(
                    row.failure_code,
                    "This session needs attention. An operator has been notified.",
                ),
            }

        quote_payload = None
        if quote is not None:
            try:
                items = json.loads(quote.items_json)
            except json.JSONDecodeError:
                items = {}
            quote_payload = {
                "version": quote.version,
                "currency": quote.currency,
                "totalMinor": quote.amount_minor,
                "displayTotal": format_minor(quote.amount_minor, quote.currency),
                "lines": items.get("lines", []),
                "billingPages": items.get("billing_pages", 0),
                "selectedPages": items.get("selected_pages_per_copy", 0),
                "copies": items.get("copies", 1),
                "expiresAt": _iso(utc(quote.expires_at)),
            }

        allowed_formats = list(formats_for_mode(row.capability_mode))
        paid = row.paid_at is not None
        return {
            "state": row.state,
            "code": row.display_code or row.id[:8],
            "serverNow": _iso(now),
            "expiresAt": _iso(deadline) if deadline else _iso(utc(row.expires_at)),
            "secondsRemaining": remaining,
            "capabilityMode": row.capability_mode,
            "allowedFormats": allowed_formats,
            "entryPoint": row.entry_point,
            "claimed": row.claimed_at is not None,
            "printer": {"name": printer.display_name if printer else None, "id": printer.id if printer else None},
            "documents": [
                {
                    "ordinal": item.ordinal,
                    "mimeCategory": item.mime_category,
                    "byteCount": item.byte_count,
                    "pageCount": item.page_count,
                    "validationState": item.validation_state,
                    "processingState": item.processing_state,
                    "errorCode": item.error_code,
                    "printSettings": self.get_document_settings(db, item, row).summary(),
                    "hasCustomSettings": bool(item.settings_json),
                }
                for item in manifests
            ],
            "documentCount": len(manifests),
            "pageCount": sum(int(item.page_count or 0) for item in manifests),
            "printSettings": settings.summary(),
            "quote": quote_payload,
            "payment": payment_payload,
            "printProgress": progress,
            "failure": failure,
            "paid": paid,
            "customerNotice": customer_notice(
                state,
                amount_minor=row.amount_minor,
                currency=row.currency,
                paid=paid,
                failure_code=row.failure_code,
            ),
            "canCancel": state in {SessionState.DRAFT, SessionState.QUOTED, SessionState.AWAITING_PAYMENT},
        }

    def get_status(self, token: str) -> dict[str, Any]:
        with self.session_factory() as db:
            row = self.require_by_token(db, token)
            return self.status_payload(db, row)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None
