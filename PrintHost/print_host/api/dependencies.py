from __future__ import annotations

import hmac
from typing import Iterator

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from ..domain.errors import Forbidden, OperatorAuthError
from ..persistence.orm import Operator
from ..services.context import AppContext
from ..services.operator_service import csrf_for_cookie, verify_operator_cookie
from .security import RateLimiter

OPERATOR_COOKIE = "print_host_operator"


def get_ctx(request: Request) -> AppContext:
    return request.app.state.ctx


def get_db(ctx: AppContext = Depends(get_ctx)) -> Iterator[Session]:
    with ctx.session_factory() as db:
        yield db


def client_ip(request: Request) -> str:
    if request.client is None:
        return "unknown"
    return request.client.host or "unknown"


def correlation_id(request: Request) -> str:
    return getattr(request.state, "correlation_id", "")


def get_operator(
    request: Request,
    ctx: AppContext = Depends(get_ctx),
    db: Session = Depends(get_db),
) -> Operator:
    cookie = request.cookies.get(OPERATOR_COOKIE)
    operator = verify_operator_cookie(ctx.config, db, cookie)
    if operator is None:
        raise OperatorAuthError("Operator sign-in required.")
    request.state.operator = operator
    request.state.operator_cookie = cookie
    return operator


def require_csrf(
    request: Request,
    operator: Operator = Depends(get_operator),
) -> Operator:
    cookie = getattr(request.state, "operator_cookie", "") or ""
    expected = csrf_for_cookie(request.app.state.ctx.config, cookie)
    provided = request.headers.get("X-CSRF-Token", "")
    if not expected or not provided or not hmac.compare_digest(expected, provided):
        raise Forbidden("Invalid or missing CSRF token.")
    return operator


def rate_limit(
    request: Request,
    key: str,
    limit: int,
    *,
    window_seconds: float = 60.0,
) -> None:
    ctx: AppContext = request.app.state.ctx
    limiter: RateLimiter = request.app.state.rate_limiter
    if not limiter.allow(key, client_ip(request), limit, window_seconds=window_seconds):
        from ..domain.errors import RateLimited

        raise RateLimited("Too many requests. Wait a moment and try again.")
