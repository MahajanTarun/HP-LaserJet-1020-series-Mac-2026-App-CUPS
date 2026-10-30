from __future__ import annotations

from sqlalchemy.orm import Session, sessionmaker

from ..domain.enums import ActorType, AuditAction
from ..logging import get_logger
from ..services.audit_service import AuditService
from ..services.capabilities import CapabilityService

logger = get_logger(__name__)


class HealthWorker:
    name = "host_health"

    def __init__(
        self,
        *,
        capabilities: CapabilityService,
        session_factory: sessionmaker[Session],
        audit: AuditService,
        interval_seconds: float = 10.0,
    ) -> None:
        self.capabilities = capabilities
        self.session_factory = session_factory
        self.audit = audit
        self.interval_seconds = interval_seconds

    def run_once(self) -> None:
        profile, changed = self.capabilities.refresh()
        if not changed:
            return
        logger.info(
            "Capability mode changed to %s (%s).",
            profile.mode.value,
            profile.reason_code,
        )
        with self.session_factory() as db:
            self.audit.record(
                db,
                action=AuditAction.CAPABILITY_MODE_CHANGED,
                actor_type=ActorType.SYSTEM,
                metadata={
                    "capability_mode": profile.mode.value,
                    "reason_code": profile.reason_code,
                    "memory_mb": profile.memory_mb,
                    "free_disk_mb": profile.free_disk_mb,
                },
            )
            db.commit()
