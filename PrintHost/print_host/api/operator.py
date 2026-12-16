from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy.orm import Session

from ..domain.enums import ActorType, AuditAction, SessionState
from ..domain.errors import OperatorAuthError
from ..persistence.orm import Operator
from ..services.context import AppContext
from ..services.operator_service import (
    authenticate,
    csrf_for_cookie,
    issue_operator_cookie,
)
from .dependencies import (
    OPERATOR_COOKIE,
    client_ip,
    correlation_id,
    get_ctx,
    get_db,
    get_operator,
    rate_limit,
    require_csrf,
)

from .schemas import (
    CancelRequest,
    ConsumablesPayload,
    LookupRequest,
    OperatorLogin,
    PricingPayload,
    QueueToggle,
    ReleaseToggle,
    ResolveRequest,
    VenueWifiPayload,
)

router = APIRouter()

_COOKIE_MAX_AGE = 8 * 60 * 60


@router.post("/operator/api/login")
def operator_login(
    payload: OperatorLogin,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
    db: Session = Depends(get_db),
) -> Response:
    rate_limit(request, "operator_login", 10)
    operator = authenticate(db, payload.username, payload.password)
    if operator is None:
        ctx.audit.record(
            db,
            action=AuditAction.OPERATOR_LOGIN_FAILED,
            actor_type=ActorType.OPERATOR,
            actor_id=payload.username[:64],
            metadata={"client": client_ip(request)},
        )
        db.commit()
        raise OperatorAuthError("Invalid username or password.")
    cookie, csrf = issue_operator_cookie(ctx.config, operator)
    ctx.audit.record(
        db,
        action=AuditAction.OPERATOR_LOGIN,
        actor_type=ActorType.OPERATOR,
        actor_id=operator.username,
        correlation_id=correlation_id(request),
        metadata={"role": operator.role},
    )
    db.commit()
    response = JSONResponse(
        {
            "operator": operator.username,
            "role": operator.role,
            "csrfToken": csrf,
        },
        headers={"Cache-Control": "no-store"},
    )
    response.set_cookie(
        OPERATOR_COOKIE,
        cookie,
        max_age=_COOKIE_MAX_AGE,
        httponly=True,
        samesite="strict",
        secure=ctx.config.security.cookie_secure,
        path="/",
    )
    return response


@router.post("/operator/api/logout", status_code=204)
def operator_logout(
    operator: Operator = Depends(require_csrf),
) -> Response:
    response = Response(status_code=204)
    response.delete_cookie(OPERATOR_COOKIE, path="/")
    return response


