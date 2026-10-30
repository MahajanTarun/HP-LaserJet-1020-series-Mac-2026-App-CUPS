from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ..config import AppConfig
from ..domain.enums import ActorType, AuditAction, SessionState
from ..domain.state_machine import SessionEvent
from ..logging import get_logger
from ..persistence.database import normalize_datetime
from ..persistence.orm import SessionRow, PrintSubmission, utcnow
from ..services.audit_service import AuditService
from ..services.session_service import SessionService
from ..services.spool import EphemeralSpool

logger = get_logger(__name__)

_ACTIVE_STATES = {
    SessionState.PAID.value,
    SessionState.QUEUED.value,
    SessionState.SUBMITTED.value,
    SessionState.PRINTING.value,
}


class CleanupWorker:
    name = "spool_cleanup"

    def __init__(
        self,
        *,
        config: AppConfig,
        session_factory: sessionmaker[Session],
        sessions: SessionService,
        spool: EphemeralSpool,
        audit: AuditService,
        interval_seconds: float = 60.0,
    ) -> None:
        self.config = config
        self.session_factory = session_factory
        self.sessions = sessions
        self.spool = spool
        self.audit = audit
        self.interval_seconds = interval_seconds

    def run_once(self) -> None:
        removed = self.spool.cleanup_orphans()
        terminal_states = [
            SessionState.COMPLETED.value,
            SessionState.CANCELLED.value,
            SessionState.EXPIRED.value,
            SessionState.PAYMENT_FAILED.value,
            SessionState.PAYMENT_REQUIRES_REVIEW.value,
            SessionState.OPERATOR_HOLD.value,
            SessionState.RECONCILED.value,
        ]
        cleaned = 0
        terminal_cleaned = 0
        active_cleaned = 0
        held = 0
        with self.session_factory() as db:
            rows = list(
                db.scalars(
                    select(SessionRow).where(SessionRow.state.in_(terminal_states)).limit(500)
                )
            )
            for row in rows:
                if self.spool.has_active(row.id) and self.spool.delete_session(row.id):
                    cleaned += 1
                    terminal_cleaned += 1
                    self.audit.record(
                        db,
                        action=AuditAction.SPOOL_CLEANED,
                        actor_type=ActorType.SYSTEM,
                        session_id=row.id,
                        metadata={"reason": "terminal_watchdog"},
                    )
            if cleaned:
                db.commit()

            # A paid/printing session can stay active while CUPS holds the job.
            # Do not retain its spool indefinitely. If a CUPS job exists, the
            # spool is redundant; if no job exists, hold for the operator.
            cutoff = utcnow() - timedelta(seconds=self.spool.max_age_seconds)
            stale = list(
                db.scalars(
                    select(SessionRow)
                    .where(SessionRow.state.in_(_ACTIVE_STATES))
                    .limit(500)
                )
            )
            for candidate in stale:
                if not self.spool.has_active(candidate.id):
                    continue
                updated = normalize_datetime(candidate.updated_at)
                if updated is None or updated >= cutoff:
                    continue
                with self.sessions.lock_for(candidate.id):
                    row = db.get(SessionRow, candidate.id)
                    if row is None or SessionState(row.state) not in _ACTIVE_STATES:
                        continue
                    submissions = list(
                        db.scalars(
                            select(PrintSubmission).where(
                                PrintSubmission.session_id == row.id
                            )
                        )
                    )
                    has_cups_job = bool(submissions) and all(
                        item.cups_job_id for item in submissions
                    )
                    if not has_cups_job:
                        try:
                            self.sessions.transition(
                                db,
                                row,
                                SessionEvent.OPERATOR_HOLD,
                                actor_type=ActorType.SYSTEM,
                                metadata={"reason": "spool_max_age"},
                                failure_code="spool_expired",
                            )
                            held += 1
                        except Exception:
                            row.failure_code = "spool_expired"
                    self.audit.record(
                        db,
                        action=AuditAction.SPOOL_CLEANED,
                        actor_type=ActorType.SYSTEM,
                        session_id=row.id,
                        metadata={
                            "reason": "active_spool_max_age",
                            "cups_job": has_cups_job,
                        },
                    )
                    db.commit()
                    self.spool.delete_session(row.id)
                    cleaned += 1
                    active_cleaned += 1
        if removed or cleaned:
            logger.info(
                "Spool cleanup removed %s orphan(s), %s terminal spool(s), "
                "and %s aged active spool(s); held %s paid session(s).",
                removed,
                terminal_cleaned,
                active_cleaned,
                held,
            )
