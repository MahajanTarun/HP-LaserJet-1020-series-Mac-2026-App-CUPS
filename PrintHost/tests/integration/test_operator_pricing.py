from __future__ import annotations

from print_host.config import clone_config
from print_host.domain.enums import OperatorRole
from print_host.services.operator_service import create_operator
from tests.support import create_draft, quote, upload_pdf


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


def test_operator_can_change_per_page_prices_for_new_quotes(make_app) -> None:
    client, ctx = make_app()
    csrf = login(client, ctx)
    overview = client.get("/operator/api/overview").json()
    assert overview["pricing"]["perPageBwMinor"] == ctx.config.pricing.per_page_bw_minor
    assert overview["pricing"]["perPageColorMinor"] == ctx.config.pricing.per_page_color_minor

    old_token = create_draft(client)
    upload_pdf(client, old_token, pages=1)
    old_total = quote(client, old_token)["totalMinor"]
    assert old_total == ctx.config.pricing.per_page_bw_minor

    response = client.post(
        "/operator/api/pricing",
        json={"perPageBwMinor": 1200, "perPageColorMinor": 2000},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200, response.text
    assert response.json()["pricing"]["perPageBwMinor"] == 1200

    # Existing quote is an immutable snapshot.
    unchanged = client.get(f"/api/v1/sessions/{old_token}").json()
    assert unchanged["quote"]["totalMinor"] == old_total

    new_token = create_draft(client)
    upload_pdf(client, new_token, pages=2)
    assert quote(client, new_token)["totalMinor"] == 2400

    audit = client.get("/operator/api/audit?limit=20").json()["events"]
    assert any(event["action"] == "pricing.updated" for event in audit)


def test_invalid_prices_are_rejected(make_app) -> None:
    client, ctx = make_app()
    csrf = login(client, ctx)
    zero = client.post(
        "/operator/api/pricing",
        json={"perPageBwMinor": 0, "perPageColorMinor": 0},
        headers={"X-CSRF-Token": csrf},
    )
    assert zero.status_code in {409, 422}
    negative = client.post(
        "/operator/api/pricing",
        json={"perPageBwMinor": -1, "perPageColorMinor": 100},
        headers={"X-CSRF-Token": csrf},
    )
    assert negative.status_code == 422
    huge = client.post(
        "/operator/api/pricing",
        json={"perPageBwMinor": 100_001, "perPageColorMinor": 100},
        headers={"X-CSRF-Token": csrf},
    )
    assert huge.status_code == 422


def test_print_worker_cannot_change_prices(make_app) -> None:
    client, ctx = make_app()
    csrf = login(client, ctx, username="worker", role=OperatorRole.PRINT_WORKER)
    response = client.post(
        "/operator/api/pricing",
        json={"perPageBwMinor": 900, "perPageColorMinor": 1800},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 403


def test_public_info_exposes_only_a_wifi_join_qr(make_app, app_config) -> None:
    config = clone_config(
        app_config,
        server={
            # Deferred hotspot fields must not expose text credentials either.
            "hotspot_ssid": "PrintHost-Test",
            "hotspot_url": "http://10.42.0.1:8090",
            "hotspot_password": "correct horse battery",
            "wifi_ssid": "Venue-Test",
            "wifi_password": "another secret phrase",
            "wifi_security": "wpa",
            "wifi_share": True,
        },
    )
    client, _ctx = make_app(config=config)
    response = client.get("/api/v1/public-info")
    body = response.text
    info = response.json()
    assert info["lanBaseUrl"] == app_config.public_url
    assert info["lanQrImageDataUrl"].startswith("data:image/svg+xml")
    assert info["venueWifi"]["joinQrImageDataUrl"].startswith("data:image/svg+xml")
    assert "hotspot" not in info
    for secret in (
        "PrintHost-Test",
        "correct horse battery",
        "Venue-Test",
        "another secret phrase",
    ):
        assert secret not in body
    assert "remoteBaseUrl" not in info


def test_public_info_has_no_wifi_option_by_default(app_client) -> None:
    info = app_client.get("/api/v1/public-info").json()
    assert info["venueWifi"] is None
    assert "hotspot" not in info
    assert info["lanQrImageDataUrl"].startswith("data:image/svg+xml")
