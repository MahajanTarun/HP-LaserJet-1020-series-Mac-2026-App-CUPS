"""Public, token-free summary for the appliance display.

The screen endpoint deliberately returns only queue/status metadata. It never
returns session tokens, document names, paths, previews, or content.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..domain.enums import SessionState
from ..persistence.database import normalize_datetime
from ..persistence.orm import DocumentManifest, PrintSubmission, SessionRow
from ..services.context import AppContext
from .dependencies import get_ctx, get_db, rate_limit

router = APIRouter()

_ACTIVE = {
    SessionState.DRAFT.value,
    SessionState.QUOTED.value,
    SessionState.AWAITING_PAYMENT.value,
    SessionState.PAID.value,
    SessionState.QUEUED.value,
    SessionState.SUBMITTED.value,
    SessionState.PRINTING.value,
    SessionState.PAYMENT_REQUIRES_REVIEW.value,
    SessionState.PRINT_FAILED.value,
    SessionState.OPERATOR_HOLD.value,
}
_PRINTING = {
    SessionState.PAID.value,
    SessionState.QUEUED.value,
    SessionState.SUBMITTED.value,
    SessionState.PRINTING.value,
}
_CUSTOMER = {
    SessionState.DRAFT.value,
    SessionState.QUOTED.value,
    SessionState.AWAITING_PAYMENT.value,
}
_ATTENTION = {
    SessionState.PAYMENT_REQUIRES_REVIEW.value,
    SessionState.PRINT_FAILED.value,
    SessionState.OPERATOR_HOLD.value,
}
_TERMINAL = {
    SessionState.COMPLETED.value,
    SessionState.CANCELLED.value,
    SessionState.EXPIRED.value,
    SessionState.PAYMENT_FAILED.value,
    SessionState.RECONCILED.value,
}
_QUEUE_PRIORITY = {
    SessionState.PRINTING.value: 0,
    SessionState.SUBMITTED.value: 1,
    SessionState.QUEUED.value: 2,
    SessionState.PAID.value: 3,
    SessionState.AWAITING_PAYMENT.value: 4,
    SessionState.QUOTED.value: 5,
    SessionState.DRAFT.value: 6,
    SessionState.PAYMENT_REQUIRES_REVIEW.value: 7,
    SessionState.PRINT_FAILED.value: 8,
    SessionState.OPERATOR_HOLD.value: 9,
}


def _iso(value) -> str | None:
    normalized = normalize_datetime(value)
    return normalized.isoformat() if normalized else None


def _queue_timestamp(row: SessionRow) -> float:
    """Use the durable queue-entry/status time for paid work, creation for drafts."""
    value = row.updated_at if row.state in _PRINTING else row.created_at
    normalized = normalize_datetime(value)
    return normalized.timestamp() if normalized else 0.0


def _summary(ctx: AppContext, db: Session, row: SessionRow) -> dict[str, Any]:
    settings = ctx.sessions.get_settings(db, row)
    document_count = db.scalar(
        select(func.count(DocumentManifest.id)).where(DocumentManifest.session_id == row.id)
    )
    page_count = db.scalar(
        select(func.coalesce(func.sum(DocumentManifest.page_count), 0)).where(
            DocumentManifest.session_id == row.id,
            DocumentManifest.validation_state == "ACCEPTED",
        )
    )
    submissions = list(
        db.scalars(select(PrintSubmission).where(PrintSubmission.session_id == row.id))
    )
    return {
        "code": row.display_code or row.id[:8],
        "state": row.state,
        "entryPoint": row.entry_point,
        "documentCount": int(document_count or 0),
        "pageCount": int(page_count or 0),
        "copies": settings.copies,
        "media": settings.media,
        "color": settings.color,
        "pageRange": settings.page_range,
        "amountMinor": int(row.amount_minor or 0),
        "currency": row.currency,
        "paymentDeadline": _iso(row.payment_deadline),
        "printProgress": {
            "total": len(submissions),
            "submitted": sum(1 for item in submissions if item.state == "SUBMITTED"),
            "printing": sum(1 for item in submissions if item.state == "PRINTING"),
            "completed": sum(1 for item in submissions if item.state == "COMPLETED"),
            "failed": sum(1 for item in submissions if item.state in {"FAILED", "UNKNOWN"}),
        },
        "failureCode": row.failure_code,
        "createdAt": _iso(row.created_at),
        "updatedAt": _iso(row.updated_at),
    }


@router.get("/api/v1/screen")
def screen_status(
    request: Request,
    ctx: AppContext = Depends(get_ctx),
    db: Session = Depends(get_db),
) -> JSONResponse:
    rate_limit(request, "screen", 120)
    now = ctx.clock.now()
    active = list(
        db.scalars(
            select(SessionRow)
            .where(SessionRow.state.in_(_ACTIVE))
            .order_by(SessionRow.updated_at.desc())
            .limit(50)
        )
    )
    queue_rows = sorted(
        active,
        key=lambda row: (
            _QUEUE_PRIORITY.get(row.state, 99),
            _queue_timestamp(row),
        ),
    )
    current_candidates = [row for row in active if row.state in _PRINTING]
    progress_candidates = [row for row in active if row.state in _CUSTOMER]
    attention_candidates = [row for row in active if row.state in _ATTENTION]
    current_row = (
        min(
            current_candidates,
            key=lambda row: (
                _QUEUE_PRIORITY.get(row.state, 99),
                _queue_timestamp(row),
            ),
        )
        if current_candidates
        else min(progress_candidates, key=_queue_timestamp)
        if progress_candidates
        else min(attention_candidates, key=_queue_timestamp)
        if attention_candidates
        else None
    )
    queue = [_summary(ctx, db, row) for row in queue_rows[:10]]
    current = _summary(ctx, db, current_row) if current_row is not None else None

    recent_rows = list(
        db.scalars(
            select(SessionRow)
            .where(
                SessionRow.state.in_(_TERMINAL),
                SessionRow.updated_at >= now - timedelta(seconds=60),
            )
            .order_by(SessionRow.updated_at.desc())
            .limit(1)
        )
    )
    recent = _summary(ctx, db, recent_rows[0]) if recent_rows else None
    paid_queue = sum(
        1 for row in active if row.state in {"PAID", "QUEUED", "SUBMITTED", "PRINTING"}
    )
    return JSONResponse(
        {
            "serverNow": now.isoformat(),
            "printer": ctx.printer_status(),
            "current": current,
            "queue": queue,
            "recent": recent,
            "counts": {"active": len(active), "paidQueue": paid_queue},
        },
        headers={"Cache-Control": "no-store"},
    )
