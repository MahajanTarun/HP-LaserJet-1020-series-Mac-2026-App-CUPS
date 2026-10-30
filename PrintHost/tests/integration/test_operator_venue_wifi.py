from __future__ import annotations

import json
import stat
from pathlib import Path

from print_host.config import clone_config
from print_host.domain.enums import OperatorRole
from print_host.services.operator_service import create_operator

SSID = "Cafe-Net"
PASSWORD = "correct horse battery"


def login(client, ctx, *, username="admin", role=OperatorRole.ADMIN):
    with ctx.session_factory() as db:
        create_operator(db, username=username, password="correct horse battery", role=role)
        db.commit()
    response = client.post(
        "/operator/api/login",
        json={"username": username, "password": "correct horse battery"},
    )
    assert response.status_code == 200, response.text
    return response.json()["csrfToken"]


def save(client, csrf, **overrides):
    payload = {
        "ssid": SSID,
        "security": "wpa",
        "password": PASSWORD,
        "share": True,
    }
    payload.update(overrides)
    return client.post(
        "/operator/api/venue-wifi",
        json=payload,
        headers={"X-CSRF-Token": csrf},
    )


def secret_path(ctx) -> Path:
    return Path(ctx.config.storage.database_path).parent / "venue_wifi.json"


def test_admin_can_set_and_clear_the_venue_wifi_qr(make_app, app_config) -> None:
    client, ctx = make_app()
    csrf = login(client, ctx)

    before = client.get("/operator/api/venue-wifi")
    assert before.status_code == 200
    assert before.json()["venueWifi"]["configured"] is False
    assert "password" not in before.text.lower().replace("haspassword", "")
    assert client.get("/api/v1/public-info").json()["venueWifi"] is None

    response = save(client, csrf)
    assert response.status_code == 200, response.text
    venue = response.json()["venueWifi"]
    assert venue["configured"] is True
    assert venue["ssid"] == SSID
    assert venue["security"] == "wpa"
    assert venue["hasPassword"] is True
    assert venue["source"] == "operator"
    assert venue["joinQrImageDataUrl"].startswith("data:image/svg+xml")
    assert PASSWORD not in response.text

    # The credential is in a private file, not the ledger or audit trail.
    stored = secret_path(ctx)
    assert stored.is_file()
    assert stat.S_IMODE(stored.stat().st_mode) == 0o600
    assert json.loads(stored.read_text())["password"] == PASSWORD
    with ctx.session_factory() as db:
        from sqlalchemy import select

        from print_host.persistence.orm import AuditEvent, AppSetting

        audit_blob = " ".join(row.metadata_json for row in db.scalars(select(AuditEvent)))
        settings_blob = " ".join(row.value_json for row in db.scalars(select(AppSetting)))
    assert PASSWORD not in audit_blob
    assert PASSWORD not in settings_blob
    assert any(
        event["action"] == "wifi.updated" for event in client.get("/operator/api/audit").json()["events"]
    )

    public = client.get("/api/v1/public-info")
    assert public.json()["venueWifi"]["joinQrImageDataUrl"].startswith("data:image/svg+xml")
    assert SSID not in public.text
    assert PASSWORD not in public.text

    cleared = client.post(
        "/operator/api/venue-wifi/clear",
        headers={"X-CSRF-Token": csrf},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["venueWifi"]["configured"] is False
    assert not stored.exists()
    assert client.get("/api/v1/public-info").json()["venueWifi"] is None
    assert any(
        event["action"] == "wifi.cleared" for event in client.get("/operator/api/audit").json()["events"]
    )


def test_blank_password_keeps_the_stored_credential(make_app) -> None:
    client, ctx = make_app()
    csrf = login(client, ctx)
    assert save(client, csrf).status_code == 200

    renamed = save(client, csrf, ssid="Cafe-Renamed", password="")
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["venueWifi"]["ssid"] == "Cafe-Renamed"
    assert renamed.json()["venueWifi"]["hasPassword"] is True
    assert client.get("/api/v1/public-info").json()["venueWifi"] is not None

    hidden = save(client, csrf, ssid="Cafe-Renamed", password="", share=False)
    assert hidden.status_code == 200
    assert hidden.json()["venueWifi"]["configured"] is False
    assert hidden.json()["venueWifi"]["hasPassword"] is True
    assert client.get("/api/v1/public-info").json()["venueWifi"] is None

    shown = save(client, csrf, ssid="Cafe-Renamed", password="", share=True)
    assert shown.json()["venueWifi"]["configured"] is True
    assert client.get("/api/v1/public-info").json()["venueWifi"] is not None


def test_open_network_never_keeps_a_password(make_app) -> None:
    client, ctx = make_app()
    csrf = login(client, ctx)

    response = save(client, csrf, security="open", password="")
    assert response.status_code == 200, response.text
    assert response.json()["venueWifi"]["hasPassword"] is False
    assert response.json()["venueWifi"]["configured"] is True
    assert json.loads(secret_path(ctx).read_text())["password"] == ""

    # A leftover password field is dropped when the operator chooses an open
    # network, so the UI can hide the field without clearing it first.
    dropped = save(client, csrf, security="open", password=PASSWORD)
    assert dropped.status_code == 200
    assert dropped.json()["venueWifi"]["hasPassword"] is False

    # Switching back to WPA with a too-short secret is rejected.
    assert save(client, csrf, security="wpa", password="short").status_code == 422
    assert save(client, csrf, ssid="   ").status_code == 422


def test_non_admin_can_read_but_not_change_the_qr(make_app) -> None:
    client, ctx = make_app()
    csrf = login(client, ctx, username="worker", role=OperatorRole.PRINT_WORKER)

    assert client.get("/operator/api/venue-wifi").status_code == 200
    denied = save(client, csrf)
    assert denied.status_code == 403
    assert client.get("/api/v1/public-info").json()["venueWifi"] is None


def test_operator_override_beats_environment_and_clear_reverts(make_app, app_config) -> None:
    config = clone_config(
        app_config,
        server={
            "wifi_share": True,
            "wifi_ssid": "Venue-Env",
            "wifi_password": "environment secret",
            "wifi_security": "wpa",
        },
    )
    client, ctx = make_app(config=config)
    csrf = login(client, ctx)

    assert client.get("/operator/api/venue-wifi").json()["venueWifi"]["source"] == "config"
    assert client.get("/api/v1/public-info").json()["venueWifi"] is not None

    saved = save(client, csrf, ssid="Venue-Override", password="override secret")
    assert saved.status_code == 200, saved.text
    assert saved.json()["venueWifi"]["source"] == "operator"
    assert ctx.venue_wifi.effective().ssid == "Venue-Override"

    cleared = client.post(
        "/operator/api/venue-wifi/clear",
        headers={"X-CSRF-Token": csrf},
    )
    assert cleared.json()["venueWifi"]["source"] == "config"
    assert ctx.venue_wifi.effective().ssid == "Venue-Env"
    assert client.get("/api/v1/public-info").json()["venueWifi"] is not None
