from __future__ import annotations

from fastapi.testclient import TestClient

from print_host.config import clone_config
from print_host.main import create_app


def test_trusted_cidrs_restrict_operator_but_not_customer_routes(app_config) -> None:
    config = clone_config(
        app_config,
        server={"trusted_lan_cidrs": ["127.0.0.1/32", "192.168.10.0/24"]},
    )
    app = create_app(config, start_workers=False)
    with TestClient(app, client=("192.168.10.24", 53100)) as trusted:
        # Passed the network gate; the operator endpoint then requests login.
        assert trusted.get("/operator/api/session").status_code == 401
        assert trusted.get("/operator").status_code == 200
        assert trusted.get("/start").status_code == 200

    app = create_app(config, start_workers=False)
    with TestClient(app, client=("10.42.0.24", 53100)) as guest:
        assert guest.get("/start").status_code == 200
        restricted = guest.get("/operator/api/session")
        assert restricted.status_code == 403
        assert restricted.json()["error"] == "operator_network_restricted"
        assert guest.get("/operator").status_code == 403


def test_forwarded_headers_cannot_spoof_a_trusted_network(app_config) -> None:
    config = clone_config(
        app_config,
        server={"trusted_lan_cidrs": ["127.0.0.1/32"]},
    )
    app = create_app(config, start_workers=False)
    with TestClient(app, client=("10.42.0.24", 53100)) as guest:
        response = guest.get(
            "/operator/api/session",
            headers={"X-Forwarded-For": "127.0.0.1"},
        )
        assert response.status_code == 403
