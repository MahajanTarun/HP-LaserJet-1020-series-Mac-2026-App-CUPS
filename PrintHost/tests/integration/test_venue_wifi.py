from __future__ import annotations

from print_host.config import clone_config


def _config(app_config, **server):
    return clone_config(app_config, server=server)


def test_venue_wifi_returns_only_a_join_qr(make_app, app_config) -> None:
    client, _ = make_app(config=_config(
        app_config,
        wifi_share=True,
        wifi_ssid="Cafe-Net",
        wifi_password="correct horse battery",
        wifi_security="wpa",
    ))
    response = client.get("/api/v1/public-info")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    venue = response.json()["venueWifi"]
    assert venue["joinQrImageDataUrl"].startswith("data:image/svg+xml")

    # The credential is encoded in the QR and must never be returned as text.
    body = response.text
    assert "Cafe-Net" not in body
    assert "correct horse battery" not in body
    assert "wifiPassword" not in body
    assert "wifiSsid" not in body


def test_open_venue_wifi_still_has_no_text_credentials(make_app, app_config) -> None:
    client, _ = make_app(config=_config(
        app_config,
        wifi_share=True,
        wifi_ssid="Cafe-Open",
        wifi_password="",
        wifi_security="open",
    ))
    body = client.get("/api/v1/public-info").text
    assert "Cafe-Open" not in body
    assert "joinQrImageDataUrl" in body


def test_venue_wifi_is_absent_without_a_complete_configuration(make_app, app_config) -> None:
    unknown, _ = make_app(config=_config(
        app_config, wifi_share=True, wifi_ssid="Cafe", wifi_security="unknown"
    ))
    assert unknown.get("/api/v1/public-info").json()["venueWifi"] is None

    disabled, _ = make_app(config=_config(
        app_config,
        wifi_share=False,
        wifi_ssid="Cafe",
        wifi_password="correct horse battery",
        wifi_security="wpa",
    ))
    assert disabled.get("/api/v1/public-info").json()["venueWifi"] is None


def test_public_info_exposes_the_preview_margin(app_client) -> None:
    info = app_client.get("/api/v1/public-info").json()
    assert info["printer"]["marginMm"] > 0
