"""Maps CUPS job status to customer-visible session states."""

from __future__ import annotations

import threading

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ..config import AppConfig
from ..domain.enums import ActorType, AuditAction, SessionState, SubmissionState
from ..domain.errors import CupsError
from ..domain.state_machine import SessionEvent
from ..logging import get_logger
from ..persistence.orm import PrintSubmission, SessionRow, utcnow
from ..services.audit_service import AuditService
from ..services.cups_gateway import PrinterGateway
from ..services.session_service import SessionService
from ..services.spool import EphemeralSpool
from ..services.supply_service import SupplyService

logger = get_logger(__name__)


class PrintStatusWorker:
    name = "print_status"

    def __init__(
        self,
        *,
        config: AppConfig,
        session_factory: sessionmaker[Session],
        sessions: SessionService,
        gateway: PrinterGateway,
        spool: EphemeralSpool,
        audit: AuditService,
        supplies: SupplyService | None = None,
        interval_seconds: float = 3.0,
    ) -> None:
        self.config = config
        self.session_factory = session_factory
        self.sessions = sessions
        self.gateway = gateway
        self.spool = spool
        self.audit = audit
        self.supplies = supplies
        self.interval_seconds = interval_seconds
        self._unknown_counts: dict[str, int] = {}
        self._cups_errors: dict[str, int] = {}
        self._lock = threading.Lock()

    def run_once(self) -> None:
        with self.session_factory() as db:
            rows = list(
                db.scalars(
                    select(SessionRow).where(
                        SessionRow.state.in_(
                            [SessionState.SUBMITTED.value, SessionState.PRINTING.value]
                        )
                    )
                )
            )
            ids = [row.id for row in rows]
        for session_id in ids:
            self.process_session(session_id)

    def process_session(self, session_id: str) -> None:
        with self.session_factory() as db:
            row = db.get(SessionRow, session_id)
            if row is None:
                return
            with self.sessions.lock_for(session_id):
                self._process_locked(db, session_id)

    def _process_locked(self, db: Session, session_id: str) -> None:
        row = db.get(SessionRow, session_id)
        if row is None or SessionState(row.state) not in {
            SessionState.SUBMITTED,
            SessionState.PRINTING,
        }:
            return
        submissions = list(
            db.scalars(
                select(PrintSubmission)
                .where(PrintSubmission.session_id == row.id)
                .order_by(PrintSubmission.document_ordinal)
            )
        )
        if not submissions or any(not item.cups_job_id for item in submissions):
            self._hold(db, row, "submission_incomplete")
            return
        statuses: dict[str, str] = {}
        try:
            for submission in submissions:
                status = self.gateway.job_status(str(submission.cups_job_id))
                statuses[submission.id] = status.state
        except CupsError:
            with self._lock:
                count = self._cups_errors.get(row.id, 0) + 1
                self._cups_errors[row.id] = count
            logger.warning("CUPS status check failed for an active session.")
            if count >= 6:
                self._hold(db, row, "cups_status_unavailable")
            return
        with self._lock:
            self._cups_errors.pop(row.id, None)

        if any(state in {"canceled"} for state in statuses.values()):
            for submission in submissions:
                if statuses.get(submission.id) == "canceled":
                    submission.state = SubmissionState.FAILED.value
                    submission.error_code = "job_canceled"
                    submission.updated_at = utcnow()
            self._hold(db, row, "job_canceled")
            return

        if any(state == "held" for state in statuses.values()):
            # A held CUPS job is not a terminal failure.  Keep the session in
            # printing and let the operator decide.
            if SessionState(row.state) == SessionState.SUBMITTED:
                self.sessions.transition(
                    db,
                    row,
                    SessionEvent.CUPS_PROCESSING,
                    actor_type=ActorType.SYSTEM,
                )
                db.commit()
            return

        if all(state == "completed" for state in statuses.values()):
            for submission in submissions:
                submission.state = SubmissionState.COMPLETED.value
                submission.updated_at = utcnow()
            self.sessions.transition(
                db,
                row,
                SessionEvent.ALL_COMPLETE,
                actor_type=ActorType.SYSTEM,
                metadata={"document_count": len(submissions)},
            )
            if self.supplies is not None:
                self.supplies.record_completion(db, row.id)
            self.audit.record(
                db,
                action=AuditAction.PRINT_COMPLETED,
                actor_type=ActorType.SYSTEM,
                session_id=row.id,
                metadata={"document_count": len(submissions)},
            )
            db.commit()
            self.spool.delete_session(row.id)
            self._forget(row.id)
            return

        if any(state == "unknown" for state in statuses.values()):
            with self._lock:
                count = self._unknown_counts.get(row.id, 0) + 1
                self._unknown_counts[row.id] = count
            if count >= 40:
                self._hold(db, row, "print_status_unknown")
                return
        else:
            with self._lock:
                self._unknown_counts.pop(row.id, None)

        if any(state == "processing" for state in statuses.values()):
            for submission in submissions:
                if statuses.get(submission.id) == "processing":
                    submission.state = SubmissionState.PRINTING.value
                    submission.updated_at = utcnow()
            if SessionState(row.state) == SessionState.SUBMITTED:
                self.sessions.transition(
                    db,
                    row,
                    SessionEvent.CUPS_PROCESSING,
                    actor_type=ActorType.SYSTEM,
                )
            db.commit()
            return
        db.commit()

    def _hold(self, db: Session, row: SessionRow, code: str) -> None:
        try:
            if SessionState(row.state) in {SessionState.SUBMITTED, SessionState.PRINTING}:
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
        except Exception:
            row.failure_code = code
        self.audit.record(
            db,
            action=AuditAction.PRINT_FAILED,
            actor_type=ActorType.SYSTEM,
            session_id=row.id,
            metadata={"reason": code},
        )
        db.commit()
        self.spool.delete_session(row.id)
        self._forget(row.id)

    def _forget(self, session_id: str) -> None:
        with self._lock:
            self._unknown_counts.pop(session_id, None)
            self._cups_errors.pop(session_id, None)
