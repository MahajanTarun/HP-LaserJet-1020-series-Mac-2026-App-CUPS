from __future__ import annotations

import argparse
import ipaddress
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.gzip import GZipMiddleware

from . import __version__
from .api import health, operator, pages, payments, public_sessions, screen, uploads
from .api.security import RateLimiter
from .config import (
    AppConfig,
    ConfigError,
    _validate,
    detect_wifi_ssid,
    load_config,
    resolve_network_addresses,
)
from .domain.errors import DomainError
from .domain.ids import uuid7
from .logging import configure_logging, get_logger, redact
from .services.context import AppContext
from .services.cups_gateway import PrinterGateway
from .services.clock import Clock

logger = get_logger("print_host.access")
app_logger = get_logger(__name__)

_CORRELATION_RE = re.compile(r"^[A-Za-z0-9_.-]{8,64}$")
_STATIC_DIR = Path(__file__).resolve().parent / "web" / "static"

_CSP = (
    "default-src 'self'; "
    "img-src 'self' data: blob:; "
    "frame-src 'self' blob:; "
    "style-src 'self' 'unsafe-inline'; "
    "script-src 'self'; "
    "worker-src 'self' blob:; "
    "connect-src 'self'; "
    "font-src 'self'; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)


def create_app(
    config: AppConfig,
    *,
    gateway: PrinterGateway | None = None,
    clock: Clock | None = None,
    start_workers: bool | None = None,
) -> FastAPI:
    if start_workers is None:
        start_workers = config.workers.enabled
    ctx = AppContext.build(
        config,
        gateway=gateway,
        clock=clock,
        start_workers=start_workers,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        ctx.startup()
        try:
            yield
        finally:
            ctx.shutdown()

    app = FastAPI(
        title="Print Host",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.add_middleware(GZipMiddleware, minimum_size=1000)
    app.state.ctx = ctx
    app.state.rate_limiter = RateLimiter()
    if _STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

    app.include_router(health.router)
    app.include_router(public_sessions.router)
    app.include_router(screen.router)
    app.include_router(uploads.router)
    app.include_router(payments.router)
    app.include_router(payments.webhook_router)
    app.include_router(operator.router)
    app.include_router(pages.router)

    @app.middleware("http")
    async def request_guard(request: Request, call_next):
        started = time.monotonic()
        incoming = request.headers.get("X-Correlation-ID", "")
        cid = incoming if _CORRELATION_RE.fullmatch(incoming) else uuid7()[:18]
        request.state.correlation_id = cid

        path = request.url.path
        if path == "/operator" or path.startswith("/operator/"):
            allowed_networks = config.server.trusted_lan_cidrs
            if allowed_networks and not _client_in_networks(request, allowed_networks):
                return _guard_response(
                    403,
                    "operator_network_restricted",
                    "Operator access is restricted to the configured management network.",
                    cid,
                )
        is_upload = path.endswith("/documents") and request.method == "POST"
        max_body = (
            config.limits.max_file_bytes + 1_048_576 if is_upload else 65_536
        )
        content_length = request.headers.get("content-length")
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            if content_length is None:
                # A bodyless DELETE/POST is allowed. The upload route and any
                # chunked request must declare a bounded length so the body
                # cannot stream past the limit.
                if is_upload or request.headers.get("transfer-encoding"):
                    return _guard_response(
                        411,
                        "length_required",
                        "A Content-Length header is required for this request.",
                        cid,
                    )
            else:
                try:
                    length = int(content_length)
                except ValueError:
                    return _guard_response(400, "invalid_length", "Invalid Content-Length.", cid)
                if length < 0 or length > max_body:
                    return _guard_response(
                        413,
                        "request_too_large",
                        "The request is larger than this host accepts.",
                        cid,
                    )

        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
        finally:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            route = request.scope.get("route")
            route_path = getattr(route, "path", "unmatched")
            # Route templates contain no tokens or query values.
            logger.info(
                "%s %s %s %sms",
                request.method,
                route_path,
                status_code,
                elapsed_ms,
                extra={"correlation_id": cid, "duration_ms": elapsed_ms},
            )

        response.headers["X-Correlation-ID"] = cid
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Content-Security-Policy"] = _CSP
        response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        if path.startswith(("/api/", "/s/", "/mock-pay/", "/operator")):
            response.headers.setdefault("Cache-Control", "no-store")
        elif path.startswith("/static/"):
            response.headers.setdefault("Cache-Control", "public, max-age=86400")
        if config.server.public_base_url.startswith("https://"):
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response

    @app.exception_handler(DomainError)
    async def domain_error_handler(request: Request, exc: DomainError) -> JSONResponse:
        payload = exc.to_dict()
        payload["correlationId"] = getattr(request.state, "correlation_id", "")
        return JSONResponse(payload, status_code=exc.http_status)

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        first = exc.errors()[0] if exc.errors() else {}
        loc = ".".join(str(part) for part in first.get("loc", []) if part not in {"body"})
        return JSONResponse(
            {
                "error": "invalid_request",
                "message": "The request was not valid.",
                "field": loc or None,
                "correlationId": getattr(request.state, "correlation_id", ""),
            },
            status_code=422,
        )

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
        app_logger.exception("Unhandled request error.")
        return JSONResponse(
            {
                "error": "internal_error",
                "message": "Something went wrong. Try again or contact the operator.",
                "correlationId": getattr(request.state, "correlation_id", ""),
            },
            status_code=500,
        )

    return app


def _guard_response(status: int, code: str, message: str, cid: str) -> JSONResponse:
    return JSONResponse(
        {"error": code, "message": message, "correlationId": cid},
        status_code=status,
        headers={
            "X-Correlation-ID": cid,
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": _CSP,
        },
    )


def _client_in_networks(request: Request, cidrs: list[str]) -> bool:
    """Check direct peer IP; forwarded headers are deliberately not trusted."""
    if request.client is None:
        return False
    try:
        address = ipaddress.ip_address(request.client.host)
        return any(address in ipaddress.ip_network(cidr, strict=False) for cidr in cidrs)
    except ValueError:
        return False


def run() -> None:
    parser = argparse.ArgumentParser(description="Print Host local paid printing service")
    parser.add_argument("--config", help="Path to a TOML configuration file")
    parser.add_argument("--host", help="Override the bind address")
    parser.add_argument("--port", type=int, help="Override the port")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args()
    configure_logging(args.log_level)
    try:
        config = load_config(args.config)
    except ConfigError as exc:
        app_logger.error("Configuration rejected: %s", redact(str(exc)))
        raise SystemExit(2) from exc
    if args.host:
        config.server.bind_host = args.host
    if args.port:
        config.server.port = args.port
    resolve_network_addresses(config)
    if config.server.wifi_share and not config.server.wifi_ssid:
        # Zero-config convenience: the venue network the host is already using
        # is the one a walk-up customer needs. Only the SSID is read.
        detected = detect_wifi_ssid()
        if detected:
            config.server.wifi_ssid = detected
            app_logger.info("Using the host's current Wi-Fi network for the join QR.")
    # CLI host/port overrides are security-sensitive too; validate the final
    # effective config rather than only the file that was loaded.
    _validate(config)
    if config.server.bind_host == "0.0.0.0":
        app_logger.info("Listening on all network interfaces (0.0.0.0:%d).", config.server.port)
        app_logger.info("Public QR base URL: %s", config.public_url)
    if config.server.wifi_share and (
        not config.server.wifi_ssid or config.server.wifi_security == "unknown"
    ):
        app_logger.warning(
            "No venue Wi-Fi join QR will be shown. Set server.wifi_ssid "
            "(or PRINT_HOST_WIFI_SSID) and PRINT_HOST_WIFI_SECURITY=wpa with "
            "PRINT_HOST_WIFI_PASSWORD, or wifi_security=open for a public network."
        )
    if config.printing.mock_cups:
        app_logger.warning("MOCK CUPS IS ENABLED — this is development mode only.")
    if config.server.allow_lan_dev:
        app_logger.warning(
            "LAN DEVELOPMENT ACCESS IS ENABLED — simulated payment/dev screens are reachable "
            "on the configured interface; do not use this configuration in production."
        )
    if config.payment.provider == "mock":
        app_logger.warning("MOCK PAYMENTS ARE ENABLED — no real money is collected.")
    from urllib.parse import urlparse

    if urlparse(config.public_url).hostname in {"127.0.0.1", "localhost", "::1"}:
        app_logger.warning(
            "public_base_url is a loopback address; phone QR codes will not reach this host. "
            "Set server.public_base_url to the LAN address for a real device."
        )
    app = create_app(config)

    import uvicorn

    uvicorn.run(
        app,
        host=config.server.bind_host,
        port=config.server.port,
        access_log=False,
        log_config=None,
        timeout_graceful_shutdown=5,
        proxy_headers=True,
        forwarded_allow_ips="*",
    )


if __name__ == "__main__":
    run()
