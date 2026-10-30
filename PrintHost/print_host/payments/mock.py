"""Local mock payment provider.

The QR opens a clearly labelled test page.  Only a signed, server-side action
can produce an event; the browser never transitions its own session to paid.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timezone
from typing import Any

from ..config import AppConfig
from ..domain.enums import PaymentOutcome
from ..domain.errors import PaymentError
from ..services.qr_service import QrService
from .base import NormalizedPaymentEvent, PaymentOrderDraft, PaymentPresentation

_ACTIONS = {"success": PaymentOutcome.SUCCESS, "fail": PaymentOutcome.FAILURE, "pending": PaymentOutcome.PENDING}


class MockPaymentProvider:
    name = "mock"
    test_mode = True

    def __init__(self, config: AppConfig, qr: QrService) -> None:
        self.config = config
        self.qr = qr
        self.secret = config.security.token_secret.encode("utf-8")

    def create_order(self, draft: PaymentOrderDraft) -> PaymentPresentation:
        reference = secrets.token_urlsafe(24)
        url = f"{self.config.public_url}/mock-pay/{reference}"
        return PaymentPresentation(
            provider=self.name,
            reference=reference,
            amount_minor=draft.amount_minor,
            currency=draft.currency,
            deadline_at=draft.deadline_at,
            qr_content=url,
            qr_image_data_uri=self.qr.svg_data_uri(url, box_size=9),
            url=url,
            instructions=(
                "TEST PAYMENT ONLY. No real money is collected. "
                "Scan the QR or open the test page, then choose Success, Fail, or Leave pending."
            ),
            test_mode=True,
        )

    def action_signature(self, reference: str, action: str) -> str:
        message = f"mock-payment|{reference}|{action}".encode("utf-8")
        return hmac.new(self.secret, message, hashlib.sha256).hexdigest()

    def verify_action(self, reference: str, action: str, signature: str) -> bool:
        if action not in _ACTIONS or not signature:
            return False
        expected = self.action_signature(reference, action)
        return hmac.compare_digest(expected, signature)

    def event_for_action(self, reference: str, action: str) -> NormalizedPaymentEvent:
        if action not in _ACTIONS:
            raise PaymentError("Unknown mock payment action.", code="invalid_mock_action")
        return NormalizedPaymentEvent(
            provider=self.name,
            event_ref=f"mock:{reference}:{action}",
            reference=reference,
            outcome=_ACTIONS[action],
            verified=True,
            occurred_at=datetime.now(timezone.utc),
        )

    def parse_callback(self, payload: dict[str, Any]) -> NormalizedPaymentEvent:
        # Internal callers construct events through event_for_action; a generic
        # JSON callback is never trusted.
        raise PaymentError(
            "Mock payments do not accept public callbacks. Use the signed test page.",
            code="mock_callback_not_allowed",
        )

    def get_status(self, provider_reference: str) -> PaymentOutcome:
        return PaymentOutcome.UNKNOWN
