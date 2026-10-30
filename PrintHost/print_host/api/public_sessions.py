from __future__ import annotations

import asyncio
import json
import time

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from sqlalchemy.orm import Session

from ..domain.enums import EntryPoint, SessionState
from ..services.context import AppContext
from .dependencies import client_ip, correlation_id, get_ctx, get_db, rate_limit
from .schemas import SessionCreate

router = APIRouter()

_TERMINAL_EVENTS = {
    SessionState.COMPLETED.value,
    SessionState.CANCELLED.value,
    SessionState.EXPIRED.value,
    SessionState.PAYMENT_FAILED.value,
    SessionState.PAYMENT_REQUIRES_REVIEW.value,
    SessionState.PRINT_FAILED.value,
    SessionState.OPERATOR_HOLD.value,
    SessionState.RECONCILED.value,
}


@router.get("/api/v1/public-info")
def public_info(response: Response, ctx: AppContext = Depends(get_ctx)) -> dict:
    # The venue Wi-Fi QR contains a credential; never let a proxy or browser
    # reuse a stale copy after the password is rotated.
    response.headers["Cache-Control"] = "no-store"
    profile = ctx.capabilities.current
    with ctx.session_factory() as db:
        from ..persistence.orm import Printer
        from sqlalchemy import select

        printer = db.scalar(
            select(Printer).where(Printer.queue_name == ctx.config.printing.default_queue)
        )
        printer_name = printer.display_name if printer else ctx.config.printing.default_queue
        pricing = ctx.pricing.for_db(db).to_dict()
    try:
        capabilities = ctx.gateway.capabilities(ctx.config.printing.default_queue)
    except Exception:
        capabilities = None
    from ..services.tailscale import get_tailscale_status

    ts_status = get_tailscale_status()
    if ts_status.active and ts_status.url:
        primary_url = ts_status.url
        is_ts_active = True
    else:
        primary_url = ctx.config.public_url
        is_ts_active = False

    primary_start_url = f"{primary_url}/start?autostart=1"
    lan_start_url = f"{ctx.config.lan_url}/start?autostart=1"
    backup_url = f"{primary_url}/backup"

    # Only the QR is exposed. The SSID and password are encoded in the image
    # and never returned as text or logged. Operator overrides are honoured so
    # a change applies to new kiosk fetches without a service restart.
    venue_wifi = ctx.venue_wifi.public_payload()
    printer_status = ctx.printer_status()
    return {
        "publicBaseUrl": primary_url,
        "lanBaseUrl": ctx.config.lan_url,
        "tailscaleUrl": ts_status.url if is_ts_active else None,
        "isTailscaleActive": is_ts_active,
        "isTailscaleFunnel": ts_status.is_funnel if is_ts_active else False,
        "backupUrl": backup_url,
        "lanQrImageDataUrl": ctx.qr.svg_data_uri(primary_start_url, box_size=7),
        "localFallbackQrImageDataUrl": ctx.qr.svg_data_uri(lan_start_url, box_size=7) if is_ts_active else None,
        "venueWifi": venue_wifi,
        "capabilityMode": profile.mode.value,
        "allowedFormats": list(profile.allowed_formats),
        "printerName": printer_name,
        "printerAvailable": printer_status["available"],
        "printerStatus": printer_status,
        "printer": {
            "media": list(capabilities.media) if capabilities else ["A4"],
            "color": bool(capabilities.color) if capabilities else False,
            "duplex": bool(capabilities.duplex) if capabilities else False,
            "maxCopies": min(
                int(capabilities.max_copies) if capabilities else 1,
                ctx.config.limits.max_copies,
            ),
            "marginMm": float(ctx.config.printing.unprintable_margin_mm),
        },
        "paymentProvider": ctx.config.payment.provider,
        "testMode": ctx.config.payment.provider == "mock",
        "maxFiles": ctx.config.limits.max_files_per_session,
        "maxFileBytes": ctx.config.limits.max_file_bytes,
        "maxTotalBytes": ctx.config.limits.max_total_bytes,
        "maxPages": ctx.config.limits.max_pages_per_session,
        "maxCopies": ctx.config.limits.max_copies,
        "paymentDeadlineSeconds": ctx.config.payment.payment_deadline_seconds,
        "currency": ctx.config.pricing.currency,
        "pricing": pricing,
        "acceptsNewSessions": profile.allow_new_intake and printer_status["available"],
    }


