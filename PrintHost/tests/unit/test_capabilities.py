from __future__ import annotations

from print_host.domain.capabilities import (
    DEGRADED_FORMATS,
    ENHANCED_FORMATS,
    LEAN_FORMATS,
    evaluate_profile,
)
from print_host.domain.enums import CapabilityMode


def profile(**overrides):
    values = {
        "memory_mb": 1024,
        "free_disk_mb": 2048,
        "cups_ok": True,
        "converter_available": False,
        "platform": "linux",
        "arch": "aarch64",
    }
    values.update(overrides)
    return evaluate_profile(**values)


def test_default_host_without_converter_is_lean() -> None:
    result = profile()
    assert result.mode == CapabilityMode.LEAN
    assert result.reason_code == "converter_unavailable"
    assert result.allowed_formats == LEAN_FORMATS
    assert result.allow_new_intake
    assert not result.office_conversion


def test_enhanced_requires_resources_and_converter() -> None:
    result = profile(memory_mb=4096, free_disk_mb=4096, converter_available=True)
    assert result.mode == CapabilityMode.ENHANCED
    assert result.allowed_formats == ENHANCED_FORMATS
    assert result.office_conversion


def test_enhanced_resources_without_converter_stay_lean() -> None:
    result = profile(memory_mb=8192, free_disk_mb=8192, converter_available=False)
    assert result.mode == CapabilityMode.LEAN
    assert result.reason_code == "converter_unavailable"
    assert result.allowed_formats == LEAN_FORMATS


def test_converter_with_lean_resources_stays_lean() -> None:
    result = profile(memory_mb=1024, free_disk_mb=512, converter_available=True)
    assert result.mode == CapabilityMode.LEAN
    assert result.reason_code == "below_enhanced_thresholds"


def test_cups_unavailable_degrades_and_blocks_intake() -> None:
    result = profile(cups_ok=False)
    assert result.mode == CapabilityMode.DEGRADED
    assert result.reason_code == "cups_unavailable"
    assert result.allowed_formats == DEGRADED_FORMATS
    assert not result.allow_new_intake


def test_low_disk_memory_and_load_degrade() -> None:
    assert profile(free_disk_mb=100).reason_code == "spool_disk_low"
    assert profile(memory_mb=256).mode == CapabilityMode.DEGRADED
    assert profile(memory_mb=256).reason_code == "memory_low"
    assert profile(load_per_core=9.0, max_load_per_core=2.0).reason_code == "system_load_high"


def test_host_profile_serialises_public_capabilities() -> None:
    payload = profile().to_dict()
    assert payload["mode"] == "LEAN"
    assert payload["allowedFormats"] == list(LEAN_FORMATS)
    assert payload["allowNewIntake"] is True
    assert "observedAt" in payload
