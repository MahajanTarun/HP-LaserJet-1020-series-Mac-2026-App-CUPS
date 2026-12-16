"""Small typed domain values shared by services and APIs."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .enums import CapabilityMode, DocumentCategory, SessionState, ValidationState


@dataclass(frozen=True)
class DocumentFact:
    ordinal: int
    mime_category: DocumentCategory
    byte_count: int
    page_count: int
    validation_state: ValidationState


@dataclass(frozen=True)
class SessionSnapshot:
    """Sanitized customer-visible session view.  Never contains document names."""

    session_id: str
    state: SessionState
    capability_mode: CapabilityMode
    created_at: datetime
    expires_at: datetime
    payment_deadline: datetime | None
    document_count: int
    page_count: int
    copies: int
    total_minor: int
    currency: str
    quote_version: int
    printer_id: str | None
    print_progress: dict[str, int]
    failure_code: str | None
