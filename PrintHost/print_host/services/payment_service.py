"""Payment order creation and the single idempotent confirmation path."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ..config import AppConfig
from ..domain.enums import (
    ActorType,
    AuditAction,
    PaymentOutcome,
    PaymentState,
    SessionState,
)
from ..domain.errors import DomainError, InvalidTransition, PaymentError, SessionNotFound
from ..domain.ids import uuid7
from ..domain.state_machine import SessionEvent, spool_must_be_deleted
from ..logging import get_logger
from ..payments.base import (
    NormalizedPaymentEvent,
    PaymentOrderDraft,
    PaymentPresentation,
    PaymentProvider,
)
from ..persistence.database import normalize_datetime
from ..persistence.orm import PaymentEvent, PaymentOrder, PriceQuote, SessionRow
from .audit_service import AuditService
from .clock import Clock
from .session_service import SessionService
from .spool import EphemeralSpool

logger = get_logger(__name__)
_IDEMPOTENCY_RE = re.compile(r"^[A-Za-z0-9_.:-]{8,128}$")


class PaymentService:
    def __init__(
        self,
        *,
        config: AppConfig,
        session_factory: sessionmaker[Session],
        sessions: SessionService,
        provider: PaymentProvider,
        spool: EphemeralSpool,
        audit: AuditService,
        clock: Clock | None = None,
    ) -> None:
        self.config = config
        self.session_factory = session_factory
        self.sessions = sessions
        self.provider = provider
        self.spool = spool
        self.audit = audit
        self.clock = clock or Clock()

    # -- create ----------------------------------------------------------
    def create_payment(
        self,
        *,
        token: str,
        quote_version: int,
        idempotency_key: str | None = None,
        correlation_id: str | None = None,
    ) -> PaymentOrder:
        with self.session_factory() as db:
            row = self.sessions.require_by_token(db, token)
            with self.sessions.lock_for(row.id):
                row = db.get(SessionRow, row.id)
                assert row is not None
                state = SessionState(row.state)
                now = self.clock.now()
                printer = self.sessions.printer_for(db, row)
                if printer is None:
                    raise PaymentError("The printer is not configured.", code="printer_unavailable")
                try:
                    queue = self.sessions.gateway.queue_info(printer.queue_name)
                except Exception as exc:
                    raise PaymentError(
                        "The printer is not reachable right now. Ask staff for help.",
                        code="printer_unavailable",
                    ) from exc
                if not queue.available:
                    raise PaymentError(
                        "The printer is not available right now. Ask staff for help.",
                        code="printer_unavailable",
                        details={"reason": queue.unavailable_reason},
                    )

                if state == SessionState.AWAITING_PAYMENT:
                    existing = self._latest_order(db, row.id)
                    deadline = normalize_datetime(existing.deadline_at) if existing else None
                    if existing and existing.state == PaymentState.PENDING.value and deadline and now < deadline:
                        return existing
                    self.sessions.expire_if_due(db, row, reason="payment_start_check")
                    row = db.get(SessionRow, row.id)
                    assert row is not None
                    state = SessionState(row.state)

                if state != SessionState.QUOTED:
                    raise PaymentError(
                        "A current quote is required before payment.",
                        code="quote_required",
                        details={"state": row.state},
                    )
                if int(quote_version) != int(row.quote_version):
                    raise PaymentError("The quote has changed. Review the new quote.", code="quote_stale")
                quote = db.scalar(
                    select(PriceQuote).where(
                        PriceQuote.session_id == row.id,
                        PriceQuote.version == int(quote_version),
                    )
                )
                if quote is None:
                    raise PaymentError("The quote is no longer available.", code="quote_missing")
                if int(row.amount_minor) <= 0:
                    raise PaymentError("The quote total is invalid.", code="quote_amount_invalid")

                key = (idempotency_key or f"{row.id}:quote:{quote_version}").strip()
                if not _IDEMPOTENCY_RE.fullmatch(key):
                    raise PaymentError("Invalid payment idempotency key.", code="idempotency_invalid")
                existing = db.scalar(select(PaymentOrder).where(PaymentOrder.idempotency_key == key))
                if existing is not None:
                    return existing

                self.sessions.invalidate_pending_orders(db, row.id, correlation_id=correlation_id)
                deadline = now + timedelta(seconds=self.config.payment.payment_deadline_seconds)
                order_id = uuid7()
                draft = PaymentOrderDraft(
                    session_id=row.id,
                    order_id=order_id,
                    amount_minor=int(row.amount_minor),
                    currency=row.currency,
                    deadline_at=deadline,
                    idempotency_key=key,
                )
                presentation = self.provider.create_order(draft)
                self._validate_presentation(presentation, draft)
                order = PaymentOrder(
                    id=order_id,
                    session_id=row.id,
                    provider=self.provider.name,
                    provider_reference=presentation.reference,
                    amount_minor=draft.amount_minor,
                    currency=draft.currency,
                    state=PaymentState.PENDING.value,
                    deadline_at=deadline,
                    idempotency_key=key,
                    quote_version=int(quote_version),
                    presentation_json=json.dumps(presentation.to_dict(), separators=(",", ":"), sort_keys=True),
                )
                db.add(order)
                row.payment_deadline = deadline
                self.sessions.transition(
                    db,
                    row,
                    SessionEvent.PAYMENT_CREATED,
                    actor_type=ActorType.CUSTOMER,
                    correlation_id=correlation_id,
                    metadata={
                        "provider": self.provider.name,
                        "amount_minor": draft.amount_minor,
                        "quote_version": int(quote_version),
                    },
                )
                self.audit.record(
                    db,
                    action=AuditAction.PAYMENT_CREATED,
                    actor_type=ActorType.CUSTOMER,
                    session_id=row.id,
                    correlation_id=correlation_id,
                    metadata={
                        "provider": self.provider.name,
                        "amount_minor": draft.amount_minor,
                        "test_mode": self.provider.test_mode,
                    },
                )
                db.commit()
                db.refresh(order)
                return order

    @staticmethod
    def _validate_presentation(presentation: PaymentPresentation, draft: PaymentOrderDraft) -> None:
        if presentation.amount_minor != draft.amount_minor or presentation.currency != draft.currency:
            raise PaymentError("Payment provider returned a mismatched amount.", code="payment_amount_mismatch")
        if not presentation.reference or len(presentation.reference) > 128:
            raise PaymentError("Payment provider returned an invalid reference.", code="payment_reference_invalid")
        if not presentation.qr_content or not presentation.qr_image_data_uri:
            raise PaymentError("Payment provider did not return a QR presentation.", code="payment_qr_missing")

    # -- lookup ----------------------------------------------------------
    @staticmethod
    def _latest_order(db: Session, session_id: str) -> PaymentOrder | None:
        return db.scalar(
            select(PaymentOrder)
            .where(PaymentOrder.session_id == session_id)
            .order_by(PaymentOrder.created_at.desc())
            .limit(1)
        )

    def find_order(self, db: Session, reference: str) -> PaymentOrder | None:
        return db.scalar(select(PaymentOrder).where(PaymentOrder.provider_reference == reference))

    def presentation_for(self, order: PaymentOrder) -> dict[str, Any]:
        try:
            payload = json.loads(order.presentation_json)
        except json.JSONDecodeError:
            payload = {}
        payload.update(
            {
                "provider": order.provider,
                "state": order.state,
                "amountMinor": order.amount_minor,
                "currency": order.currency,
                "deadlineAt": normalize_datetime(order.deadline_at).isoformat() if normalize_datetime(order.deadline_at) else None,
                "testMode": order.provider == "mock",
            }
        )
        return payload

    # -- the single confirmation path -----------------------------------
    def ingest_payment_event(
        self,
        *,
        provider_name: str,
        provider_reference: str,
        event_ref: str,
        outcome: PaymentOutcome,
        verified: bool,
        amount_minor: int | None = None,
        correlation_id: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        if provider_name != self.provider.name:
            raise PaymentError("Payment provider mismatch.", code="provider_mismatch")
        if not event_ref or len(event_ref) > 128:
            raise PaymentError("Invalid payment event reference.", code="event_ref_invalid")
        with self.session_factory() as db:
            order = self.find_order(db, provider_reference)
            if order is None:
                raise SessionNotFound("Payment reference not found.")
            with self.sessions.lock_for(order.session_id):
                order = db.get(PaymentOrder, order.id)
                assert order is not None
                row = db.get(SessionRow, order.session_id)
                assert row is not None
                now = self.clock.now()

                duplicate = db.scalar(
                    select(PaymentEvent).where(PaymentEvent.provider_event_ref == event_ref)
                )
                if duplicate is not None:
                    self.audit.record(
                        db,
                        action=AuditAction.PAYMENT_DUPLICATE,
                        actor_type=ActorType.PAYMENT_PROVIDER,
                        session_id=row.id,
                        correlation_id=correlation_id,
                        metadata={"outcome": duplicate.outcome},
                    )
                    db.commit()
                    return {
                        "accepted": True,
                        "duplicate": True,
                        "outcome": duplicate.outcome,
                        "sessionState": row.state,
                    }

                if not verified:
                    self._record_event(
                        db,
                        order,
                        event_ref,
                        verification_state="INVALID",
                        outcome=PaymentOutcome.INVALID,
                    )
                    db.commit()
                    return {
                        "accepted": False,
                        "duplicate": False,
                        "outcome": PaymentOutcome.INVALID.value,
                        "sessionState": row.state,
                    }

                if amount_minor is not None and int(amount_minor) != int(order.amount_minor):
                    self._record_event(
                        db,
                        order,
                        event_ref,
                        verification_state="INVALID",
                        outcome=PaymentOutcome.INVALID,
                    )
                    db.commit()
                    return {
                        "accepted": False,
                        "duplicate": False,
                        "outcome": PaymentOutcome.INVALID.value,
                        "sessionState": row.state,
                    }

                if outcome == PaymentOutcome.PENDING:
                    self._record_event(db, order, event_ref, verification_state="VERIFIED", outcome=outcome)
                    db.commit()
                    return {
                        "accepted": True,
                        "duplicate": False,
                        "outcome": outcome.value,
                        "sessionState": row.state,
                    }

                if outcome == PaymentOutcome.SUCCESS:
                    return self._handle_success(
                        db,
                        order=order,
                        row=row,
                        event_ref=event_ref,
                        now=now,
                        correlation_id=correlation_id,
                    )

                if outcome == PaymentOutcome.FAILURE:
                    return self._handle_failure(
                        db,
                        order=order,
                        row=row,
                        event_ref=event_ref,
                        now=now,
                        correlation_id=correlation_id,
                    )

                self._record_event(db, order, event_ref, verification_state="VERIFIED", outcome=outcome)
                db.commit()
                return {
                    "accepted": True,
                    "duplicate": False,
                    "outcome": outcome.value,
                    "sessionState": row.state,
                }

    def _handle_success(
        self,
        db: Session,
        *,
        order: PaymentOrder,
        row: SessionRow,
        event_ref: str,
        now: datetime,
        correlation_id: str | None,
    ) -> dict[str, Any]:
        # Already confirmed (possibly by a different provider event ref): never
        # enqueue a second release.
        if order.state in {PaymentState.PAID.value, PaymentState.LATE_PAID.value} or SessionState(
            row.state
        ) in {
            SessionState.PAID,
            SessionState.QUEUED,
            SessionState.SUBMITTED,
            SessionState.PRINTING,
            SessionState.COMPLETED,
        }:
            self._record_event(
                db,
                order,
                event_ref,
                verification_state="VERIFIED",
                outcome=PaymentOutcome.SUCCESS,
            )
            self.audit.record(
                db,
                action=AuditAction.PAYMENT_DUPLICATE,
                actor_type=ActorType.PAYMENT_PROVIDER,
                session_id=row.id,
                correlation_id=correlation_id,
                metadata={"reason": "already_confirmed"},
            )
            db.commit()
            return {
                "accepted": True,
                "duplicate": True,
                "outcome": PaymentOutcome.SUCCESS.value,
                "sessionState": row.state,
            }

        deadline = normalize_datetime(order.deadline_at)
        session_deadline = normalize_datetime(row.payment_deadline)
        on_time = (
            order.state == PaymentState.PENDING.value
            and SessionState(row.state) == SessionState.AWAITING_PAYMENT
            and deadline is not None
            and now < deadline
            and (session_deadline is None or now < session_deadline)
        )
        if on_time:
            order.state = PaymentState.PAID.value
            order.paid_at = now
            order.updated_at = now
            row.paid_at = now
            self._record_event(
                db,
                order,
                event_ref,
                verification_state="VERIFIED",
                outcome=PaymentOutcome.SUCCESS,
            )
            self.sessions.transition(
                db,
                row,
                SessionEvent.PAYMENT_SUCCEEDED,
                actor_type=ActorType.PAYMENT_PROVIDER,
                correlation_id=correlation_id,
                metadata={"amount_minor": order.amount_minor, "provider": order.provider},
            )
            self.sessions.transition(
                db,
                row,
                SessionEvent.RELEASE_ENQUEUED,
                actor_type=ActorType.SYSTEM,
                correlation_id=correlation_id,
                metadata={"amount_minor": order.amount_minor},
            )
            self.audit.record(
                db,
                action=AuditAction.PAYMENT_SUCCEEDED,
                actor_type=ActorType.PAYMENT_PROVIDER,
                session_id=row.id,
                correlation_id=correlation_id,
                metadata={"amount_minor": order.amount_minor, "test_mode": order.provider == "mock"},
            )
            self.audit.record(
                db,
                action=AuditAction.RELEASE_ENQUEUED,
                actor_type=ActorType.SYSTEM,
                session_id=row.id,
                correlation_id=correlation_id,
                metadata={"amount_minor": order.amount_minor},
            )
            db.commit()
            return {
                "accepted": True,
                "duplicate": False,
                "outcome": PaymentOutcome.SUCCESS.value,
                "sessionState": row.state,
            }

        # Late or ambiguous success: never auto-print or auto-refund.
        order.state = PaymentState.LATE_PAID.value
        order.paid_at = now
        order.updated_at = now
        self._record_event(
            db,
            order,
            event_ref,
            verification_state="VERIFIED",
            outcome=PaymentOutcome.SUCCESS,
        )
        try:
            self.sessions.transition(
                db,
                row,
                SessionEvent.PAYMENT_LATE,
                actor_type=ActorType.PAYMENT_PROVIDER,
                correlation_id=correlation_id,
                metadata={"amount_minor": order.amount_minor, "reason": "late_success"},
                failure_code="payment_review",
            )
        except InvalidTransition:
            row.failure_code = "payment_review"
        self.audit.record(
            db,
            action=AuditAction.PAYMENT_LATE,
            actor_type=ActorType.PAYMENT_PROVIDER,
            session_id=row.id,
            correlation_id=correlation_id,
            metadata={"amount_minor": order.amount_minor, "reason": "late_success"},
        )
        db.commit()
        self.spool.delete_session(row.id)
        return {
            "accepted": True,
            "duplicate": False,
            "outcome": PaymentOutcome.SUCCESS.value,
            "sessionState": row.state,
            "requiresReview": True,
        }

    def _handle_failure(
        self,
        db: Session,
        *,
        order: PaymentOrder,
        row: SessionRow,
        event_ref: str,
        now: datetime,
        correlation_id: str | None,
    ) -> dict[str, Any]:
        self._record_event(
            db,
            order,
            event_ref,
            verification_state="VERIFIED",
            outcome=PaymentOutcome.FAILURE,
        )
        if order.state == PaymentState.PENDING.value:
            order.state = PaymentState.FAILED.value
            order.updated_at = now
        if SessionState(row.state) == SessionState.AWAITING_PAYMENT:
            self.sessions.transition(
                db,
                row,
                SessionEvent.PAYMENT_FAILED,
                actor_type=ActorType.PAYMENT_PROVIDER,
                correlation_id=correlation_id,
                metadata={"amount_minor": order.amount_minor},
            )
            self.audit.record(
                db,
                action=AuditAction.PAYMENT_FAILED,
                actor_type=ActorType.PAYMENT_PROVIDER,
                session_id=row.id,
                correlation_id=correlation_id,
                metadata={"amount_minor": order.amount_minor},
            )
        db.commit()
        if spool_must_be_deleted(row.state):
            self.spool.delete_session(row.id)
        return {
            "accepted": True,
            "duplicate": False,
            "outcome": PaymentOutcome.FAILURE.value,
            "sessionState": row.state,
        }

    @staticmethod
    def _record_event(
        db: Session,
        order: PaymentOrder,
        event_ref: str,
        *,
        verification_state: str,
        outcome: PaymentOutcome,
    ) -> PaymentEvent:
        event = PaymentEvent(
            id=uuid7(),
            payment_order_id=order.id,
            provider_event_ref=event_ref,
            verification_state=verification_state,
            outcome=outcome.value,
        )
        db.add(event)
        return event

    # -- operator/read helpers ------------------------------------------
    def order_payload(self, order: PaymentOrder) -> dict[str, Any]:
        return self.presentation_for(order)
