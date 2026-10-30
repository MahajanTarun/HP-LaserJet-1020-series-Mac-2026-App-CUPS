"""Provider-neutral payment types and interface."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from ..domain.enums import PaymentOutcome


@dataclass(frozen=True)
class PaymentOrderDraft:
    session_id: str
    order_id: str
    amount_minor: int
    currency: str
    deadline_at: datetime
    idempotency_key: str


@dataclass(frozen=True)
class PaymentPresentation:
    provider: str
    reference: str
    amount_minor: int
    currency: str
    deadline_at: datetime
    qr_content: str
    qr_image_data_uri: str
    url: str
    instructions: str
    test_mode: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "reference": self.reference,
            "amountMinor": self.amount_minor,
            "currency": self.currency,
            "deadlineAt": self.deadline_at.isoformat(),
            "qrContent": self.qr_content,
            "qrImageDataUrl": self.qr_image_data_uri,
            "url": self.url,
            "instructions": self.instructions,
            "testMode": self.test_mode,
        }


@dataclass(frozen=True)
class NormalizedPaymentEvent:
    provider: str
    event_ref: str
    reference: str
    outcome: PaymentOutcome
    verified: bool
    amount_minor: int | None = None
    occurred_at: datetime | None = None


class PaymentProvider(Protocol):
    name: str
    test_mode: bool

    def create_order(self, draft: PaymentOrderDraft) -> PaymentPresentation: ...

    def parse_callback(self, payload: dict[str, Any]) -> NormalizedPaymentEvent: ...

    def get_status(self, provider_reference: str) -> PaymentOutcome: ...
