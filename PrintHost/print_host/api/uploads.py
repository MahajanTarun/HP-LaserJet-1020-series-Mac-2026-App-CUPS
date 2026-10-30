from __future__ import annotations

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from sqlalchemy.orm import Session

from ..domain.enums import SessionState
from ..domain.errors import DomainError
from ..persistence.database import normalize_datetime
from ..services.context import AppContext
from .dependencies import correlation_id, get_ctx, get_db, rate_limit
from .schemas import SettingsPayload

router = APIRouter()


@router.post("/api/v1/sessions/{token}/documents", status_code=201)
def upload_document(
    token: str,
    request: Request,
    file: UploadFile = File(...),
    ctx: AppContext = Depends(get_ctx),
    db: Session = Depends(get_db),
) -> Response:
    rate_limit(request, "upload", ctx.config.security.upload_per_minute)
    row = ctx.sessions.require_by_token(db, token)
    if SessionState(row.state) != SessionState.DRAFT:
        raise DomainError(
            "Documents are locked once payment has started.",
            code="session_locked",
            details={"state": row.state},
        )
    stream = file.file
    try:
        stream.seek(0)
        manifest = ctx.sessions.add_document(
            token=token,
            stream=stream,
            correlation_id=correlation_id(request),
        )
    finally:
        try:
            file.file.close()
        except Exception:
            pass
    payload = {
        "ordinal": manifest.ordinal,
        "mimeCategory": manifest.mime_category,
        "byteCount": manifest.byte_count,
        "pageCount": manifest.page_count,
        "validationState": manifest.validation_state,
        "processingState": manifest.processing_state,
    }
    response = JSONResponse(payload, status_code=201)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.delete("/api/v1/sessions/{token}/documents/{ordinal}", status_code=204)
def delete_document(
    token: str,
    ordinal: int,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    ctx.sessions.remove_document(
        token=token,
        ordinal=ordinal,
        correlation_id=correlation_id(request),
    )
    response = Response(status_code=204)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.put("/api/v1/sessions/{token}/settings")
def save_settings(
    token: str,
    payload: SettingsPayload,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    settings = ctx.sessions.save_settings(
        token=token,
        raw_settings=payload.model_dump(),
        correlation_id=correlation_id(request),
    )
    response = JSONResponse({"printSettings": settings.summary()})
    response.headers["Cache-Control"] = "no-store"
    return response


@router.put("/api/v1/sessions/{token}/documents/{ordinal}/settings")
def save_document_settings(
    token: str,
    ordinal: int,
    payload: SettingsPayload,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    settings = ctx.sessions.save_document_settings(
        token=token,
        ordinal=ordinal,
        raw_settings=payload.model_dump(),
        correlation_id=correlation_id(request),
    )
    response = JSONResponse({"printSettings": settings.summary()})
    response.headers["Cache-Control"] = "no-store"
    return response


@router.delete("/api/v1/sessions/{token}/documents/{ordinal}/settings", status_code=204)
def clear_document_settings(
    token: str,
    ordinal: int,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    ctx.sessions.clear_document_settings(
        token=token,
        ordinal=ordinal,
        correlation_id=correlation_id(request),
    )
    response = Response(status_code=204)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/api/v1/sessions/{token}/quote")
def create_quote(
    token: str,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    quote, snapshot = ctx.sessions.create_quote(
        token=token,
        correlation_id=correlation_id(request),
    )
    expires_at = normalize_datetime(quote.expires_at)
    response = JSONResponse(
        {
            "quoteVersion": quote.version,
            "currency": snapshot.currency,
            "totalMinor": snapshot.total_minor,
            "total": snapshot.to_dict(),
            "expiresAt": expires_at.isoformat() if expires_at else None,
        }
    )
    response.headers["Cache-Control"] = "no-store"
    return response