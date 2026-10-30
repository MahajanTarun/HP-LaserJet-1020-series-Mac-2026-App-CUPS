from __future__ import annotations

from print_host.domain.pricing import PrintSettings
from print_host.services.cups_gateway import QueueInfo, cups_options
from print_host.services.qr_service import wifi_qr_content


def test_wifi_qr_payload_escapes_special_characters() -> None:
    payload = wifi_qr_content('Print;Host,Wi:Fi"', "pa;ss,wo:rd\\")
    assert payload.startswith("WIFI:T:WPA;S:")
    assert payload.endswith(";H:false;;")
    assert "Print\\;Host\\,Wi\\:Fi\\\"" in payload
    assert "pa\\;ss\\,wo\\:rd\\\\" in payload


def test_open_wifi_qr_has_no_password() -> None:
    from print_host.services.qr_service import wifi_qr_content

    payload = wifi_qr_content("PrintSpot-Open", security="open")
    assert payload == "WIFI:T:nopass;S:PrintSpot-Open;H:false;;"
    assert "P:" not in payload


def test_wifi_qr_payload_is_stable_for_a_normal_venue() -> None:
    assert wifi_qr_content("PrintHost-Cafe", "correct horse battery") == (
        "WIFI:T:WPA;S:PrintHost-Cafe;P:correct horse battery;H:false;;"
    )


def test_queue_info_serialises_for_the_operator_api() -> None:
    payload = QueueInfo(
        queue="HP_LaserJet_1020",
        display_name="HP LaserJet 1020 Plus",
        enabled=True,
        accepting=True,
        state="idle",
        detail="idle",
        device_uri="usb://HP/1020",
        reasons=("toner-low",),
    ).to_dict()
    assert payload["queue"] == "HP_LaserJet_1020"
    assert payload["reasons"] == ["toner-low"]
    assert payload["displayName"] == "HP LaserJet 1020 Plus"
    assert payload["deviceUri"] == "usb://HP/1020"
    assert "display_name" not in payload
    assert "device_uri" not in payload


def test_default_options_are_explicit_and_allowlisted() -> None:
    options = cups_options(PrintSettings())
    assert options == [
        "-o",
        "media=A4",
        "-o",
        "print-color-mode=monochrome",
        "-o",
        "fit-to-page",
        "-o",
        "print-quality=4",
    ]


def test_every_supported_setting_maps_to_cups_options() -> None:
    options = cups_options(
        PrintSettings(
            copies=3,
            page_range="1-3,5",
            orientation="landscape",
            media="Letter",
            color="color",
            duplex="long-edge",
            collate=True,
            fit_to_page=True,
            quality="draft",
        )
    )
    pairs = dict(zip(options[0::2], options[1::2]))
    assert pairs["-o"]  # all entries are -o/value pairs
    assert "orientation-requested=4" in options
    assert "media=Letter" in options
    assert "print-color-mode=color" in options
    assert "sides=two-sided-long-edge" in options
    assert "collate=true" in options
    assert "fit-to-page" in options
    assert "print-quality=3" in options
    assert "page-ranges=1-3,5" in options
    assert options.count("-o") == 8


def test_auto_orientation_does_not_force_a_rotation() -> None:
    assert "orientation-requested=3" not in cups_options(PrintSettings(orientation="auto"))
    assert "orientation-requested=4" not in cups_options(PrintSettings(orientation="auto"))


def test_page_range_all_is_not_sent_to_cups() -> None:
    assert not any(item.startswith("page-ranges=") for item in cups_options(PrintSettings(page_range="all")))


def test_no_shell_metacharacters_are_emitted_from_validated_settings() -> None:
    options = cups_options(PrintSettings(page_range="1-3,5"))
    assert all(";" not in item and "|" not in item and "&" not in item for item in options)


def test_job_status_matches_exact_job_line() -> None:
    from print_host.services.cups_gateway import CupsPrinterGateway

    output = "HP_LaserJet_1020-43 user 2048 Tue Oct 27 19:15:44 2026\nHP_LaserJet_1020-44 user 2048 Tue Oct 27 19:20:00 2026\n"
    assert CupsPrinterGateway._job_line(output, "HP_LaserJet_1020-44") is not None
    assert CupsPrinterGateway._job_line(output, "HP_LaserJet_1020-4") is None
    assert CupsPrinterGateway._job_line(output, "HP_LaserJet_1020-999") is None


def test_offline_queue_alert_marks_printer_unavailable(app_config, monkeypatch) -> None:
    import subprocess

    from print_host.services.cups_gateway import CupsPrinterGateway

    gateway = CupsPrinterGateway(app_config)
    outputs = {
        ("lpstat", "-l", "-p", "HP_LaserJet_1020"): "printer HP_LaserJet_1020 is idle. enabled\n\tAlerts: offline-report",
        ("lpstat", "-a", "HP_LaserJet_1020"): "HP_LaserJet_1020 accepting requests",
        ("lpstat", "-v", "HP_LaserJet_1020"): "device for HP_LaserJet_1020: usb://HP/1020",
    }

    def fake_run(args, timeout=None):
        return subprocess.CompletedProcess(args, 0, outputs[tuple(args)], "")

    monkeypatch.setattr(gateway, "_run", fake_run)
    info = gateway.queue_info("HP_LaserJet_1020")
    assert info.available is False
    assert info.unavailable_reason == "offline-report"
    assert "offline-report" in info.reasons


def test_healthy_queue_is_available(app_config, monkeypatch) -> None:
    import subprocess

    from print_host.services.cups_gateway import CupsPrinterGateway

    gateway = CupsPrinterGateway(app_config)
    outputs = {
        ("lpstat", "-l", "-p", "HP_LaserJet_1020"): "printer HP_LaserJet_1020 is idle. enabled",
        ("lpstat", "-a", "HP_LaserJet_1020"): "HP_LaserJet_1020 accepting requests",
        ("lpstat", "-v", "HP_LaserJet_1020"): "device for HP_LaserJet_1020: usb://HP/1020",
    }

    def fake_run(args, timeout=None):
        return subprocess.CompletedProcess(args, 0, outputs[tuple(args)], "")

    monkeypatch.setattr(gateway, "_run", fake_run)
    info = gateway.queue_info("HP_LaserJet_1020")
    assert info.available is True
    assert info.unavailable_reason is None
