from __future__ import annotations

import html
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from ..config import AppConfig
from ..persistence.database import normalize_datetime
from ..services.context import AppContext
from ..services.payment_service import PaymentService
from .dependencies import correlation_id, get_ctx, get_db, rate_limit
from .schemas import PaymentCreate

router = APIRouter()
webhook_router = APIRouter()


@router.post("/api/v1/sessions/{token}/payment")
def create_payment(
    token: str,
    payload: PaymentCreate,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    rate_limit(request, "payment", ctx.config.security.payment_per_minute)
    order = ctx.payments.create_payment(
        token=token,
        quote_version=payload.quoteVersion,
        idempotency_key=payload.idempotencyKey,
        correlation_id=correlation_id(request),
    )
    presentation = ctx.payments.presentation_for(order)
    status = ctx.sessions.get_status(token)
    body = {
        "paymentReference": presentation.get("reference"),
        "provider": presentation.get("provider"),
        "amountMinor": presentation.get("amountMinor"),
        "currency": presentation.get("currency"),
        "deadlineAt": presentation.get("deadlineAt"),
        "qrContent": presentation.get("qrContent"),
        "qrImageDataUrl": presentation.get("qrImageDataUrl"),
        "url": presentation.get("url"),
        "instructions": presentation.get("instructions"),
        "testMode": presentation.get("testMode"),
        "sessionState": status.get("state"),
        "session": status,
    }
    response = JSONResponse(body, headers={"Cache-Control": "no-store"})
    return response


@router.get("/mock-pay/{reference}")
def mock_pay_page(
    reference: str,
    ctx: AppContext = Depends(get_ctx),
    db: Session = Depends(get_db),
) -> HTMLResponse:
    if ctx.payments.provider.name != "mock":
        raise HTTPException(status_code=404)
    order = ctx.payments.find_order(db, reference)
    if order is None:
        raise HTTPException(status_code=404)
    provider = ctx.payments.provider
    deadline = normalize_datetime(order.deadline_at)
    now = ctx.clock.now()
    expired = (deadline is not None and now >= deadline) or order.state in {"EXPIRED", "INVALIDATED"}
    signatures = {}
    if not expired and order.state == "PENDING":
        signatures = {
            action: provider.action_signature(reference, action)  # type: ignore[attr-defined]
            for action in ("success", "fail", "pending")
        }
    html_page = _render_mock_page(
        config=ctx.config,
        order=order,
        signatures=signatures,
        duplicate=False,
        message="This payment window has expired and the link has been disabled." if expired else None,
        now=now,
    )
    return HTMLResponse(html_page, headers={"Cache-Control": "no-store"})


@router.post("/internal/mock-payment/{reference}/event")
def mock_payment_event(
    reference: str,
    request: Request,
    action: str = Form(...),
    signature: str = Form(...),
    ctx: AppContext = Depends(get_ctx),
    db: Session = Depends(get_db),
):
    if ctx.payments.provider.name != "mock":
        raise HTTPException(status_code=404)
    rate_limit(request, "mock_payment", 60)
    provider = ctx.payments.provider
    order = ctx.payments.find_order(db, reference)
    if order is None:
        raise HTTPException(status_code=404)
    if action not in {"success", "fail", "pending"} or not provider.verify_action(  # type: ignore[attr-defined]
        reference, action, signature
    ):
        return HTMLResponse(
            _render_mock_page(
                config=ctx.config,
                order=order,
                signatures={},
                duplicate=False,
                message="The test-payment signature was invalid. Reload the test page.",
            ),
            status_code=403,
            headers={"Cache-Control": "no-store"},
        )
    event = provider.event_for_action(reference, action)  # type: ignore[attr-defined]
    ctx.payments.ingest_payment_event(
        provider_name="mock",
        provider_reference=reference,
        event_ref=event.event_ref,
        outcome=event.outcome,
        verified=True,
        correlation_id=correlation_id(request),
        note="mock_test_page",
    )
    redirect = RedirectResponse(url=f"/mock-pay/{reference}", status_code=303)
    redirect.headers["Cache-Control"] = "no-store"
    return redirect


@webhook_router.post("/webhooks/{provider}")
def payment_webhook(
    provider: str,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    if provider != ctx.config.payment.provider:
        raise HTTPException(status_code=404)
    if provider == "mock":
        # Mock payments never accept an external callback.
        raise HTTPException(status_code=404)
    # Live provider webhooks remain disabled until the production integration
    # and signature verification are supplied and reviewed.
    raise HTTPException(status_code=503, detail="Payment webhooks are not enabled.")


def _render_mock_page(
    *,
    config: AppConfig,
    order,
    signatures: dict[str, str],
    duplicate: bool,
    message: str | None,
    now: datetime | None = None,
) -> str:
    state = order.state
    deadline = normalize_datetime(order.deadline_at)
    if now is None:
        now = datetime.now(timezone.utc)
    expired = (deadline is not None and now >= deadline) or state in {"EXPIRED", "INVALIDATED"}
    pending = state == "PENDING" and not expired and bool(signatures)
    amount = f"{order.currency} {(order.amount_minor / 100):.2f}"
    state_note = {
        "PENDING": "Waiting for your test choice." if not expired else "This payment window has expired. The link has been disabled to prevent accidental payment.",
        "PAID": "This test payment was marked successful.",
        "LATE_PAID": "This test payment arrived after the deadline and needs review.",
        "FAILED": "This test payment was marked failed.",
        "EXPIRED": "This payment window has expired. The link has been disabled to prevent accidental payment.",
        "INVALIDATED": "This payment window was invalidated.",
    }.get(state, "This test payment is closed.")
    forms = ""
    if pending:
        forms = f"""
        <form method="post" action="/internal/mock-payment/{html.escape(order.provider_reference)}/event" class="mock-actions">
          <input type="hidden" name="signature" value="{html.escape(signatures['success'])}">
          <button class="button primary" name="action" value="success">Simulate success</button>
        </form>
        <form method="post" action="/internal/mock-payment/{html.escape(order.provider_reference)}/event" class="mock-actions">
          <input type="hidden" name="signature" value="{html.escape(signatures['fail'])}">
          <button class="button danger" name="action" value="fail">Simulate failure</button>
        </form>
        <form method="post" action="/internal/mock-payment/{html.escape(order.provider_reference)}/event" class="mock-actions">
          <input type="hidden" name="signature" value="{html.escape(signatures['pending'])}">
          <button class="button subtle" name="action" value="pending">Leave pending</button>
        </form>
        """
    alert = f'<p class="notice error">{html.escape(message)}</p>' if message else ""
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="robots" content="noindex, nofollow">
  <title>Test payment only · Print Host</title>
  <link rel="stylesheet" href="/static/styles.css">
</head>
<body class="mock-page">
  <main class="mock-shell">
    <div class="test-banner">TEST PAYMENT ONLY — NO REAL MONEY IS COLLECTED</div>
    <section class="panel mock-card">
      <p class="eyebrow">Mock payment provider</p>
      <h1>{html.escape(amount)}</h1>
      <p class="muted">Reference <code>{html.escape(order.provider_reference)}</code></p>
      <p class="notice">{html.escape(state_note)}</p>
      {alert}
      {'<div class="mock-button-row">' + forms + '</div>' if forms else ''}
      <p class="muted small">This page only exercises the local confirmation path. It has no UPI handle, merchant credential, or money-collection capability. Closing it leaves the payment pending until the server deadline.</p>
      <div class="support-notice" style="margin-top:1.4rem;padding-top:1rem;border-top:1px solid var(--border,#e2e8f0);text-align:left;font-size:0.85rem;color:var(--muted,#64748b)">
        <p style="margin:0 0 0.3rem;font-weight:600;color:var(--fg,#1e293b)">Dispute or Payment Support</p>
        <p style="margin:0 0 0.4rem;line-height:1.45">
          To report any anomaly, payment issue, or dispute, please contact <a href="mailto:support@eminentailabs.com" style="color:var(--primary,#0284c7);font-weight:600;text-decoration:underline">support@eminentailabs.com</a> along with a screenshot/photo of this payment receipt and Reference <code>{html.escape(order.provider_reference)}</code>.
        </p>
        <p style="margin:0;font-size:0.8rem">Our support team will check the dispute and resolve it ASAP. You will receive a response within 48 hours at earliest.</p>
      </div>
      <a class="button subtle" href="/" style="margin-top:1rem">Return to Print Host</a>
    </section>
  </main>
  <footer class="app-fixed-footer">
    <span>A product by <a href="https://www.eminentailabs.com/" target="_blank" rel="noopener noreferrer">Eminent AI Labs</a></span>
  </footer>
</body>
</html>"""
