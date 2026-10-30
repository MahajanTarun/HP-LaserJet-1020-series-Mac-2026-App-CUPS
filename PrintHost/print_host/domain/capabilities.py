from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

from .enums import CapabilityMode


@dataclass(frozen=True)
class HostProfile:
    mode: CapabilityMode
    reason_code: str
    allowed_formats: tuple[str, ...]
    memory_mb: int
    free_disk_mb: int
    cups_ok: bool
    converter_available: bool
    platform: str
    arch: str
    observed_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def allow_new_intake(self) -> bool:
        return self.mode != CapabilityMode.DEGRADED

    @property
    def office_conversion(self) -> bool:
        return self.mode == CapabilityMode.ENHANCED and self.converter_available

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["mode"] = self.mode.value
        payload["observedAt"] = self.observed_at.isoformat()
        payload["allowNewIntake"] = self.allow_new_intake
        payload["allowedFormats"] = list(self.allowed_formats)
        return payload


ENHANCED_FORMATS = ("pdf", "jpg", "jpeg", "png", "docx", "pptx", "xlsx")
LEAN_FORMATS = ("pdf", "jpg", "jpeg", "png")
DEGRADED_FORMATS: tuple[str, ...] = ()


def evaluate_profile(
    *,
    memory_mb: int,
    free_disk_mb: int,
    cups_ok: bool,
    converter_available: bool,
    platform: str,
    arch: str,
    enhanced_min_memory_mb: int = 2048,
    enhanced_min_free_disk_mb: int = 1024,
    lean_min_memory_mb: int = 512,
    lean_min_free_disk_mb: int = 256,
    degraded_min_free_disk_mb: int = 256,
    load_per_core: float | None = None,
    max_load_per_core: float = 2.0,
) -> HostProfile:
    """Select Enhanced / Lean / Degraded from observed resources.

    Degraded is reserved for conditions under which new intake would be unsafe:
    no CUPS access, critically low disk/memory, or sustained excess load.
    An offline (but reachable) printer queue does not by itself block intake; it
    is surfaced through printer health and queue status.
    """
    def build(mode: CapabilityMode, reason: str, formats: tuple[str, ...]) -> HostProfile:
        return HostProfile(
            mode=mode,
            reason_code=reason,
            allowed_formats=formats,
            memory_mb=memory_mb,
            free_disk_mb=free_disk_mb,
            cups_ok=cups_ok,
            converter_available=converter_available,
            platform=platform,
            arch=arch,
        )

    if not cups_ok:
        return build(CapabilityMode.DEGRADED, "cups_unavailable", DEGRADED_FORMATS)
    if free_disk_mb < degraded_min_free_disk_mb:
        return build(CapabilityMode.DEGRADED, "spool_disk_low", DEGRADED_FORMATS)
    if memory_mb < lean_min_memory_mb:
        return build(CapabilityMode.DEGRADED, "memory_low", DEGRADED_FORMATS)
    if free_disk_mb < lean_min_free_disk_mb:
        return build(CapabilityMode.DEGRADED, "spool_disk_low", DEGRADED_FORMATS)
    if load_per_core is not None and load_per_core > max_load_per_core:
        return build(CapabilityMode.DEGRADED, "system_load_high", DEGRADED_FORMATS)

    if (
        memory_mb >= enhanced_min_memory_mb
        and free_disk_mb >= enhanced_min_free_disk_mb
        and converter_available
    ):
        return build(CapabilityMode.ENHANCED, "resources_and_converter_ok", ENHANCED_FORMATS)
    if converter_available:
        reason = "below_enhanced_thresholds"
    else:
        reason = "converter_unavailable"
    return build(CapabilityMode.LEAN, reason, LEAN_FORMATS)
