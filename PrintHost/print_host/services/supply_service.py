"""Paper and cartridge tracking for the operator dashboard.

Counters are operator-maintained and cover physical usage only.  No document
data enters this service.  A completed print session produces one idempotent
usage event; duplicate status polls cannot decrement the sheet count twice.
"""

from __future__ import annotations

import json
import math
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ..config import AppConfig
from ..domain.enums import ActorType, AuditAction
from ..domain.errors import SettingsInvalid
from ..domain.ids import uuid7
from ..persistence.database import normalize_datetime
from ..persistence.orm import (
    PriceQuote,
    Printer,
    PrinterSupply,
    PrinterUsageEvent,
    PrintSettingsRow,
    SessionRow,
    utcnow,
)
from .audit_service import AuditService
from .cups_gateway import PrinterGateway

_CARTRIDGE_STATES = {"ok", "low", "empty", "error", "unknown"}

_REASON_ISSUES: dict[str, tuple[str, str, str]] = {
    "media-empty": ("paper_empty", "Paper tray is empty", "error"),
    "media-needed": ("paper_needed", "Printer is asking for paper", "error"),
    "media-jam": ("paper_jam", "Paper jam detected", "error"),
    "media-low": ("paper_low", "Paper tray is low", "warn"),
    "toner-empty": ("cartridge_empty", "CUPS reports the toner cartridge is empty", "error"),
    "toner-low": ("cartridge_low", "CUPS reports low toner", "warn"),
    "marker-supply-empty": ("cartridge_empty", "CUPS reports the supply is empty", "error"),
    "marker-supply-low": ("cartridge_low", "CUPS reports low supply", "warn"),
    "cover-open": ("cover_open", "Printer cover is open", "error"),
    "door-open": ("cover_open", "Printer door is open", "error"),
    "offline": ("offline", "Printer is offline", "error"),
    "paused": ("queue_paused", "CUPS queue is paused", "warn"),
    "shutdown": ("offline", "Printer is shut down", "error"),
    "stopped": ("queue_paused", "Printer queue is stopped", "warn"),
}


