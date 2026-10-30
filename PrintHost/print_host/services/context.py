"""Application composition root for services, workers, and persistence."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from ..config import AppConfig
from ..payments import create_payment_provider
from ..persistence.database import backup_database, init_database
from ..workers.cleanup import CleanupWorker
from ..workers.expiry import ExpiryWorker
from ..workers.health import HealthWorker
from ..workers.print_status import PrintStatusWorker
from ..workers.recovery import RecoveryService
from ..workers.release import ReleaseWorker
from ..workers.runner import WorkerRunner
from .audit_service import AuditService
from .capabilities import CapabilityService
from .clock import Clock
from .conversion import ConversionService
from .cups_gateway import PrinterGateway, create_gateway
from .operator_service import OperatorService
from .payment_service import PaymentService
from .pricing_service import PricingService
from .qr_service import QrService
from .session_service import SessionService
from .spool import EphemeralSpool
from .supply_service import SupplyService
from .venue_wifi_service import VenueWifiService


@dataclass
class AppContext:
    config: AppConfig
    engine: Engine
    session_factory: sessionmaker[Session]
    clock: Clock
    gateway: PrinterGateway
    conversion: ConversionService
    qr: QrService
    capabilities: CapabilityService
    spool: EphemeralSpool
    audit: AuditService
    pricing: PricingService
    supplies: SupplyService
    venue_wifi: VenueWifiService
    sessions: SessionService
    payments: PaymentService
    operator: OperatorService
    recovery: RecoveryService
    runner: WorkerRunner | None = None
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    _started: bool = False

    @classmethod
    def build(
        cls,
        config: AppConfig,
        *,
        gateway: PrinterGateway | None = None,
        clock: Clock | None = None,
        start_workers: bool = True,
    ) -> "AppContext":
        engine, factory = init_database(config)
        clock = clock or Clock()
        spool = EphemeralSpool(config)
        gw = gateway or create_gateway(config)
        conversion = ConversionService(
            soffice_path=config.capabilities.soffice_path,
            timeout_seconds=config.capabilities.enhanced_conversion_timeout_seconds,
            max_output_bytes=config.limits.max_file_bytes,
        )
        qr = QrService()
        audit = AuditService()
        pricing = PricingService(config, factory)
        venue_wifi = VenueWifiService(
            config=config,
            session_factory=factory,
            audit=audit,
            qr=qr,
        )
        capabilities = CapabilityService(config, gw, conversion)
        supplies = SupplyService(
            config=config,
            session_factory=factory,
            gateway=gw,
            audit=audit,
        )
        sessions = SessionService(
            config=config,
            session_factory=factory,
            spool=spool,
            gateway=gw,
            capabilities=capabilities,
            conversion=conversion,
            qr=qr,
            audit=audit,
            pricing=pricing,
            clock=clock,
        )
        provider = create_payment_provider(config, qr)
        payments = PaymentService(
            config=config,
            session_factory=factory,
            sessions=sessions,
            provider=provider,
            spool=spool,
            audit=audit,
            clock=clock,
        )
        operator = OperatorService(
            config=config,
            session_factory=factory,
            sessions=sessions,
            gateway=gw,
            capabilities=capabilities,
            spool=spool,
            audit=audit,
            pricing=pricing,
            supplies=supplies,
        )
        recovery = RecoveryService(
            config=config,
            session_factory=factory,
            sessions=sessions,
            gateway=gw,
            spool=spool,
            audit=audit,
        )
        tasks = [
            ExpiryWorker(
                sessions=sessions,
                interval_seconds=config.workers.expiry_interval_seconds,
            ),
            ReleaseWorker(
                config=config,
                session_factory=factory,
                sessions=sessions,
                gateway=gw,
                spool=spool,
                audit=audit,
                interval_seconds=config.workers.release_interval_seconds,
            ),
            PrintStatusWorker(
                config=config,
                session_factory=factory,
                sessions=sessions,
                gateway=gw,
                spool=spool,
                audit=audit,
                supplies=supplies,
                interval_seconds=config.workers.status_interval_seconds,
            ),
            CleanupWorker(
                config=config,
                session_factory=factory,
                sessions=sessions,
                spool=spool,
                audit=audit,
                interval_seconds=config.workers.cleanup_interval_seconds,
            ),
            HealthWorker(
                capabilities=capabilities,
                session_factory=factory,
                audit=audit,
                interval_seconds=config.workers.health_interval_seconds,
            ),
        ]
        runner = None
        if start_workers:
            runner = WorkerRunner(config=config, session_factory=factory, tasks=tasks)
        return cls(
            config=config,
            engine=engine,
            session_factory=factory,
            clock=clock,
            gateway=gw,
            conversion=conversion,
            qr=qr,
            capabilities=capabilities,
            spool=spool,
            audit=audit,
            pricing=pricing,
            supplies=supplies,
            venue_wifi=venue_wifi,
            sessions=sessions,
            payments=payments,
            operator=operator,
            recovery=recovery,
            runner=runner,
        )

    def startup(self) -> None:
        if self._started:
            return
        self.spool.startup_cleanup()
        self.recovery.run()
        if self.runner is not None:
            self.runner.start()
        self._started = True

    def shutdown(self) -> None:
        if self.runner is not None:
            self.runner.stop()
        self.engine.dispose()
        self._started = False

    def printer_status(self) -> dict[str, object]:
        """Return the customer-facing readiness of the default queue."""
        queue = self.config.printing.default_queue
        try:
            info = self.gateway.queue_info(queue)
        except Exception:
            return {
                "queue": queue,
                "available": False,
                "state": "unavailable",
                "reason": "cups_unavailable",
                "detail": "CUPS did not respond.",
                "reasons": [],
            }
        return {
            "queue": queue,
            "available": info.available,
            "state": info.state,
            "reason": info.unavailable_reason,
            "detail": info.detail,
            "reasons": list(info.reasons),
        }

    def health(self) -> dict[str, object]:
        db_ok = True
        try:
            with self.engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        except Exception:
            db_ok = False
        spool_ok = self.spool.free_bytes() >= self.config.storage.min_free_spool_bytes
        try:
            cups_ok = self.gateway.healthy()
        except Exception:
            cups_ok = False
        profile = self.capabilities.current
        printer = self.printer_status()
        return {
            "database": db_ok,
            "spoolWritable": spool_ok,
            "cupsAvailable": cups_ok,
            "printerReady": bool(printer["available"]),
            "printerState": printer["state"],
            "printerReason": printer["reason"],
            "mode": profile.mode.value,
            "modeReason": profile.reason_code,
            "ok": db_ok and spool_ok and cups_ok,
        }

    def backup(self) -> Path:
        return backup_database(self.config)
