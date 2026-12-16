from __future__ import annotations

from enum import StrEnum


class SessionState(StrEnum):
    DRAFT = "DRAFT"
    QUOTED = "QUOTED"
    AWAITING_PAYMENT = "AWAITING_PAYMENT"
    PAID = "PAID"
    QUEUED = "QUEUED"
    SUBMITTED = "SUBMITTED"
    PRINTING = "PRINTING"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"
    PAYMENT_FAILED = "PAYMENT_FAILED"
    PAYMENT_REQUIRES_REVIEW = "PAYMENT_REQUIRES_REVIEW"
    PRINT_FAILED = "PRINT_FAILED"
    OPERATOR_HOLD = "OPERATOR_HOLD"
    RECONCILED = "RECONCILED"


TERMINAL_STATES = {
    SessionState.COMPLETED,
    SessionState.CANCELLED,
    SessionState.EXPIRED,
    SessionState.PAYMENT_FAILED,
    SessionState.RECONCILED,
}

# States in which the ephemeral document spool must already be gone.
SPOOL_TERMINAL_STATES = TERMINAL_STATES | {SessionState.OPERATOR_HOLD, SessionState.PAYMENT_REQUIRES_REVIEW}


class PaymentState(StrEnum):
    PENDING = "PENDING"
    PAID = "PAID"
    FAILED = "FAILED"
    EXPIRED = "EXPIRED"
    INVALIDATED = "INVALIDATED"
    LATE_PAID = "LATE_PAID"


class PaymentOutcome(StrEnum):
    SUCCESS = "SUCCESS"
    FAILURE = "FAILURE"
    PENDING = "PENDING"
    INVALID = "INVALID"
    UNKNOWN = "UNKNOWN"


class SubmissionState(StrEnum):
    PENDING = "PENDING"
    SUBMITTED = "SUBMITTED"
    PRINTING = "PRINTING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"
    RECONCILED = "RECONCILED"


class ValidationState(StrEnum):
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    PROCESSING = "PROCESSING"


class ProcessingState(StrEnum):
    READY = "READY"
    CONVERTING = "CONVERTING"
    FAILED = "FAILED"


class CapabilityMode(StrEnum):
    ENHANCED = "ENHANCED"
    LEAN = "LEAN"
    DEGRADED = "DEGRADED"


class DocumentCategory(StrEnum):
    PDF = "PDF"
    IMAGE_JPEG = "IMAGE_JPEG"
    IMAGE_PNG = "IMAGE_PNG"
    OFFICE_DOCX = "OFFICE_DOCX"
    OFFICE_PPTX = "OFFICE_PPTX"
    OFFICE_XLSX = "OFFICE_XLSX"


class EntryPoint(StrEnum):
    LAN = "lan"
    KIOSK = "kiosk"


class ActorType(StrEnum):
    CUSTOMER = "CUSTOMER"
    OPERATOR = "OPERATOR"
    SYSTEM = "SYSTEM"
    PAYMENT_PROVIDER = "PAYMENT_PROVIDER"


class OperatorRole(StrEnum):
    ADMIN = "admin"
    PRINT_WORKER = "print-worker"


class AuditAction(StrEnum):
    SESSION_CREATED = "session.created"
    SESSION_CLAIMED = "session.claimed"
    DOCUMENT_ACCEPTED = "document.accepted"
    DOCUMENT_REMOVED = "document.removed"
    SETTINGS_UPDATED = "settings.updated"
    QUOTE_CREATED = "quote.created"
    PAYMENT_CREATED = "payment.created"
    PAYMENT_SUCCEEDED = "payment.succeeded"
    PAYMENT_FAILED = "payment.failed"
    PAYMENT_LATE = "payment.late_success"
    PAYMENT_DUPLICATE = "payment.duplicate_event"
    SESSION_EXPIRED = "session.expired"
    SESSION_CANCELLED = "session.cancelled"
    SESSION_STATE = "session.state_changed"
    RELEASE_ENQUEUED = "release.enqueued"
    RELEASE_SUBMITTED = "release.submitted"
    PRINT_COMPLETED = "print.completed"
    PRINT_FAILED = "print.failed"
    OPERATOR_HOLD = "session.operator_hold"
    OPERATOR_RECONCILED = "session.operator_reconciled"
    RELEASE_PAUSED = "release.paused"
    RELEASE_RESUMED = "release.resumed"
    QUEUE_PAUSED = "queue.paused"
    QUEUE_RESUMED = "queue.resumed"
    OPERATOR_LOGIN = "operator.login"
    OPERATOR_LOGIN_FAILED = "operator.login_failed"
    PRICING_UPDATED = "pricing.updated"
    WIFI_UPDATED = "wifi.updated"
    WIFI_CLEARED = "wifi.cleared"
    SUPPLIES_UPDATED = "supplies.updated"
    CAPABILITY_MODE_CHANGED = "capability.mode_changed"
    SPOOL_CLEANED = "spool.cleaned"
    RECOVERY_APPLIED = "recovery.applied"
