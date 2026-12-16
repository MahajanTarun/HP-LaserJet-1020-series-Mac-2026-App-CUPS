"""Structured logging with redaction.

Log records never include request bodies, document names, spool paths, session
tokens, payment tokens, or raw provider payloads.  The filter is a final guard
against accidental disclosure; callers must still log only sanitized values.
"""

from __future__ import annotations

import json
import logging
import re
import sys
from datetime import datetime, timezone
from typing import Any

_REDACT_PATTERNS = [
    # Redact whole URLs that embed opaque tokens before the generic token rule.
    re.compile(r"(?i)(/s/)[A-Za-z0-9_-]+"),
    re.compile(r"(?i)(/mock-pay/)[A-Za-z0-9_-]+"),
    re.compile(r"(?i)(authorization|token|secret|password|signature)\s*[=:]\s*[^\s,;]+"),
    # URL-safe tokens are long and contain a mix of letters/digits/_-.
    re.compile(r"\b[A-Za-z0-9_-]{28,}\b"),
]
_REDACTED = "[redacted]"


def redact(value: str) -> str:
    result = value
    for pattern in _REDACT_PATTERNS:
        result = pattern.sub(_REDACTED, result)
    return result


class RedactionFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact(record.msg)
        if record.args:
            record.args = tuple(
                redact(arg) if isinstance(arg, str) else arg for arg in record.args
            )
        return True


class JsonFormatter(logging.Formatter):
    def __init__(self, *, service: str = "print-host") -> None:
        super().__init__()
        self.service = service

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "service": self.service,
            "message": redact(record.getMessage()),
        }
        for key in ("correlation_id", "session_state", "worker", "error_code", "duration_ms"):
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value if isinstance(value, (int, float)) else redact(str(value))
        if record.exc_info:
            # Exception text can contain paths; keep the type and a redacted message.
            exc_type = record.exc_info[0].__name__ if record.exc_info[0] else "Exception"
            payload["exception"] = exc_type
            payload["exception_message"] = redact(str(record.exc_info[1]))
        return json.dumps(payload, ensure_ascii=True)


def configure_logging(level: str = "INFO", *, json_output: bool = True) -> None:
    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
    handler = logging.StreamHandler(sys.stderr)
    if json_output:
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    handler.addFilter(RedactionFilter())
    root.addHandler(handler)
    root.setLevel(level.upper())
    # Uvicorn's access log writes raw paths, which include session tokens.  The
    # application middleware emits a sanitized access record instead.
    logging.getLogger("uvicorn.access").disabled = True
    logging.getLogger("uvicorn.error").setLevel(level.upper())


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