@router.get("/operator/api/session")
def operator_session(
    request: Request,
    operator: Operator = Depends(get_operator),
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    cookie = request.cookies.get(OPERATOR_COOKIE, "")
    csrf = csrf_for_cookie(ctx.config, cookie)
    if not csrf:
        raise OperatorAuthError("Operator sign-in required.")
    return JSONResponse(
        {"operator": operator.username, "role": operator.role, "csrfToken": csrf},
        headers={"Cache-Control": "no-store"},
    )


@router.get("/operator/api/overview")
def operator_overview(
    operator: Operator = Depends(get_operator),
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    return JSONResponse(ctx.operator.overview(), headers={"Cache-Control": "no-store"})


@router.get("/operator/api/host-qr.svg")
def operator_host_qr(
    operator: Operator = Depends(get_operator),
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    response = Response(content=ctx.qr.svg(ctx.config.public_url, box_size=7), media_type="image/svg+xml")
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/operator/api/sessions")
def operator_sessions(
    state: str | None = Query(default=None, max_length=32),
    operator: Operator = Depends(get_operator),
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    valid_states = {item.value for item in SessionState}
    if state is not None and state not in valid_states:
        state = None
    return JSONResponse(
        {"sessions": ctx.operator.list_sessions(state=state)},
        headers={"Cache-Control": "no-store"},
    )


@router.post("/operator/api/sessions/lookup")
def operator_lookup(
    payload: LookupRequest,
    request: Request,
    operator: Operator = Depends(get_operator),
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    rate_limit(request, "operator_lookup", 60)
    return JSONResponse(
        {"session": ctx.operator.lookup(payload.token)},
        headers={"Cache-Control": "no-store"},
    )


@router.get("/operator/api/audit")
def operator_audit(
    limit: int = Query(default=100, ge=1, le=300),
    operator: Operator = Depends(get_operator),
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    return JSONResponse(
        {"events": ctx.operator.audit_events(limit=limit)},
        headers={"Cache-Control": "no-store"},
    )


@router.post("/operator/api/release")
def operator_release(
    payload: ReleaseToggle,
    operator: Operator = Depends(require_csrf),
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    ctx.operator.set_release_paused(operator=operator, paused=payload.paused)
    return JSONResponse({"releasePaused": payload.paused}, headers={"Cache-Control": "no-store"})


@router.post("/operator/api/pricing")
def operator_pricing(
    payload: PricingPayload,
    operator: Operator = Depends(require_csrf),
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    pricing = ctx.operator.set_pricing(
        operator=operator,
        per_page_bw_minor=payload.perPageBwMinor,
        per_page_color_minor=payload.perPageColorMinor,
    )
    return JSONResponse({"pricing": pricing}, headers={"Cache-Control": "no-store"})


@router.get("/operator/api/venue-wifi")
def operator_venue_wifi(
    operator: Operator = Depends(get_operator),
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    # Authenticated view for the settings form. The password is never included;
    # the QR preview carries it only as pixels.
    return JSONResponse(
        {"venueWifi": ctx.venue_wifi.summary()},
        headers={"Cache-Control": "no-store"},
    )


@router.post("/operator/api/venue-wifi")
def operator_venue_wifi_save(
    payload: VenueWifiPayload,
    operator: Operator = Depends(require_csrf),
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    venue = ctx.venue_wifi.update(
        operator=operator,
        ssid=payload.ssid,
        security=payload.security,
        password=payload.password,
        share=payload.share,
    )
    return JSONResponse({"venueWifi": venue}, headers={"Cache-Control": "no-store"})


@router.post("/operator/api/venue-wifi/clear")
def operator_venue_wifi_clear(
    operator: Operator = Depends(require_csrf),
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    venue = ctx.venue_wifi.clear(operator=operator)
    return JSONResponse({"venueWifi": venue}, headers={"Cache-Control": "no-store"})


@router.post("/operator/api/consumables")
def operator_consumables(
    payload: ConsumablesPayload,
    operator: Operator = Depends(require_csrf),
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    supplies = ctx.supplies.update(
        operator=operator,
        queue=payload.queue,
        sheets_added=payload.sheetsAdded,
        sheets_capacity=payload.sheetsCapacity,
        cartridge_state=payload.cartridgeState,
        cartridge_note=payload.cartridgeNote,
    )
    return JSONResponse({"supplies": supplies}, headers={"Cache-Control": "no-store"})


@router.post("/operator/api/printers/{queue}/state")
def operator_queue_state(
    queue: str,
    payload: QueueToggle,
    operator: Operator = Depends(require_csrf),
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    ctx.operator.set_queue_enabled(operator=operator, queue=queue, enabled=payload.enabled)
    return JSONResponse({"queue": queue, "enabled": payload.enabled}, headers={"Cache-Control": "no-store"})


@router.post("/operator/api/sessions/{short_id}/cancel")
def operator_cancel(
    short_id: str,
    payload: CancelRequest,
    operator: Operator = Depends(require_csrf),
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    ctx.operator.cancel_unpaid(operator=operator, session_id=short_id, reason=payload.reason)
    return JSONResponse({"cancelled": True}, headers={"Cache-Control": "no-store"})


@router.post("/operator/api/sessions/{short_id}/resolve")
def operator_resolve(
    short_id: str,
    payload: ResolveRequest,
    operator: Operator = Depends(require_csrf),
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    ctx.operator.resolve_held(operator=operator, session_id=short_id, reason=payload.reason)
    return JSONResponse({"resolved": True}, headers={"Cache-Control": "no-store"})
