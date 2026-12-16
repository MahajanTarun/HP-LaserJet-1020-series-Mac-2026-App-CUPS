from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from .. import __version__
from ..services.context import AppContext
from .dependencies import get_ctx

router = APIRouter()


@router.get("/healthz")
def healthz(ctx: AppContext = Depends(get_ctx)) -> JSONResponse:
    checks = ctx.health()
    printer_ready = bool(checks.get("printerReady", False))
    payload = {
        "status": "ok" if checks["ok"] and printer_ready else "degraded",
        "version": __version__,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "capabilityMode": checks["mode"],
        "capabilityReason": checks["modeReason"],
        "checks": {
            "database": checks["database"],
            "spool": checks["spoolWritable"],
            "cups": checks["cupsAvailable"],
            "printer": printer_ready,
        },
        "printerReady": printer_ready,
        "printerState": checks.get("printerState"),
        "printerReason": checks.get("printerReason"),
        "paymentProvider": ctx.config.payment.provider,
        "testMode": ctx.config.payment.provider == "mock",
    }
    return JSONResponse(payload, status_code=200 if checks["ok"] else 503)
