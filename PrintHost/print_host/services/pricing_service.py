"""Effective per-page pricing with operator overrides.

Prices are stored in the existing ``app_settings`` ledger so no schema
migration is needed.  Existing quotes are immutable snapshots; changing a price
only affects the next quote.  Prices are integer currency minor units.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from ..config import AppConfig
from ..domain.errors import SettingsInvalid
from ..persistence.database import get_setting, set_setting

PRICE_BW_KEY = "pricing.per_page_bw_minor"
PRICE_COLOR_KEY = "pricing.per_page_color_minor"
MAX_PAGE_PRICE_MINOR = 100_000  # 1000.00 in a two-decimal currency


@dataclass(frozen=True)
class PricingValues:
    per_page_bw_minor: int
    per_page_color_minor: int
    currency: str
    service_fee_minor: int
    tax_basis_points: int
    rounding_minor: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "perPageBwMinor": self.per_page_bw_minor,
            "perPageColorMinor": self.per_page_color_minor,
            "currency": self.currency,
            "serviceFeeMinor": self.service_fee_minor,
            "taxBasisPoints": self.tax_basis_points,
            "roundingMinor": self.rounding_minor,
        }


class PricingService:
    def __init__(self, config: AppConfig, session_factory: sessionmaker[Session]) -> None:
        self.config = config
        self.session_factory = session_factory

    def for_db(self, db: Session) -> PricingValues:
        raw_bw = get_setting(db, PRICE_BW_KEY)
        raw_color = get_setting(db, PRICE_COLOR_KEY)
        bw = int(raw_bw) if raw_bw is not None else int(self.config.pricing.per_page_bw_minor)
        color = (
            int(raw_color)
            if raw_color is not None
            else int(self.config.pricing.per_page_color_minor)
        )
        return PricingValues(
            per_page_bw_minor=bw,
            per_page_color_minor=color,
            currency=self.config.pricing.currency,
            service_fee_minor=int(self.config.pricing.service_fee_minor),
            tax_basis_points=int(self.config.pricing.tax_basis_points),
            rounding_minor=int(self.config.pricing.rounding_minor),
        )

    def current(self) -> PricingValues:
        with self.session_factory() as db:
            return self.for_db(db)

    def update(
        self,
        db: Session,
        *,
        per_page_bw_minor: int,
        per_page_color_minor: int,
    ) -> PricingValues:
        values = (int(per_page_bw_minor), int(per_page_color_minor))
        if any(value < 0 for value in values):
            raise SettingsInvalid("Page prices cannot be negative.")
        if any(value > MAX_PAGE_PRICE_MINOR for value in values):
            raise SettingsInvalid("Page prices are above the allowed maximum.")
        if values == (0, 0):
            raise SettingsInvalid("At least one page price must be greater than zero.")
        set_setting(db, PRICE_BW_KEY, values[0])
        set_setting(db, PRICE_COLOR_KEY, values[1])
        return self.for_db(db)
