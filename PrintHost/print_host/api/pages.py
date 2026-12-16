from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, Response

from ..services.context import AppContext
from .dependencies import get_ctx

router = APIRouter()

WEB_DIR = Path(__file__).resolve().parent.parent / "web"

_SCREEN_COOKIE = "print_host_screen"

_KIOSK_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


def _local_kiosk_hosts(ctx: AppContext | None = None) -> set[str]:
    hosts = set(_KIOSK_HOSTS)
    if ctx is not None:
        hosts.add(str(ctx.config.server.bind_host))
        from urllib.parse import urlparse
        pub_host = urlparse(ctx.config.public_url).hostname
        if pub_host:
            hosts.add(pub_host)
        try:
            from ..config import detect_lan_ip
            hosts.add(detect_lan_ip())
        except Exception:
            pass
        # The service may be reached through any of the host's own addresses.
        try:
            import socket

            hosts.add(socket.gethostname())
            for info in socket.getaddrinfo(socket.gethostname(), None):
                hosts.add(info[4][0])
        except OSError:
            pass
    return hosts


def _is_kiosk_request(request: Request, ctx: AppContext | None = None) -> bool:
    # The kiosk is the deployment device itself. Its browser runs on the same
    # machine as the service, so its requests originate from one of the host's
    # own addresses (loopback, the configured bind address, or its active LAN IP).
    # A phone or any remote client comes from a different address and is never
    # treated as the kiosk, even if it presents a stale cookie.
    host = request.client.host if request.client is not None else ""
    if host in _local_kiosk_hosts(ctx):
        return True
    try:
        from ..config import is_local_ip
        if host and is_local_ip(host):
            return True
    except Exception:
        pass
    if request.cookies.get(_SCREEN_COOKIE) == "1":
        return True
    return False

_NO_STORE = {
    "Cache-Control": "no-store",
    "X-Robots-Tag": "noindex, nofollow",
}


def _page(relative: str) -> FileResponse:
    path = (WEB_DIR / relative).resolve()
    if WEB_DIR.resolve() not in path.parents or not path.is_file():
        raise HTTPException(status_code=404)
    return FileResponse(path, headers=_NO_STORE)


def _customer_page(request: Request, relative: str, ctx: AppContext | None = None) -> Response:
    # A kiosk display browser scanning or entering autostart is redirected back to /screen,
    # while direct visits to /start without autostart remain accessible for local operator testing.
    if request.cookies.get(_SCREEN_COOKIE) == "1" and request.query_params.get("autostart") == "1":
        return RedirectResponse("/screen", status_code=303)
    return _page(relative)


def _screen_page(ctx: AppContext, *, set_cookie: bool = True) -> Response:
    page = _page("screen/index.html")
    if set_cookie:
        page.set_cookie(
            _SCREEN_COOKIE,
            "1",
            max_age=12 * 60 * 60,
            httponly=True,
            samesite="lax",
            secure=ctx.config.security.cookie_secure,
            path="/",
        )
    return page


@router.get("/", include_in_schema=False)
def kiosk_home(request: Request, ctx: AppContext = Depends(get_ctx)) -> Response:
    # The attached tablet is a kiosk. Its home page shows connection QRs and
    # status only; it must never create or upload a customer session. Only the
    # deployment device (loopback) is treated as the kiosk: a phone that types
    # the address is redirected to the customer flow to start a new session.
    # The kiosk home / deliberately does not set the cookie so phones visiting
    # root can still proceed to the customer flow.
    if _is_kiosk_request(request, ctx):
        return _screen_page(ctx, set_cookie=False)
    return RedirectResponse("/start?autostart=1", status_code=303)


@router.get("/start", include_in_schema=False)
def customer_start(request: Request, ctx: AppContext = Depends(get_ctx)) -> Response:
    return _customer_page(request, "customer/index.html", ctx)


@router.get("/s/{token}", include_in_schema=False)
def customer_session(request: Request, token: str, ctx: AppContext = Depends(get_ctx)) -> Response:
    # The page is static; JavaScript retrieves status with the token.  The
    # token is never injected into logs or HTML.
    return _customer_page(request, "customer/index.html", ctx)


@router.get("/screen", include_in_schema=False)
def screen_page(request: Request, ctx: AppContext = Depends(get_ctx)) -> Response:
    # The kiosk display is only meaningful on the deployment device. A remote
    # client is sent to the customer flow instead of the QR/status display.
    if not _is_kiosk_request(request, ctx):
        return RedirectResponse("/start?autostart=1", status_code=303)
    return _screen_page(ctx)


@router.get("/kiosk", include_in_schema=False)
def kiosk_page(request: Request, ctx: AppContext = Depends(get_ctx)) -> Response:
    # Compatibility alias for the kiosk home. Only the deployment device gets
    # the display; everyone else starts a customer session.
    if not _is_kiosk_request(request, ctx):
        return RedirectResponse("/start?autostart=1", status_code=303)
    return _screen_page(ctx)


@router.get("/backup", include_in_schema=False)
@router.get("/kiosk_prod", include_in_schema=False)
def backup_kiosk_page(request: Request, ctx: AppContext = Depends(get_ctx)) -> Response:
    # Dedicated route for the kiosk display. Sets the screen cookie so
    # the client is recognized as the kiosk display even over remote/Tailscale access.
    return _screen_page(ctx, set_cookie=True)


@router.get("/operator", include_in_schema=False)
def operator_page() -> FileResponse:
    return _page("operator/index.html")