class SupplyService:
    def __init__(
        self,
        *,
        config: AppConfig,
        session_factory: sessionmaker[Session],
        gateway: PrinterGateway,
        audit: AuditService,
    ) -> None:
        self.config = config
        self.session_factory = session_factory
        self.gateway = gateway
        self.audit = audit

    # -- reads -----------------------------------------------------------
    def summaries(self, db: Session) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for queue in self.config.printing.eligible_queues:
            printer = db.scalar(select(Printer).where(Printer.queue_name == queue))
            if printer is None:
                continue
            supply = self._ensure(db, printer)
            result.append(self._serialize(db, printer, supply))
        return result

    def summary_for(self, db: Session, queue: str) -> dict[str, Any]:
        printer = db.scalar(select(Printer).where(Printer.queue_name == queue))
        if printer is None:
            raise SettingsInvalid("That printer is not configured.")
        return self._serialize(db, printer, self._ensure(db, printer))

    def _serialize(self, db: Session, printer: Printer, supply: PrinterSupply) -> dict[str, Any]:
        try:
            info = self.gateway.queue_info(printer.queue_name)
        except Exception:
            info = None
        reasons = list(info.reasons) if info else []
        if info and "offline" in (info.detail or "").lower() and "offline" not in reasons:
            reasons.append("offline")
        reasons = tuple(dict.fromkeys(reasons))
        issues = self._issues(reasons)
        detected_cartridge = self._detected_cartridge(reasons)
        threshold = self.config.supplies.low_sheets_threshold
        remaining = int(supply.sheets_remaining)
        capacity = int(supply.sheets_capacity)
        used = int(supply.sheets_used)
        pages = int(supply.pages_printed)
        average_pages = (pages / used) if used else 0.0
        estimated_pages = int(remaining * average_pages) if average_pages else None
        low_sheets = capacity > 0 and remaining <= threshold
        return {
            "queue": printer.queue_name,
            "displayName": printer.display_name,
            "sheetsCapacity": capacity,
            "sheetsRemaining": remaining,
            "sheetsAdded": int(supply.sheets_added),
            "sheetsUsed": used,
            "pagesPrinted": pages,
            "estimatedPagesRemaining": estimated_pages,
            "lowSheets": low_sheets,
            "lowThreshold": threshold,
            "refillReminder": capacity > 0 and remaining <= self.config.supplies.refill_reminder_sheets,
            "cartridgeState": supply.cartridge_state,
            "cartridgeNote": supply.cartridge_note,
            "detectedCartridgeState": detected_cartridge,
            "detectedIssues": issues,
            "printerState": info.state if info else "unavailable",
            "printerDetail": info.detail if info else "CUPS did not respond.",
            "printerReasons": list(reasons),
            "lastRefillAt": _iso(normalize_datetime(supply.last_refill_at)),
            "updatedAt": _iso(normalize_datetime(supply.updated_at)),
        }

    # -- writes ----------------------------------------------------------
    def update(
        self,
        *,
        operator,
        queue: str,
        sheets_added: int | None,
        sheets_capacity: int | None,
        cartridge_state: str | None,
        cartridge_note: str | None,
    ) -> dict[str, Any]:
        if queue not in self.config.printing.eligible_queues:
            raise SettingsInvalid("That queue is not managed by this service.")
        if sheets_added is not None and not (0 <= sheets_added <= 10_000):
            raise SettingsInvalid("Sheets added must be between 0 and 10000.")
        if sheets_capacity is not None and not (0 <= sheets_capacity <= 10_000):
            raise SettingsInvalid("Sheet capacity must be between 0 and 10000.")
        if cartridge_state is not None and cartridge_state not in _CARTRIDGE_STATES:
            raise SettingsInvalid("Choose a valid cartridge state.")
        note = None
        if cartridge_note is not None:
            note = cartridge_note.strip()
            if len(note) > 255:
                raise SettingsInvalid("The cartridge note must be 255 characters or fewer.")
            note = note or None

        with self.session_factory() as db:
            printer = db.scalar(select(Printer).where(Printer.queue_name == queue))
            if printer is None:
                raise SettingsInvalid("That printer is not configured.")
            supply = self._ensure(db, printer)
            added = int(sheets_added or 0)
            new_remaining = int(supply.sheets_remaining) + added
            new_capacity = (
                int(sheets_capacity)
                if sheets_capacity is not None
                else int(supply.sheets_capacity)
            )
            if new_capacity == 0 and added:
                new_capacity = new_remaining
            if new_capacity and new_remaining > new_capacity:
                raise SettingsInvalid(
                    f"Adding {added} sheets would leave {new_remaining}, above the capacity of {new_capacity}."
                )
            supply.sheets_remaining = new_remaining
            supply.sheets_capacity = new_capacity
            if added:
                supply.sheets_added = int(supply.sheets_added) + added
                supply.last_refill_at = utcnow()
            if sheets_capacity is not None:
                supply.sheets_capacity = new_capacity
            if cartridge_state is not None:
                supply.cartridge_state = cartridge_state
            if cartridge_note is not None:
                supply.cartridge_note = note
            supply.updated_at = utcnow()
            self.audit.record(
                db,
                action=AuditAction.SUPPLIES_UPDATED,
                actor_type=ActorType.OPERATOR,
                actor_id=getattr(operator, "username", None),
                metadata={
                    "printer_queue": queue,
                    "sheets_added": added,
                    "sheets_capacity": new_capacity,
                    "sheets_remaining": new_remaining,
                    "cartridge_state": supply.cartridge_state,
                },
            )
            db.commit()
            return self._serialize(db, printer, supply)

    def record_completion(self, db: Session, session_id: str) -> None:
        """Record physical usage for a completed session exactly once."""
        row = db.get(SessionRow, session_id)
        if row is None or not row.printer_id:
            return
        existing = db.scalar(
            select(PrinterUsageEvent.id).where(PrinterUsageEvent.session_id == row.id)
        )
        if existing is not None:
            return
        printer = db.get(Printer, row.printer_id)
        if printer is None:
            return
        quote = db.scalar(
            select(PriceQuote)
            .where(PriceQuote.session_id == row.id)
            .order_by(PriceQuote.version.desc())
            .limit(1)
        )
        pages = 0
        if quote is not None:
            try:
                items = json.loads(quote.items_json)
            except json.JSONDecodeError:
                items = {}
            try:
                pages = max(int(items.get("billing_pages") or 0), 0)
            except (TypeError, ValueError):
                pages = 0
        settings_row = db.get(PrintSettingsRow, row.id)
        duplex = "none"
        if settings_row is not None:
            try:
                raw = json.loads(settings_row.settings_json)
                duplex = str(raw.get("duplex") or "none")
            except (json.JSONDecodeError, AttributeError):
                duplex = "none"
        if pages <= 0:
            return
        sheets = math.ceil(pages / 2) if duplex == "long-edge" else pages
        supply = self._ensure(db, printer)
        db.add(
            PrinterUsageEvent(
                id=uuid7(),
                printer_id=printer.id,
                session_id=row.id,
                pages=pages,
                sheets=sheets,
            )
        )
        supply.pages_printed = int(supply.pages_printed) + pages
        supply.sheets_used = int(supply.sheets_used) + sheets
        supply.sheets_remaining = max(int(supply.sheets_remaining) - sheets, 0)
        supply.updated_at = utcnow()
        db.flush()

    # -- helpers ---------------------------------------------------------
    def _ensure(self, db: Session, printer: Printer) -> PrinterSupply:
        supply = db.get(PrinterSupply, printer.id)
        if supply is None:
            supply = PrinterSupply(
                printer_id=printer.id,
                sheets_capacity=0,
                sheets_remaining=0,
                sheets_added=0,
                sheets_used=0,
                pages_printed=0,
                cartridge_state="unknown",
            )
            db.add(supply)
            db.flush()
        return supply

    @staticmethod
    def _issues(reasons: tuple[str, ...]) -> list[dict[str, str]]:
        seen: set[str] = set()
        issues: list[dict[str, str]] = []
        for reason in reasons:
            mapped = _REASON_ISSUES.get(reason)
            if not mapped or mapped[0] in seen:
                continue
            seen.add(mapped[0])
            issues.append({"code": mapped[0], "label": mapped[1], "severity": mapped[2]})
        return issues

    @staticmethod
    def _detected_cartridge(reasons: tuple[str, ...]) -> str:
        if any(reason in {"toner-empty", "marker-supply-empty"} for reason in reasons):
            return "empty"
        if any(reason in {"toner-low", "marker-supply-low"} for reason in reasons):
            return "low"
        return "unknown"


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None
