from __future__ import annotations

import pytest

from print_host.domain.enums import SessionState
from print_host.domain.errors import InvalidTransition
from print_host.domain.state_machine import (
    SessionEvent,
    allowed_events,
    is_paid,
    is_terminal,
    spool_must_be_deleted,
    target_state,
)


def test_happy_path_transitions() -> None:
    path = [
        (SessionState.DRAFT, SessionEvent.QUOTE_CREATED, SessionState.QUOTED),
        (SessionState.QUOTED, SessionEvent.PAYMENT_CREATED, SessionState.AWAITING_PAYMENT),
        (SessionState.AWAITING_PAYMENT, SessionEvent.PAYMENT_SUCCEEDED, SessionState.PAID),
        (SessionState.PAID, SessionEvent.RELEASE_ENQUEUED, SessionState.QUEUED),
        (SessionState.QUEUED, SessionEvent.RELEASE_ACCEPTED, SessionState.SUBMITTED),
        (SessionState.SUBMITTED, SessionEvent.CUPS_PROCESSING, SessionState.PRINTING),
        (SessionState.PRINTING, SessionEvent.ALL_COMPLETE, SessionState.COMPLETED),
    ]
    for source, event, expected in path:
        assert target_state(source, event) == expected


def test_payment_cannot_be_confirmed_before_an_order_exists() -> None:
    with pytest.raises(InvalidTransition):
        target_state(SessionState.QUOTED, SessionEvent.PAYMENT_SUCCEEDED)
    with pytest.raises(InvalidTransition):
        target_state(SessionState.DRAFT, SessionEvent.PAYMENT_SUCCEEDED)


def test_cancel_and_expiry_only_apply_before_printing_starts() -> None:
    for state in (SessionState.DRAFT, SessionState.QUOTED, SessionState.AWAITING_PAYMENT):
        assert target_state(state, SessionEvent.CANCEL) == SessionState.CANCELLED
        assert target_state(state, SessionEvent.EXPIRE) == SessionState.EXPIRED
    for state in (SessionState.PAID, SessionState.QUEUED, SessionState.SUBMITTED, SessionState.PRINTING):
        with pytest.raises(InvalidTransition):
            target_state(state, SessionEvent.CANCEL)
        with pytest.raises(InvalidTransition):
            target_state(state, SessionEvent.EXPIRE)


def test_late_payment_holds_instead_of_printing() -> None:
    for state in (
        SessionState.AWAITING_PAYMENT,
        SessionState.PAYMENT_FAILED,
        SessionState.EXPIRED,
        SessionState.CANCELLED,
    ):
        assert target_state(state, SessionEvent.PAYMENT_LATE) == SessionState.PAYMENT_REQUIRES_REVIEW
    with pytest.raises(InvalidTransition):
        target_state(SessionState.COMPLETED, SessionEvent.PAYMENT_LATE)


def test_operator_hold_and_reconcile_are_bounded() -> None:
    for state in (
        SessionState.PAID,
        SessionState.QUEUED,
        SessionState.SUBMITTED,
        SessionState.PRINTING,
        SessionState.PRINT_FAILED,
        SessionState.PAYMENT_REQUIRES_REVIEW,
    ):
        assert target_state(state, SessionEvent.OPERATOR_HOLD) == SessionState.OPERATOR_HOLD
    assert target_state(SessionState.OPERATOR_HOLD, SessionEvent.OPERATOR_RECONCILE) == SessionState.RECONCILED
    with pytest.raises(InvalidTransition):
        target_state(SessionState.COMPLETED, SessionEvent.OPERATOR_HOLD)


def test_terminal_and_spool_deletion_sets() -> None:
    assert is_terminal(SessionState.COMPLETED)
    assert is_terminal(SessionState.CANCELLED)
    assert is_terminal(SessionState.EXPIRED)
    assert is_terminal(SessionState.PAYMENT_FAILED)
    assert is_terminal(SessionState.RECONCILED)
    assert not is_terminal(SessionState.PAYMENT_REQUIRES_REVIEW)
    assert not is_terminal(SessionState.PRINT_FAILED)

    for state in (
        SessionState.COMPLETED,
        SessionState.CANCELLED,
        SessionState.EXPIRED,
        SessionState.PAYMENT_FAILED,
        SessionState.PAYMENT_REQUIRES_REVIEW,
        SessionState.OPERATOR_HOLD,
        SessionState.RECONCILED,
    ):
        assert spool_must_be_deleted(state)


def test_paid_sessions_are_recognised() -> None:
    for state in (
        SessionState.PAID,
        SessionState.QUEUED,
        SessionState.SUBMITTED,
        SessionState.PRINTING,
        SessionState.COMPLETED,
    ):
        assert is_paid(state)
    for state in (SessionState.DRAFT, SessionState.QUOTED, SessionState.AWAITING_PAYMENT):
        assert not is_paid(state)


def test_allowed_events_is_sorted_and_state_specific() -> None:
    events = allowed_events(SessionState.AWAITING_PAYMENT)
    assert events == sorted(events)
    assert SessionEvent.CANCEL in events
    assert SessionEvent.PAYMENT_SUCCEEDED in events
    assert SessionEvent.RELEASE_ENQUEUED not in events
