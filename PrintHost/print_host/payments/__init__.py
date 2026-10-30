from __future__ import annotations

from ..config import AppConfig
from ..domain.errors import PaymentError
from ..services.qr_service import QrService
from .base import NormalizedPaymentEvent, PaymentOrderDraft, PaymentPresentation, PaymentProvider
from .cashfree import CashfreePaymentProvider
from .mock import MockPaymentProvider


def create_payment_provider(config: AppConfig, qr: QrService) -> PaymentProvider:
    if config.payment.provider == "mock":
        return MockPaymentProvider(config, qr)
    if config.payment.provider == "cashfree":
        return CashfreePaymentProvider(config, qr)
    raise PaymentError("Unsupported payment provider.", code="payment_provider_invalid")


__all__ = [
    "CashfreePaymentProvider",
    "MockPaymentProvider",
    "NormalizedPaymentEvent",
    "PaymentOrderDraft",
    "PaymentPresentation",
    "PaymentProvider",
    "create_payment_provider",
]
