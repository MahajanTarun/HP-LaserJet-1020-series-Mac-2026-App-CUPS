"""The single, database-enforced session transition table.

Only transitions listed here are allowed.  Every transition is performed inside
one database transaction by ``SessionService`` which also writes an audit event
and increments the optimistic ``version`` column.
"""

from __future__ import annotations

from dataclasses import dataclass

from .enums import SessionState
from .errors import InvalidTransition

S = SessionState


class SessionEvent:
    CREATE = "session.create"
    DOCUMENT_ACCEPTED = "document.accepted"
    DOCUMENT_REMOVED = "document.removed"
    SETTINGS_UPDATED = "settings.updated"
    QUOTE_CREATED = "quote.created"
    PAYMENT_CREATED = "payment.created"
    PAYMENT_SUCCEEDED = "payment.succeeded"
    PAYMENT_FAILED = "payment.failed"
    PAYMENT_LATE = "payment.late_success"
    REVIEW_REQUIRED = "payment.review_required"
    RELEASE_ENQUEUED = "release.enqueued"
    RELEASE_ACCEPTED = "release.accepted"
    CUPS_PROCESSING = "cups.processing"
    ALL_COMPLETE = "print.completed"
    TERMINAL_ERROR = "print.failed"
    OPERATOR_HOLD = "session.operator_hold"
    OPERATOR_RECONCILE = "session.operator_reconcile"
    CANCEL = "session.cancel"
    EXPIRE = "session.expire"


@dataclass(frozen=True)
class TransitionRule:
    event: str
    sources: frozenset[SessionState]
    target: SessionState
    description: str


_RULES: tuple[TransitionRule, ...] = (
    TransitionRule(SessionEvent.DOCUMENT_ACCEPTED, frozenset({S.DRAFT}), S.DRAFT, "document added to draft"),
    TransitionRule(SessionEvent.DOCUMENT_REMOVED, frozenset({S.DRAFT}), S.DRAFT, "document removed from draft"),
    TransitionRule(SessionEvent.SETTINGS_UPDATED, frozenset({S.DRAFT, S.QUOTED}), S.DRAFT, "settings saved"),
    TransitionRule(SessionEvent.QUOTE_CREATED, frozenset({S.DRAFT, S.QUOTED}), S.QUOTED, "quote locked"),
    TransitionRule(SessionEvent.PAYMENT_CREATED, frozenset({S.QUOTED}), S.AWAITING_PAYMENT, "payment order created"),
    TransitionRule(SessionEvent.PAYMENT_SUCCEEDED, frozenset({S.AWAITING_PAYMENT}), S.PAID, "verified payment success"),
    TransitionRule(SessionEvent.RELEASE_ENQUEUED, frozenset({S.PAID}), S.QUEUED, "release queued"),
    TransitionRule(SessionEvent.RELEASE_ACCEPTED, frozenset({S.QUEUED}), S.SUBMITTED, "CUPS job submitted"),
    TransitionRule(SessionEvent.CUPS_PROCESSING, frozenset({S.SUBMITTED}), S.PRINTING, "CUPS job processing"),
    TransitionRule(SessionEvent.ALL_COMPLETE, frozenset({S.SUBMITTED, S.PRINTING}), S.COMPLETED, "print completed"),
    TransitionRule(SessionEvent.TERMINAL_ERROR, frozenset({S.QUEUED, S.SUBMITTED, S.PRINTING}), S.PRINT_FAILED, "terminal CUPS error"),
    TransitionRule(SessionEvent.OPERATOR_HOLD, frozenset({S.PAID, S.PRINT_FAILED, S.PAYMENT_REQUIRES_REVIEW, S.QUEUED, S.SUBMITTED, S.PRINTING}), S.OPERATOR_HOLD, "held for operator"),
    TransitionRule(SessionEvent.PAYMENT_FAILED, frozenset({S.AWAITING_PAYMENT}), S.PAYMENT_FAILED, "verified payment failure"),
    TransitionRule(SessionEvent.PAYMENT_LATE, frozenset({S.AWAITING_PAYMENT, S.PAYMENT_FAILED, S.EXPIRED, S.CANCELLED}), S.PAYMENT_REQUIRES_REVIEW, "late success"),
    TransitionRule(SessionEvent.REVIEW_REQUIRED, frozenset({S.AWAITING_PAYMENT, S.PAYMENT_FAILED, S.EXPIRED}), S.PAYMENT_REQUIRES_REVIEW, "ambiguous payment"),
    TransitionRule(SessionEvent.CANCEL, frozenset({S.DRAFT, S.QUOTED, S.AWAITING_PAYMENT}), S.CANCELLED, "customer cancelled"),
    TransitionRule(SessionEvent.EXPIRE, frozenset({S.DRAFT, S.QUOTED, S.AWAITING_PAYMENT}), S.EXPIRED, "deadline elapsed"),
    TransitionRule(SessionEvent.OPERATOR_RECONCILE, frozenset({S.PAYMENT_REQUIRES_REVIEW, S.OPERATOR_HOLD, S.PRINT_FAILED}), S.RECONCILED, "operator resolution recorded"),
)

RULES_BY_EVENT: dict[str, tuple[TransitionRule, ...]] = {}
for _rule in _RULES:
    RULES_BY_EVENT[_rule.event] = RULES_BY_EVENT.get(_rule.event, ()) + (_rule,)


def target_state(current: SessionState | str, event: str) -> SessionState:
    source = SessionState(str(current))
    for rule in RULES_BY_EVENT.get(event, ()):
        if source in rule.sources:
            return rule.target
    raise InvalidTransition(
        f"Event {event} is not allowed from state {source.value}.",
        details={"state": source.value, "event": event},
    )


def allowed_events(current: SessionState | str) -> list[str]:
    source = SessionState(str(current))
    return sorted(event for event, rules in RULES_BY_EVENT.items() if any(source in rule.sources for rule in rules))


def is_terminal(state: SessionState | str) -> bool:
    return SessionState(str(state)) in {
        S.COMPLETED,
        S.CANCELLED,
        S.EXPIRED,
        S.PAYMENT_FAILED,
        S.RECONCILED,
    }


def spool_must_be_deleted(state: SessionState | str) -> bool:
    return SessionState(str(state)) in {
        S.COMPLETED,
        S.CANCELLED,
        S.EXPIRED,
        S.PAYMENT_FAILED,
        S.PAYMENT_REQUIRES_REVIEW,
        S.OPERATOR_HOLD,
        S.RECONCILED,
    }


def is_paid(state: SessionState | str) -> bool:
    return SessionState(str(state)) in {
        S.PAID,
        S.QUEUED,
        S.SUBMITTED,
        S.PRINTING,
        S.COMPLETED,
    }
