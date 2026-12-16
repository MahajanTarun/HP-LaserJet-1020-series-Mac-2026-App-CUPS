"""Cashfree adapter placeholder.

Production order creation, webhook parsing, and status reconciliation are
intentionally disabled until merchant credentials, the current official API
contract, and webhook infrastructure are supplied and reviewed.  This class
must never collect money or claim a payment succeeded.
"""

from __future__ import annotations

from typing import Any

from ..config import AppConfig
from ..domain.enums import PaymentOutcome
from ..domain.errors import PaymentError
from ..services.qr_service import QrService
from .base import NormalizedPaymentEvent, PaymentOrderDraft, PaymentPresentation


class CashfreePaymentProvider:
    name = "cashfree"
    test_mode = False

    def __init__(self, config: AppConfig, qr: QrService) -> None:
        self.config = config
        self.qr = qr
        if not (
            config.payment.cashfree_client_id
            and config.payment.cashfree_client_secret
            and config.payment.cashfree_webhook_secret
        ):
            raise PaymentError(
                "Cashfree credentials are not configured.",
                code="cashfree_not_configured",
            )

    def create_order(self, draft: PaymentOrderDraft) -> PaymentPresentation:
        raise PaymentError(
            "Cashfree integration is not implemented in this release.",
            code="cashfree_not_implemented",
        )

    def parse_callback(self, payload: dict[str, Any]) -> NormalizedPaymentEvent:
        raise PaymentError(
            "Cashfree webhooks are disabled until the production integration is approved.",
            code="cashfree_not_implemented",
        )

    def get_status(self, provider_reference: str) -> PaymentOutcome:
        return PaymentOutcome.UNKNOWN
