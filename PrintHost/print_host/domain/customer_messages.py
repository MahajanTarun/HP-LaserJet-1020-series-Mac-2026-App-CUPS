"""Customer-facing outcome messages and refund guidance.

The status payload exposes one structured notice.  It is deliberately built
server-side so every terminal/error path has consistent wording, and it never
contains document details or payment credentials.
"""

from __future__ import annotations

from typing import Any

from .enums import SessionState
from .pricing import format_minor

REFUND_WINDOW_HOURS = 24
_PAID_STATES = {
    SessionState.PAID,
    SessionState.QUEUED,
    SessionState.SUBMITTED,
    SessionState.PRINTING,
    SessionState.COMPLETED,
}


def _refund(amount_minor: int, currency: str) -> dict[str, Any]:
    amount = max(int(amount_minor or 0), 0)
    if amount:
        message = (
            f"In case of any payment is done, a full refund of {format_minor(amount, currency)} "
            f"will be completed within {REFUND_WINDOW_HOURS} hours. If no deduction was made "
            "from your account, nothing was charged."
        )
    else:
        message = (
            "No amount should have been charged. In case of any payment is done or debited "
            f"from your account, a full refund will be completed within {REFUND_WINDOW_HOURS} hours."
        )
    return {
        "applies": True,
        "amountMinor": amount,
        "displayAmount": format_minor(amount, currency) if amount else None,
        "currency": currency,
        "windowHours": REFUND_WINDOW_HOURS,
        "message": message,
    }


def customer_notice(
    state: SessionState | str,
    *,
    amount_minor: int = 0,
    currency: str = "INR",
    paid: bool = False,
    failure_code: str | None = None,
) -> dict[str, Any] | None:
    """Return a safe notice for a customer-visible session state."""
    try:
        value = SessionState(str(state))
    except ValueError:
        return None

    if value in {
        SessionState.DRAFT,
        SessionState.QUOTED,
        SessionState.AWAITING_PAYMENT,
        SessionState.PAID,
        SessionState.QUEUED,
        SessionState.SUBMITTED,
        SessionState.PRINTING,
    }:
        return None

    if value == SessionState.COMPLETED:
        return {
            "tone": "ok",
            "title": "Print complete",
            "message": "Your documents were printed and removed from this host's private spool.",
            "refund": None,
            "retryable": False,
            "action": "start_new",
        }

    if value == SessionState.CANCELLED:
        return {
            "tone": "info",
            "title": "Session cancelled",
            "message": "The session was cancelled before printing. No print job was created.",
            "refund": {
                "applies": False,
                "amountMinor": 0,
                "displayAmount": None,
                "currency": currency,
                "windowHours": REFUND_WINDOW_HOURS,
                "message": "Nothing was charged for a session cancelled before payment.",
            },
            "retryable": True,
            "action": "start_new",
        }

    if value == SessionState.PAYMENT_FAILED:
        return {
            "tone": "error",
            "title": "Payment did not complete",
            "message": (
                "The payment was declined or could not be confirmed. No print job was sent "
                "to the printer."
            ),
            "refund": _refund(amount_minor, currency),
            "retryable": True,
            "action": "start_new",
        }

    if value == SessionState.EXPIRED:
        return {
            "tone": "warn",
            "title": "Payment time expired",
            "message": (
                "The payment window ended before confirmation. No print job was sent to the "
                "printer, and this session cannot print automatically."
            ),
            "refund": _refund(amount_minor, currency),
            "retryable": True,
            "action": "start_new",
        }

    if value == SessionState.PAYMENT_REQUIRES_REVIEW:
        return {
            "tone": "warn",
            "title": "Payment is being checked",
            "message": (
                "The payment confirmation arrived late or could not be verified automatically. "
                "No print job was released. Do not pay again for this session."
            ),
            "refund": _refund(amount_minor, currency),
            "retryable": False,
            "action": "contact_operator",
        }

    if value == SessionState.PRINT_FAILED:
        return {
            "tone": "error",
            "title": "Printing could not be completed",
            "message": (
                "Your payment was received, but the printer could not complete the job. "
                "No automatic reprint will run because the document has been removed."
            ),
            "refund": _refund(amount_minor, currency),
            "retryable": False,
            "action": "contact_operator",
        }

    if value == SessionState.OPERATOR_HOLD:
        paid_hold = paid or amount_minor > 0
        return {
            "tone": "warn",
            "title": "Staff assistance needed",
            "message": (
                "This print is on hold with staff. Do not pay again for this session. "
                "Show this page to the operator."
            ),
            "refund": _refund(amount_minor, currency) if paid_hold else None,
            "retryable": False,
            "action": "contact_operator",
        }

    if value == SessionState.RECONCILED:
        return {
            "tone": "info",
            "title": "Session resolved",
            "message": (
                "The operator recorded a resolution for this session. No further automatic "
                "printing will occur."
            ),
            "refund": (
                {
                    **_refund(amount_minor, currency),
                    "message": (
                        "In case of any payment is done, any refund due will be completed within "
                        f"{REFUND_WINDOW_HOURS} hours. Ask staff if you need it sooner."
                    ),
                }
                if paid or amount_minor > 0
                else None
            ),
            "retryable": True,
            "action": "start_new",
        }

    if value in _PAID_STATES:
        return None
    return None
