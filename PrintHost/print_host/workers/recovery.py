"""Conservative restart recovery.

No document path is retained in SQLite, and the spool is cleared at startup.
Therefore a paid session can only continue if every document already has a CUPS
job that can be found by its opaque title.  Otherwise it is held for operator
reconciliation; the service never guesses or reprints unknown files.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ..config import AppConfig
from ..domain.enums import ActorType, AuditAction, SessionState, SubmissionState
from ..domain.errors import CupsError
from ..domain.ids import uuid7
from ..domain.state_machine import SessionEvent
from ..logging import get_logger
from ..persistence.orm import DocumentManifest, PrintSubmission, SessionRow, utcnow
from ..services.audit_service import AuditService
from ..services.cups_gateway import PrinterGateway
from ..services.session_service import SessionService
from ..services.spool import EphemeralSpool
from .release import opaque_job_title

logger = get_logger(__name__)


class RecoveryService:
    def __init__(
        self,
        *,
        config: AppConfig,
        session_factory: sessionmaker[Session],
        sessions: SessionService,
        gateway: PrinterGateway,
        spool: EphemeralSpool,
        audit: AuditService,
    ) -> None:
        self.config = config
        self.session_factory = session_factory
        self.sessions = sessions
        self.gateway = gateway
        self.spool = spool
        self.audit = audit

    def run(self) -> int:
        with self.session_factory() as db:
            rows = list(
                db.scalars(
                    select(SessionRow).where(
                        SessionRow.state.in_(
                            [
                                SessionState.PAID.value,
                                SessionState.QUEUED.value,
                                SessionState.SUBMITTED.value,
                                SessionState.PRINTING.value,
                            ]
                        )
                    )
                )
            )
            session_ids = [row.id for row in rows]
        recovered = 0
        for session_id in session_ids:
            if self._process(session_id):
                recovered += 1
        if recovered:
            logger.info("Applied conservative startup recovery to %s paid session(s).", recovered)
        return recovered

    def _process(self, session_id: str) -> bool:
        with self.session_factory() as db:
            row = db.get(SessionRow, session_id)
            if row is None:
                return False
            with self.sessions.lock_for(session_id):
                row = db.get(SessionRow, session_id)
                if row is None:
                    return False
                try:
                    self._process_locked(db, row)
                    self.audit.record(
                        db,
                        action=AuditAction.RECOVERY_APPLIED,
                        actor_type=ActorType.SYSTEM,
                        session_id=row.id,
                        metadata={"state": row.state},
                    )
                    db.commit()
                    return True
                except Exception:
                    db.rollback()
                    logger.exception("Recovery failed for one paid session.")
                    return False

    def _process_locked(self, db: Session, row: SessionRow) -> None:
        manifests = list(
            db.scalars(
                select(DocumentManifest)
                .where(DocumentManifest.session_id == row.id)
                .order_by(DocumentManifest.ordinal)
            )
        )
        submissions = list(
            db.scalars(select(PrintSubmission).where(PrintSubmission.session_id == row.id))
        )
        by_ordinal = {int(item.document_ordinal): item for item in submissions}
        missing: list[int] = []
        for manifest in manifests:
            ordinal = int(manifest.ordinal)
            submission = by_ordinal.get(ordinal)
            if submission is not None and submission.cups_job_id:
                continue
            title = opaque_job_title(row.id, ordinal)
            found = self.gateway.find_job_by_title(title)
            if found:
                if submission is None:
                    submission = PrintSubmission(
                        id=uuid7(),
                        session_id=row.id,
                        document_ordinal=ordinal,
                        cups_job_id=found,
                        state=SubmissionState.SUBMITTED.value,
                        attempt_count=1,
                        idempotency_key=f"{row.id}:doc:{ordinal}",
                        job_title=title,
                    )
                    db.add(submission)
                else:
                    submission.cups_job_id = found
                    submission.state = SubmissionState.SUBMITTED.value
                    submission.updated_at = utcnow()
                by_ordinal[ordinal] = submission
            else:
                missing.append(ordinal)
        if missing or not manifests:
            self._hold(db, row, "restart_recovery")
            return

        self._promote_to_submitted(db, row)
        self._refresh_status(db, row, list(by_ordinal.values()))

    def _promote_to_submitted(self, db: Session, row: SessionRow) -> None:
        state = SessionState(row.state)
        if state == SessionState.PAID:
            self.sessions.transition(db, row, SessionEvent.RELEASE_ENQUEUED, actor_type=ActorType.SYSTEM)
            state = SessionState(row.state)
        if state == SessionState.QUEUED:
            self.sessions.transition(db, row, SessionEvent.RELEASE_ACCEPTED, actor_type=ActorType.SYSTEM)

    def _refresh_status(
        self,
        db: Session,
        row: SessionRow,
        submissions: list[PrintSubmission],
    ) -> None:
        if not submissions or any(not item.cups_job_id for item in submissions):
            self._hold(db, row, "submission_incomplete")
            return
        try:
            statuses = {
                item.id: self.gateway.job_status(str(item.cups_job_id)).state for item in submissions
            }
        except CupsError:
            return
        if all(state == "completed" for state in statuses.values()):
            for item in submissions:
                item.state = SubmissionState.COMPLETED.value
                item.updated_at = utcnow()
            if SessionState(row.state) == SessionState.SUBMITTED:
                self.sessions.transition(
                    db,
                    row,
                    SessionEvent.ALL_COMPLETE,
                    actor_type=ActorType.SYSTEM,
                    metadata={"recovered": True},
                )
                db.commit()
                self.spool.delete_session(row.id)
            return
        if any(state == "processing" for state in statuses.values()):
            if SessionState(row.state) == SessionState.SUBMITTED:
                self.sessions.transition(
                    db,
                    row,
                    SessionEvent.CUPS_PROCESSING,
                    actor_type=ActorType.SYSTEM,
                )

    def _hold(self, db: Session, row: SessionRow, code: str) -> None:
        state = SessionState(row.state)
        if state == SessionState.PAID:
            self.sessions.transition(db, row, SessionEvent.RELEASE_ENQUEUED, actor_type=ActorType.SYSTEM)
            state = SessionState(row.state)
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
        self.audit.record(
            db,
            action=AuditAction.OPERATOR_HOLD,
            actor_type=ActorType.SYSTEM,
            session_id=row.id,
            metadata={"reason": code},
        )
        db.commit()
        self.spool.delete_session(row.id)
