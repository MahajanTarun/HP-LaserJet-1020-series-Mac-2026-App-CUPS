from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SessionCreate(StrictModel):
    entryPoint: Literal["lan", "kiosk"] = "lan"
    printerId: str | None = Field(default=None, max_length=127)


class SettingsPayload(StrictModel):
    copies: int = Field(default=1, ge=1, le=99)
    pageRange: str = Field(default="all", max_length=80)
    orientation: Literal["auto", "portrait", "landscape"] = "auto"
    media: str = Field(default="A4", max_length=24)
    color: Literal["bw", "color"] = "bw"
    duplex: Literal["none", "long-edge"] = "none"
    collate: bool = False
    fitToPage: bool = True
    quality: Literal["normal", "draft", "high"] = "normal"
    preset: Literal["default", "document", "draft", "photo", "id"] = "default"


class PaymentCreate(StrictModel):
    quoteVersion: int = Field(ge=1)
    idempotencyKey: str | None = Field(default=None, min_length=8, max_length=128)


class OperatorLogin(StrictModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class ReleaseToggle(StrictModel):
    paused: bool


class PricingPayload(StrictModel):
    perPageBwMinor: int = Field(ge=0, le=100_000)
    perPageColorMinor: int = Field(ge=0, le=100_000)


class VenueWifiPayload(StrictModel):
    ssid: str = Field(min_length=1, max_length=32)
    security: Literal["wpa", "open"] = "wpa"
    # An empty password keeps the credential already stored on the host.
    password: str = Field(default="", max_length=63)
    share: bool = True


class ConsumablesPayload(StrictModel):
    queue: str = Field(min_length=1, max_length=127)
    sheetsAdded: int | None = Field(default=None, ge=0, le=10_000)
    sheetsCapacity: int | None = Field(default=None, ge=0, le=10_000)
    cartridgeState: Literal["ok", "low", "empty", "error", "unknown"] | None = None
    cartridgeNote: str | None = Field(default=None, max_length=255)


class QueueToggle(StrictModel):
    enabled: bool


class CancelRequest(StrictModel):
    reason: Literal[
        "customer_request",
        "abandoned",
        "operator_cleanup",
        "duplicate_session",
    ]


class ResolveRequest(StrictModel):
    reason: Literal[
        "refund_recorded",
        "reupload_requested",
        "reconciled_with_provider",
        "printer_fault",
        "customer_dispute",
    ]


class LookupRequest(StrictModel):
    token: str = Field(min_length=20, max_length=200)
