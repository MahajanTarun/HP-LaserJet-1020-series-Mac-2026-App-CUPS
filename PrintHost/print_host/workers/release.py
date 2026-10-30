"""Controlled CUPS release worker.

Only this module may call ``PrinterGateway.submit``.  The worker processes only
sessions that are durably ``QUEUED`` with a verified payment, records each CUPS
job ID immediately, and reconciles by opaque title before retrying an ambiguous
submission.
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ..config import AppConfig
from ..domain.enums import (
    ActorType,
    AuditAction,
    PaymentOutcome,
    PaymentState,
    SessionState,
    SubmissionState,
)
from ..domain.errors import CupsError, DomainError, InvalidTransition, SpoolError
from ..domain.state_machine import SessionEvent
from ..domain.ids import uuid7
from ..logging import get_logger
from ..persistence.database import get_setting, normalize_datetime
from ..persistence.orm import (
    DocumentManifest,
    PaymentEvent,
    PaymentOrder,
    PrintSubmission,
    Printer,
    SessionRow,
    utcnow,
)
from ..services.audit_service import AuditService
from ..services.cups_gateway import PrinterGateway
from ..services.session_service import SessionService
from ..services.spool import EphemeralSpool

logger = get_logger(__name__)


def opaque_job_title(session_id: str, ordinal: int) -> str:
    short = session_id.replace("-", "")[:10]
    return f"ph-{short}-{ordinal}"


class ReleaseWorker:
    name = "release"

    def __init__(
        self,
        *,
        config: AppConfig,
        session_factory: sessionmaker[Session],
        sessions: SessionService,
        gateway: PrinterGateway,
        spool: EphemeralSpool,
        audit: AuditService,
        interval_seconds: float = 1.0,
    ) -> None:
        self.config = config
        self.session_factory = session_factory
        self.sessions = sessions
        self.gateway = gateway
        self.spool = spool
        self.audit = audit
        self.interval_seconds = interval_seconds

    def run_once(self) -> None:
        with self.session_factory() as db:
            if get_setting(db, "release_paused"):
                return
            rows = list(
                db.scalars(
                    select(SessionRow)
                    .where(SessionRow.state == SessionState.QUEUED.value)
                    .order_by(SessionRow.updated_at)
                    .limit(5)
                )
            )
            session_ids = [row.id for row in rows]
        for session_id in session_ids:
            self.process_session(session_id)

    def process_session(self, session_id: str) -> None:
        with self.session_factory() as db:
            row = db.get(SessionRow, session_id)
            if row is None:
                return
            with self.sessions.lock_for(session_id):
                try:
                    self._process_locked(db, session_id)
                except (DomainError, SpoolError, CupsError) as exc:
                    db.rollback()
                    logger.warning(
                        "Release failed with a domain error.",
                        extra={"error_code": getattr(exc, "code", "release_failed")},
                    )
                    self._reload_and_hold(session_id, getattr(exc, "code", "release_failed"))
                except Exception:
                    db.rollback()
                    logger.exception("Release worker failed unexpectedly.")
                    self._reload_and_hold(session_id, "release_internal_error")

    def _process_locked(self, db: Session, session_id: str) -> None:
        row = db.get(SessionRow, session_id)
        if row is None or SessionState(row.state) != SessionState.QUEUED:
            return
        if get_setting(db, "release_paused"):
            return
        if row.printer_id is None:
            self._hold(db, row, "printer_unconfigured")
            return
        printer = db.get(Printer, row.printer_id)
        if printer is None or not printer.enabled:
            self._hold(db, row, "printer_disabled")
            return
        try:
            queue = self.gateway.queue_info(printer.queue_name)
        except CupsError:
            # Leave the session queued for a bounded retry; the UI shows CUPS
            # unavailable rather than claiming the job is printing.
            logger.warning("CUPS unavailable while releasing a paid session.")
            return
        if not queue.enabled or not queue.accepting:
            logger.info("Printer queue is paused; paid session remains queued.")
            return

        order = db.scalar(
            select(PaymentOrder)
            .where(PaymentOrder.session_id == row.id)
            .order_by(PaymentOrder.created_at.desc())
            .limit(1)
        )
        if order is None or order.state != PaymentState.PAID.value:
            self._hold(db, row, "payment_not_verified")
            return
        verified = db.scalar(
            select(PaymentEvent).where(
                PaymentEvent.payment_order_id == order.id,
                PaymentEvent.outcome == PaymentOutcome.SUCCESS.value,
                PaymentEvent.verification_state == "VERIFIED",
            )
        )
        if verified is None:
            self._hold(db, row, "payment_not_verified")
            return

        manifests = list(
            db.scalars(
                select(DocumentManifest)
                .where(
                    DocumentManifest.session_id == row.id,
                    DocumentManifest.validation_state == "ACCEPTED",
                )
                .order_by(DocumentManifest.ordinal)
            )
        )
        if not manifests:
            self._hold(db, row, "documents_missing")
            return

        if not self.spool.has_active(row.id):
            self._reconcile_without_spool(db, row, manifests)
            return

        now = utcnow()

        for manifest in manifests:
            ordinal = int(manifest.ordinal)
            title = opaque_job_title(row.id, ordinal)
            submission = db.scalar(
                select(PrintSubmission).where(
                    PrintSubmission.session_id == row.id,
                    PrintSubmission.document_ordinal == ordinal,
                )
            )
            if submission is not None and submission.cups_job_id:
                continue
            if submission is not None and submission.state in {
                SubmissionState.FAILED.value,
                SubmissionState.RECONCILED.value,
            }:
                self._hold(db, row, submission.error_code or "submission_failed")
                return
            next_attempt = normalize_datetime(submission.next_attempt_at) if submission else None
            if next_attempt is not None and now < next_attempt:
                return

            # Never re-submit blindly after an ambiguous timeout or restart.
            existing_job = None
            if submission is not None and submission.cups_job_id:
                existing_job = submission.cups_job_id
            if not existing_job:
                existing_job = self.gateway.find_job_by_title(title)
            if existing_job:
                self._record_job_id(db, row, ordinal, title, existing_job, submission)
                continue

            if submission is None:
                submission = PrintSubmission(
                    id=uuid7(),
                    session_id=row.id,
                    document_ordinal=ordinal,
                    cups_job_id=None,
                    state=SubmissionState.PENDING.value,
                    attempt_count=0,
                    idempotency_key=f"{row.id}:doc:{ordinal}",
                    job_title=title,
                )
                db.add(submission)
            submission.attempt_count = int(submission.attempt_count) + 1
            submission.state = SubmissionState.PENDING.value
            submission.error_code = None
            submission.next_attempt_at = None
            submission.updated_at = now
            db.commit()

            try:
                path = self.spool.path_for(row.id, ordinal)
                job_settings = self.sessions.get_document_settings(db, manifest, row)
                job_id = self.gateway.submit(
                    queue=printer.queue_name,
                    path=path,
                    settings=job_settings,
                    title=title,
                )
            except SpoolError:
                self._hold(db, row, "spool_missing")
                return
            except CupsError as exc:
                if exc.code == "cups_timeout":
                    found = self.gateway.find_job_by_title(title)
                    if found:
                        self._record_job_id(db, row, ordinal, title, found, submission)
                        continue
                submission.error_code = exc.code
                submission.updated_at = utcnow()
                if submission.attempt_count >= self.config.printing.max_release_attempts:
                    self._hold(db, row, exc.code or "submission_failed")
                    return
                submission.next_attempt_at = utcnow() + timedelta(
                    seconds=min(2 ** int(submission.attempt_count), 30)
                )
                db.commit()
                return

            self._record_job_id(db, row, ordinal, title, job_id, submission)

        # Every document now has a durable CUPS job ID.
        db.refresh(row)
        if SessionState(row.state) == SessionState.QUEUED:
            self.sessions.transition(
                db,
                row,
                SessionEvent.RELEASE_ACCEPTED,
                actor_type=ActorType.SYSTEM,
                metadata={"document_count": len(manifests)},
            )
            self.audit.record(
                db,
                action=AuditAction.RELEASE_SUBMITTED,
                actor_type=ActorType.SYSTEM,
                session_id=row.id,
                metadata={"document_count": len(manifests)},
            )
            db.commit()

    def _record_job_id(
        self,
        db: Session,
        row: SessionRow,
        ordinal: int,
        title: str,
        job_id: str,
        submission: PrintSubmission | None,
    ) -> None:
        if submission is None:
            submission = db.scalar(
                select(PrintSubmission).where(
                    PrintSubmission.session_id == row.id,
                    PrintSubmission.document_ordinal == ordinal,
                )
            )
        if submission is None:
            submission = PrintSubmission(
                id=uuid7(),
                session_id=row.id,
                document_ordinal=ordinal,
                cups_job_id=job_id,
                state=SubmissionState.SUBMITTED.value,
                attempt_count=1,
                idempotency_key=f"{row.id}:doc:{ordinal}",
                job_title=title,
            )
            db.add(submission)
        else:
            submission.cups_job_id = job_id
            submission.state = SubmissionState.SUBMITTED.value
            submission.error_code = None
            submission.next_attempt_at = None
            submission.updated_at = utcnow()
        self.audit.record(
            db,
            action=AuditAction.RELEASE_SUBMITTED,
            actor_type=ActorType.SYSTEM,
            session_id=row.id,
            metadata={"ordinal": ordinal, "attempt_count": int(submission.attempt_count)},
        )
        db.commit()

    def _reconcile_without_spool(
        self,
        db: Session,
        row: SessionRow,
        manifests: list[DocumentManifest],
    ) -> None:
        missing: list[int] = []
        for manifest in manifests:
            ordinal = int(manifest.ordinal)
            title = opaque_job_title(row.id, ordinal)
            submission = db.scalar(
                select(PrintSubmission).where(
                    PrintSubmission.session_id == row.id,
                    PrintSubmission.document_ordinal == ordinal,
                )
            )
            if submission is not None and submission.cups_job_id:
                continue
            found = self.gateway.find_job_by_title(title)
            if found:
                self._record_job_id(db, row, ordinal, title, found, submission)
                continue
            missing.append(ordinal)
        if missing:
            self._hold(db, row, "spool_missing")
            return
        db.refresh(row)
        if SessionState(row.state) == SessionState.QUEUED:
            self.sessions.transition(
                db,
                row,
                SessionEvent.RELEASE_ACCEPTED,
                actor_type=ActorType.SYSTEM,
                metadata={"reconciled": True},
            )
            db.commit()

    def _reload_and_hold(self, session_id: str, code: str) -> None:
        with self.session_factory() as db:
            row = db.get(SessionRow, session_id)
            if row is None:
                return
            with self.sessions.lock_for(session_id):
                self._hold(db, row, code)

    def _hold(self, db: Session, row: SessionRow, code: str) -> None:
        state = SessionState(row.state)
        if state in {SessionState.COMPLETED, SessionState.CANCELLED, SessionState.EXPIRED, SessionState.RECONCILED}:
            return
        try:
            if state in {SessionState.QUEUED, SessionState.SUBMITTED, SessionState.PRINTING}:
                self.sessions.transition(
                    db,
                    row,
                    SessionEvent.TERMINAL_ERROR,
                    actor_type=ActorType.SYSTEM,
                    metadata={"reason": code},
                    failure_code=code,
                )
            if SessionState(row.state) != SessionState.OPERATOR_HOLD:
                self.sessions.transition(
                    db,
                    row,
                    SessionEvent.OPERATOR_HOLD,
                    actor_type=ActorType.SYSTEM,
                    metadata={"reason": code},
                    failure_code=code,
                )
        except InvalidTransition:
            row.failure_code = code
            row.updated_at = utcnow()
        self.audit.record(
            db,
            action=AuditAction.OPERATOR_HOLD,
            actor_type=ActorType.SYSTEM,
            session_id=row.id,
            metadata={"reason": code},
        )
        db.commit()
        self.spool.delete_session(row.id)
