from __future__ import annotations

import pytest

from print_host.domain.enums import CapabilityMode
from print_host.domain.errors import SettingsInvalid
from print_host.domain.pricing import (
    PrinterCapabilities,
    PrintSettings,
    calculate_quote,
    parse_page_range,
)


def settings(**overrides) -> PrintSettings:
    base = {
        "copies": 1,
        "page_range": "all",
        "orientation": "auto",
        "media": "A4",
        "color": "bw",
        "duplex": "none",
        "collate": False,
        "fit_to_page": True,
        "quality": "normal",
        "preset": "default",
    }
    base.update(overrides)
    return PrintSettings(**base)


def round_trip_settings(**raw) -> PrintSettings:
    body = {
        "copies": 1,
        "pageRange": "all",
        "orientation": "auto",
        "media": "A4",
        "color": "bw",
        "duplex": "none",
        "collate": False,
        "fitToPage": True,
        "quality": "normal",
        "preset": "default",
    }
    body.update(raw)
    return PrintSettings.from_dict(
        body,
        capabilities=PrinterCapabilities(),
        max_copies=25,
    )


def test_parse_page_range_all_single_and_list() -> None:
    assert parse_page_range("all", 4) == [1, 2, 3, 4]
    assert parse_page_range("2", 4) == [2]
    assert parse_page_range("1-3, 5", 6) == [1, 2, 3, 5]


def test_parse_page_range_clips_to_document_and_deduplicates() -> None:
    assert parse_page_range("1-9", 3) == [1, 2, 3]
    assert parse_page_range("2,2,3", 4) == [2, 3]
    assert parse_page_range("9", 3) == []


@pytest.mark.parametrize("spec", ["0", "-1", "3-1", "one", "1-", "1;2"])
def test_parse_page_range_rejects_invalid_specs(spec: str) -> None:
    with pytest.raises(SettingsInvalid):
        parse_page_range(spec, 5)


def test_quote_is_deterministic_and_subtotal_is_page_arithmetic() -> None:
    quote = calculate_quote(
        [(1, 2), (2, 1)],
        settings(copies=2, page_range="1-2"),
        currency="INR",
        per_page_bw_minor=500,
        per_page_color_minor=1500,
        service_fee_minor=100,
        tax_basis_points=1800,
        rounding_minor=100,
    )
    # Two documents select 2 + 1 pages per copy, then 2 copies = 6 pages.
    assert quote.selected_pages_per_copy == 3
    assert quote.billing_pages == 6
    assert quote.subtotal_minor == 6 * 500 + 100
    assert quote.tax_minor == (3100 * 1800 + 5000) // 10_000
    assert quote.total_minor == 3700  # 3100 + 558 = 3658 -> rounded up to 3700
    assert quote.total_minor == ((quote.subtotal_minor + quote.tax_minor + 99) // 100) * 100
    assert [line.code for line in quote.lines] == ["printing", "service_fee", "tax", "rounding"]
    assert quote.lines[-1].amount_minor == quote.total_minor - (quote.subtotal_minor + quote.tax_minor)


def test_colour_uses_colour_page_price() -> None:
    quote = calculate_quote(
        [(1, 2)],
        settings(color="color", copies=1),
        currency="INR",
        per_page_bw_minor=500,
        per_page_color_minor=1500,
    )
    assert quote.total_minor == 3000
    assert quote.lines[0].unit_minor == 1500
    assert "per_page_color" in quote.price_rule_ids


def test_quote_requires_at_least_one_selected_page() -> None:
    with pytest.raises(SettingsInvalid):
        calculate_quote(
            [(1, 2)],
            settings(page_range="9-10"),
            currency="INR",
            per_page_bw_minor=500,
            per_page_color_minor=1500,
        )


def test_settings_validation_rejects_unsupported_printer_features() -> None:
    with pytest.raises(SettingsInvalid):
        round_trip_settings(color="color")
    with pytest.raises(SettingsInvalid):
        round_trip_settings(duplex="long-edge")
    with pytest.raises(SettingsInvalid):
        round_trip_settings(media="A3")


def test_settings_validation_rejects_unknown_keys_and_bad_types() -> None:
    with pytest.raises(SettingsInvalid):
        PrintSettings.from_dict(
            {"unknown": 1},
            capabilities=PrinterCapabilities(),
            max_copies=25,
        )
    with pytest.raises(SettingsInvalid):
        round_trip_settings(collate="yes")
    with pytest.raises(SettingsInvalid):
        round_trip_settings(copies=0)


def test_copy_limit_uses_the_lower_printer_or_host_limit() -> None:
    accepted = PrintSettings.from_dict(
        {"copies": 25},
        capabilities=PrinterCapabilities(max_copies=99),
        max_copies=25,
    )
    assert accepted.copies == 25
    with pytest.raises(SettingsInvalid):
        PrintSettings.from_dict(
            {"copies": 26},
            capabilities=PrinterCapabilities(max_copies=99),
            max_copies=25,
        )
    with pytest.raises(SettingsInvalid):
        PrintSettings.from_dict(
            {"copies": 6},
            capabilities=PrinterCapabilities(max_copies=5),
            max_copies=25,
        )