@router.post("/api/v1/sessions", status_code=201)
def create_session(
    payload: SessionCreate,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> JSONResponse:
    rate_limit(request, "session_create", ctx.config.security.session_create_per_minute)
    entry = EntryPoint.KIOSK if payload.entryPoint == "kiosk" else EntryPoint.LAN
    row, token = ctx.sessions.create_session(
        entry_point=entry,
        printer_id=payload.printerId,
        correlation_id=correlation_id(request),
    )
    body = _session_created_payload(ctx, row, token)
    response = JSONResponse(body, status_code=201)
    _no_store(response)
    return response


def _session_created_payload(ctx: AppContext, row, token: str) -> dict:
    from ..services.capabilities import formats_for_mode

    return {
        "sessionToken": token,
        "sessionUrl": f"{ctx.config.public_url}/s/{token}",
        "state": row.state,
        "code": row.display_code or row.id[:8],
        "expiresAt": _iso(row.expires_at),
        "capabilityMode": row.capability_mode,
        "allowedFormats": list(formats_for_mode(row.capability_mode)),
    }


@router.get("/api/v1/sessions/{token}")
def get_session(
    token: str,
    ctx: AppContext = Depends(get_ctx),
    db: Session = Depends(get_db),
) -> Response:
    row = ctx.sessions.require_by_token(db, token)
    payload = ctx.sessions.status_payload(db, row)
    response = JSONResponse(payload)
    _no_store(response)
    return response


@router.post("/api/v1/sessions/{token}/claim")
def claim_session(
    token: str,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    rate_limit(request, "session_claim", 60)
    ctx.sessions.claim_session(token=token, correlation_id=correlation_id(request))
    payload = ctx.sessions.get_status(token)
    response = JSONResponse(payload)
    _no_store(response)
    return response


@router.get("/api/v1/sessions/{token}/events")
def session_events(
    token: str,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
):
    initial = ctx.sessions.get_status(token)

    async def stream():
        last_payload: str | None = None
        started = time.monotonic()
        state = initial.get("state")
        while time.monotonic() - started < 180:
            try:
                payload = await asyncio.to_thread(ctx.sessions.get_status, token)
            except Exception:
                yield "event: error\ndata: {\"error\":\"status_unavailable\"}\n\n"
                await asyncio.sleep(2)
                continue
            encoded = json.dumps(payload, separators=(",", ":"))
            if encoded != last_payload:
                last_payload = encoded
                yield f"event: status\ndata: {encoded}\n\n"
            state = payload.get("state")
            if state in _TERMINAL_EVENTS:
                yield "event: done\ndata: {}\n\n"
                return
            await asyncio.sleep(1.5)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.post("/api/v1/sessions/{token}/cancel")
def cancel_session(
    token: str,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
    db: Session = Depends(get_db),
) -> Response:
    row = ctx.sessions.cancel_session(
        token=token,
        correlation_id=correlation_id(request),
    )
    refreshed = ctx.sessions.require_by_token(db, token)
    response = JSONResponse(ctx.sessions.status_payload(db, refreshed))
    _no_store(response)
    return response


@router.get("/api/v1/sessions/{token}/qr.svg")
def session_qr(
    token: str,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
    db: Session = Depends(get_db),
):
    rate_limit(request, "session_qr", 60)
    ctx.sessions.require_by_token(db, token)
    svg = ctx.qr.svg(f"{ctx.config.public_url}/s/{token}", box_size=8)
    response = Response(content=svg, media_type="image/svg+xml")
    _no_store(response)
    return response


def _iso(value) -> str | None:
    from ..persistence.database import normalize_datetime

    normalized = normalize_datetime(value)
    return normalized.isoformat() if normalized else None


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
