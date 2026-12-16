"""Operator authentication, dashboard reads, and recovery actions."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from ..config import AppConfig
from ..domain.enums import ActorType, AuditAction, OperatorRole, SessionState
from ..domain.errors import Forbidden, OperatorAuthError, SessionNotFound
from ..domain.ids import uuid7
from ..domain.state_machine import SessionEvent
from ..persistence.database import get_setting, normalize_datetime, set_setting
from ..persistence.orm import (
    AuditEvent,
    DocumentManifest,
    Operator,
    PaymentOrder,
    PrintSubmission,
    SessionRow,
    utcnow,
)
from .audit_service import AuditService
from .capabilities import CapabilityService
from .cups_gateway import PrinterGateway
from .pricing_service import PricingService
from .session_service import SessionService
from .spool import EphemeralSpool
from .supply_service import SupplyService

_COOKIE_MAX_AGE = 8 * 60 * 60
_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1
_DUMMY_HASH = "scrypt$16384$8$1$" + base64.b64encode(b"x" * 16).decode() + "$" + base64.b64encode(b"y" * 32).decode()
_RESOLUTION_REASONS = {
    "refund_recorded",
    "reupload_requested",
    "reconciled_with_provider",
    "printer_fault",
    "customer_dispute",
}
_CANCEL_REASONS = {"customer_request", "abandoned", "operator_cleanup", "duplicate_session"}


def hash_password(password: str) -> str:
    if len(password) < 8:
        raise ValueError("Operator password must be at least 8 characters.")
    salt = os.urandom(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=32
    )
    return (
        f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}$"
        f"{base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"
    )


def verify_password(password: str, encoded: str) -> bool:
    try:
        scheme, n, r, p, salt_b64, digest_b64 = encoded.split("$")
        if scheme != "scrypt":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(digest_b64)
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(expected),
        )
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def create_operator(
    db: Session,
    *,
    username: str,
    password: str,
    role: OperatorRole | str = OperatorRole.ADMIN,
) -> Operator:
    username = username.strip()
    if not username or len(username) > 64 or any(ch.isspace() for ch in username):
        raise ValueError("Username must be 1-64 characters with no spaces.")
    if db.scalar(select(Operator).where(Operator.username == username)) is not None:
        raise ValueError("An operator with that username already exists.")
    operator = Operator(
        id=uuid7(),
        username=username,
        password_hash=hash_password(password),
        role=str(role),
        enabled=True,
    )
    db.add(operator)
    db.flush()
    return operator


def set_operator_password(db: Session, username: str, password: str) -> Operator | None:
    operator = db.scalar(select(Operator).where(Operator.username == username.strip()))
    if operator is None:
        return None
    operator.password_hash = hash_password(password)
    return operator


def authenticate(db: Session, username: str, password: str) -> Operator | None:
    operator = db.scalar(select(Operator).where(Operator.username == username.strip()))
    encoded = operator.password_hash if operator else _DUMMY_HASH
    valid = verify_password(password, encoded)
    if not valid or operator is None or not operator.enabled:
        return None
    operator.last_login_at = utcnow()
    return operator


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _unb64(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def issue_operator_cookie(config: AppConfig, operator: Operator) -> tuple[str, str]:
    """Return (cookie_value, csrf_token)."""
    expiry = int(time.time()) + _COOKIE_MAX_AGE
    payload = f"{operator.id}.{expiry}".encode("utf-8")
    signature = hmac.new(config.security.token_secret.encode("utf-8"), payload, hashlib.sha256).digest()
    value = f"{operator.id}.{expiry}.{_b64(signature)}"
    csrf = hmac.new(
        config.security.token_secret.encode("utf-8"),
        f"csrf|{operator.id}|{expiry}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return value, csrf


def verify_operator_cookie(config: AppConfig, db: Session, value: str | None) -> Operator | None:
    if not value:
        return None
    try:
        operator_id, expiry_raw, signature = value.split(".", 2)
        expiry = int(expiry_raw)
        if expiry < int(time.time()):
            return None
        payload = f"{operator_id}.{expiry}".encode("utf-8")
        expected = hmac.new(
            config.security.token_secret.encode("utf-8"), payload, hashlib.sha256
        ).digest()
        if not hmac.compare_digest(expected, _unb64(signature)):
            return None
        operator = db.get(Operator, operator_id)
        if operator is None or not operator.enabled:
            return None
        return operator
    except (ValueError, TypeError, base64.binascii.Error):
        return None


def csrf_for_cookie(config: AppConfig, cookie: str) -> str | None:
    try:
        operator_id, expiry_raw, _signature = cookie.split(".", 2)
        return hmac.new(
            config.security.token_secret.encode("utf-8"),
            f"csrf|{operator_id}|{expiry_raw}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
    except ValueError:
        return None


@dataclass
class OperatorService:
    config: AppConfig
    session_factory: sessionmaker[Session]
    sessions: SessionService
    gateway: PrinterGateway
    capabilities: CapabilityService
    spool: EphemeralSpool
    audit: AuditService
    pricing: PricingService
    supplies: SupplyService

    # -- dashboard -------------------------------------------------------
    def overview(self) -> dict[str, Any]:
        with self.session_factory() as db:
            counts = dict(
                db.execute(select(SessionRow.state, func.count(SessionRow.id)).group_by(SessionRow.state)).all()
            )
            held = list(
                db.scalars(
                    select(SessionRow)
                    .where(
                        SessionRow.state.in_(
                            [
                                SessionState.OPERATOR_HOLD.value,
                                SessionState.PAYMENT_REQUIRES_REVIEW.value,
                                SessionState.PRINT_FAILED.value,
                            ]
                        )
                    )
                    .order_by(SessionRow.updated_at.desc())
                    .limit(20)
                )
            )
            printers = []
            for queue in self.config.printing.eligible_queues:
                try:
                    info = self.gateway.queue_info(queue)
                    printers.append(info.to_dict())
                except Exception:
                    printers.append(
                        {
                            "queue": queue,
                            "displayName": queue.replace("_", " "),
                            "enabled": False,
                            "accepting": False,
                            "state": "unavailable",
                            "detail": "CUPS did not respond.",
                        }
                    )
            paused = bool(get_setting(db, "release_paused"))
            profile = self.capabilities.current
            return {
                "capabilityMode": profile.mode.value,
                "capabilityReason": profile.reason_code,
                "allowedFormats": list(profile.allowed_formats),
                "releasePaused": paused,
                "paymentProvider": self.config.payment.provider,
                "testMode": self.config.payment.provider == "mock",
                "publicBaseUrl": self.config.public_url,
                "spoolFreeMb": self.spool.free_bytes() // (1024 * 1024),
                "printers": printers,
                "sessionCounts": counts,
                "heldSessions": [self._session_row(item, db) for item in held],
                "pricing": self.pricing.for_db(db).to_dict(),
                "supplies": self.supplies.summaries(db),
            }

    def list_sessions(self, *, state: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self.session_factory() as db:
            statement = select(SessionRow).order_by(SessionRow.updated_at.desc()).limit(min(max(limit, 1), 200))
            if state:
                statement = statement.where(SessionRow.state == state)
            rows = list(db.scalars(statement))
            return [self._session_row(row, db) for row in rows]

    def lookup(self, token: str) -> dict[str, Any]:
        with self.session_factory() as db:
            row = self.sessions.find_by_token(db, token)
            if row is None:
                raise SessionNotFound("Session not found.")
            return self._session_row(row, db, include_status=True)

    def _session_row(self, row: SessionRow, db: Session, *, include_status: bool = False) -> dict[str, Any]:
        doc_count = db.scalar(
            select(func.count(DocumentManifest.id)).where(DocumentManifest.session_id == row.id)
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
        payload: dict[str, Any] = {
            "id": row.id[:8],
            "code": row.display_code or row.id[:8],
            "state": row.state,
            "entryPoint": row.entry_point,
            "capabilityMode": row.capability_mode,
            "amountMinor": row.amount_minor,
            "currency": row.currency,
            "documentCount": int(doc_count or 0),
            "createdAt": _iso(normalize_datetime(row.created_at)),
            "updatedAt": _iso(normalize_datetime(row.updated_at)),
            "paymentState": order.state if order else None,
            "paymentProvider": order.provider if order else None,
            "printJobs": len(submissions),
            "printJobsCompleted": sum(1 for item in submissions if item.state == "COMPLETED"),
            "failureCode": row.failure_code,
        }
        if include_status:
            payload["status"] = self.sessions.status_payload(db, row)
        return payload

    def audit_events(self, *, limit: int = 100) -> list[dict[str, Any]]:
        with self.session_factory() as db:
            rows = list(
                db.scalars(
                    select(AuditEvent).order_by(AuditEvent.created_at.desc()).limit(min(max(limit, 1), 300))
                )
            )
            result = []
            for row in rows:
                try:
                    metadata = json.loads(row.metadata_json)
                except json.JSONDecodeError:
                    metadata = {}
                result.append(
                    {
                        "id": row.id[:8],
                        "action": row.action,
                        "actorType": row.actor_type,
                        "sessionId": (row.session_id or "")[:8],
                        "createdAt": _iso(normalize_datetime(row.created_at)),
                        "metadata": metadata,
                    }
                )
            return result

    # -- actions ---------------------------------------------------------
    def set_release_paused(self, *, operator: Operator, paused: bool) -> None:
        with self.session_factory() as db:
            set_setting(db, "release_paused", bool(paused))
            self.audit.record(
                db,
                action=AuditAction.RELEASE_PAUSED if paused else AuditAction.RELEASE_RESUMED,
                actor_type=ActorType.OPERATOR,
                actor_id=operator.username,
                metadata={"paused": bool(paused)},
            )
            db.commit()

    def set_pricing(
        self,
        *,
        operator: Operator,
        per_page_bw_minor: int,
        per_page_color_minor: int,
    ) -> dict[str, Any]:
        if operator.role != OperatorRole.ADMIN.value:
            raise Forbidden("Only an administrator can change page prices.")
        with self.session_factory() as db:
            previous = self.pricing.for_db(db)
            updated = self.pricing.update(
                db,
                per_page_bw_minor=per_page_bw_minor,
                per_page_color_minor=per_page_color_minor,
            )
            self.audit.record(
                db,
                action=AuditAction.PRICING_UPDATED,
                actor_type=ActorType.OPERATOR,
                actor_id=operator.username,
                metadata={
                    "previous": {
                        "per_page_bw_minor": previous.per_page_bw_minor,
                        "per_page_color_minor": previous.per_page_color_minor,
                    },
                    "updated": {
                        "per_page_bw_minor": updated.per_page_bw_minor,
                        "per_page_color_minor": updated.per_page_color_minor,
                    },
                    "currency": updated.currency,
                },
            )
            db.commit()
            return updated.to_dict()

    def set_queue_enabled(self, *, operator: Operator, queue: str, enabled: bool) -> None:
        if queue not in self.config.printing.eligible_queues:
            raise Forbidden("That queue is not managed by this service.")
        self.gateway.set_queue_enabled(queue, enabled)
        with self.session_factory() as db:
            self.audit.record(
                db,
                action=AuditAction.QUEUE_RESUMED if enabled else AuditAction.QUEUE_PAUSED,
                actor_type=ActorType.OPERATOR,
                actor_id=operator.username,
                metadata={"printer_queue": queue},
            )
            db.commit()

    def cancel_unpaid(self, *, operator: Operator, session_id: str, reason: str) -> None:
        if reason not in _CANCEL_REASONS:
            raise Forbidden("Choose a documented cancellation reason.")
        with self.session_factory() as db:
            row = self._find_by_short_id(db, session_id)
            with self.sessions.lock_for(row.id):
                row = db.get(SessionRow, row.id)
                assert row is not None
                self.sessions.invalidate_pending_orders(db, row.id)
                self.sessions.transition(
                    db,
                    row,
                    SessionEvent.CANCEL,
                    actor_type=ActorType.OPERATOR,
                    actor_id=operator.username,
                    metadata={"reason": reason},
                )
                self.audit.record(
                    db,
                    action=AuditAction.SESSION_CANCELLED,
                    actor_type=ActorType.OPERATOR,
                    actor_id=operator.username,
                    session_id=row.id,
                    metadata={"reason": reason},
                )
                db.commit()
                self.spool.delete_session(row.id)

    def resolve_held(self, *, operator: Operator, session_id: str, reason: str) -> None:
        if reason not in _RESOLUTION_REASONS:
            raise Forbidden("Choose a documented resolution reason.")
        with self.session_factory() as db:
            row = self._find_by_short_id(db, session_id)
            with self.sessions.lock_for(row.id):
                row = db.get(SessionRow, row.id)
                assert row is not None
                if SessionState(row.state) not in {
                    SessionState.OPERATOR_HOLD,
                    SessionState.PAYMENT_REQUIRES_REVIEW,
                    SessionState.PRINT_FAILED,
                }:
                    raise Forbidden("This session is not in a recoverable state.")
                self.sessions.transition(
                    db,
                    row,
                    SessionEvent.OPERATOR_RECONCILE,
                    actor_type=ActorType.OPERATOR,
                    actor_id=operator.username,
                    metadata={"reason": reason},
                )
                self.audit.record(
                    db,
                    action=AuditAction.OPERATOR_RECONCILED,
                    actor_type=ActorType.OPERATOR,
                    actor_id=operator.username,
                    session_id=row.id,
                    metadata={"reason": reason},
                )
                db.commit()
                self.spool.delete_session(row.id)

    def _find_by_short_id(self, db: Session, short_id: str) -> SessionRow:
        short_id = short_id.strip()
        if not short_id or len(short_id) > 36:
            raise SessionNotFound("Session not found.")
        rows = list(db.scalars(select(SessionRow).where(SessionRow.id.like(f"{short_id}%")).limit(2)))
        if len(rows) != 1:
            raise SessionNotFound("Session not found.")
        return rows[0]


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None
