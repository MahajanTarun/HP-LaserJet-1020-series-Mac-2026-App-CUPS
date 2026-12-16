"""Audit event writer with a strict metadata allowlist guard."""

from __future__ import annotations

import json
import re
from typing import Any

from sqlalchemy.orm import Session

from ..domain.enums import ActorType, AuditAction
from ..domain.ids import uuid7
from ..logging import get_logger
from ..persistence.orm import AuditEvent

logger = get_logger(__name__)

_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_FORBIDDEN_KEY_PARTS = (
    "filename",
    "file_name",
    "filepath",
    "file_path",
    "path",
    "content",
    "text",
    "preview",
    "extract",
    "token",
    "secret",
    "password",
    "payload",
    "spool",
    "document_name",
)
_MAX_VALUE_LENGTH = 200
_MAX_ITEMS = 40


def _sanitize_value(value: Any, depth: int = 0) -> Any:
    if depth > 2:
        return None
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value[:_MAX_VALUE_LENGTH]
    if isinstance(value, (list, tuple)):
        return [_sanitize_value(item, depth + 1) for item in list(value)[:_MAX_ITEMS]]
    if isinstance(value, dict):
        return sanitize_metadata(value)
    return None


def sanitize_metadata(metadata: dict[str, Any] | None) -> dict[str, Any]:
    if not metadata:
        return {}
    clean: dict[str, Any] = {}
    for key, value in metadata.items():
        key_str = str(key)
        if not _KEY_RE.fullmatch(key_str):
            continue
        if any(part in key_str for part in _FORBIDDEN_KEY_PARTS):
            continue
        clean[key_str] = _sanitize_value(value)
    return clean


class AuditService:
    def record(
        self,
        db: Session,
        *,
        action: AuditAction | str,
        actor_type: ActorType | str = ActorType.SYSTEM,
        actor_id: str | None = None,
        session_id: str | None = None,
        correlation_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> AuditEvent:
        event = AuditEvent(
            id=uuid7(),
            session_id=session_id,
            actor_type=str(actor_type),
            actor_id=(str(actor_id)[:64] if actor_id else None),
            action=str(action),
            correlation_id=(str(correlation_id)[:64] if correlation_id else None),
            metadata_json=json.dumps(sanitize_metadata(metadata), separators=(",", ":"), sort_keys=True),
        )
        db.add(event)
        return event
