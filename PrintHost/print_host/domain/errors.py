from __future__ import annotations

from typing import Any


class DomainError(Exception):
    """Base class for recoverable domain errors."""

    code = "domain_error"
    http_status = 400

    def __init__(self, message: str = "", *, code: str | None = None, details: Any = None):
        super().__init__(message or self.code)
        self.message = message or self.code
        if code:
            self.code = code
        self.details = details

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"error": self.code, "message": self.message}
        if self.details is not None:
            payload["details"] = self.details
        return payload


class InvalidTransition(DomainError):
    code = "invalid_transition"
    http_status = 409


class SessionNotFound(DomainError):
    code = "session_not_found"
    http_status = 404


class SessionExpired(DomainError):
    code = "session_expired"
    http_status = 410


class UploadRejected(DomainError):
    code = "upload_rejected"
    http_status = 422


class DocumentNotFound(DomainError):
    code = "document_not_found"
    http_status = 404


class DocumentLimitExceeded(UploadRejected):
    code = "document_limit_exceeded"
    http_status = 413


class SettingsInvalid(DomainError):
    code = "settings_invalid"
    http_status = 422


class QuoteUnavailable(DomainError):
    code = "quote_unavailable"
    http_status = 409


class PaymentError(DomainError):
    code = "payment_error"
    http_status = 409


class PaymentAlreadyConfirmed(PaymentError):
    code = "payment_already_confirmed"


class CapabilityError(DomainError):
    code = "capability_unavailable"
    http_status = 503


class SpoolError(DomainError):
    code = "spool_error"
    http_status = 500


class CupsError(DomainError):
    code = "cups_error"
    http_status = 503


class OperatorAuthError(DomainError):
    code = "operator_auth_required"
    http_status = 401


class Forbidden(DomainError):
    code = "forbidden"
    http_status = 403


class RateLimited(DomainError):
    code = "rate_limited"
    http_status = 429
