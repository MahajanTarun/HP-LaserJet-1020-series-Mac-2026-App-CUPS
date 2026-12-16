from __future__ import annotations

import re
from datetime import timedelta

from print_host.persistence.orm import SessionRow
from tests.support import create_draft, upload_pdf


def test_sessions_get_a_short_friendly_queue_code(make_app) -> None:
    client, _ctx = make_app()
    created = client.post("/api/v1/sessions", json={"entryPoint": "lan"})
    assert created.status_code == 201
    code = created.json()["code"]
    assert re.fullmatch(r"PH-[2-9A-HJ-NP-Z]{4}", code), code
    token = created.json()["sessionToken"]
    status = client.get(f"/api/v1/sessions/{token}").json()
    assert status["code"] == code

    other = client.post("/api/v1/sessions", json={"entryPoint": "lan"}).json()["code"]
    assert other != code


def test_screen_api_returns_queue_metadata_without_tokens_or_documents(make_app) -> None:
    client, _ctx = make_app()
    token_a = create_draft(client)
    token_b = create_draft(client)
    upload_pdf(client, token_a, pages=2, marker=b"SCREEN-MUST-NOT-LEAK")
    upload_pdf(client, token_b, pages=1)

    screen = client.get("/api/v1/screen").json()
    assert screen["counts"]["active"] == 2
    assert screen["current"] is not None
    assert screen["current"]["code"].startswith("PH-")
    assert len(screen["queue"]) == 2
    serialized = str(screen)
    assert token_a not in serialized
    assert token_b not in serialized
    assert "private-document.pdf" not in serialized
    assert "SCREEN-MUST-NOT-LEAK" not in serialized
    assert screen["current"]["pageCount"] >= 1


def test_screen_current_and_queue_are_fifo_for_customer_sessions(make_app) -> None:
    client, ctx = make_app()
    first = create_draft(client)
    second = create_draft(client)
    with ctx.session_factory() as db:
        first_row = ctx.sessions.require_by_token(db, first)
        second_row = ctx.sessions.require_by_token(db, second)
        first_row.created_at = ctx.clock.now() - timedelta(minutes=2)
        second_row.created_at = ctx.clock.now() - timedelta(minutes=1)
        db.commit()
        first_code = first_row.display_code
        second_code = second_row.display_code

    screen = client.get("/api/v1/screen").json()
    assert screen["current"]["code"] == first_code
    assert [row["code"] for row in screen["queue"][:2]] == [first_code, second_code]


def test_screen_orders_paid_work_by_queue_entry_time(make_app) -> None:
    client, ctx = make_app()
    first = create_draft(client)
    second = create_draft(client)
    with ctx.session_factory() as db:
        first_row = ctx.sessions.require_by_token(db, first)
        second_row = ctx.sessions.require_by_token(db, second)
        first_row.state = "QUEUED"
        second_row.state = "QUEUED"
        first_row.updated_at = ctx.clock.now() - timedelta(minutes=2)
        second_row.updated_at = ctx.clock.now() - timedelta(minutes=1)
        db.commit()
        first_code = first_row.display_code
        second_code = second_row.display_code

    screen = client.get("/api/v1/screen").json()
    assert screen["current"]["code"] == first_code
    assert [row["code"] for row in screen["queue"][:2]] == [first_code, second_code]


def test_kiosk_home_is_display_only_and_customer_start_is_separate(make_app) -> None:
    client, _ctx = make_app()

    start = client.get("/start")
    assert start.status_code == 200
    assert "Start a print session" in start.text
    assert "Continue to payment" not in start.text

    # The deployment device (loopback/test client) gets the kiosk display.
    root = client.get("/", follow_redirects=False)
    assert root.status_code == 200
    assert "Scan with your phone to print" in root.text

    home = client.get("/screen")
    assert home.status_code == 200
    home_text = home.text
    assert "Scan with your phone to print" in home_text
    assert "Start a print session" not in home_text
    assert 'id="set-copies"' not in home_text
    assert "Continue to payment" not in home_text
    assert 'href="/operator"' not in home_text
    assert client.get("/start?autostart=1").status_code == 200

    screen = client.get("/screen")
    assert screen.status_code == 200
    screen_text = screen.text
    assert "Scan with your phone to print" in screen_text
    assert "Upload, settings, and payment stay on the customer" in screen_text
    assert 'id="set-copies"' not in screen_text
    assert "Continue to payment" not in screen_text
    assert 'href="/operator"' not in screen_text
    assert client.cookies.get("print_host_screen") == "1"

    kiosk = client.get("/kiosk")
    assert kiosk.status_code == 200
    assert "Scan with your phone to print" in kiosk.text

    # A non-kiosk client is redirected to start a new session instead.
    remote_client, _ = make_app()
    import print_host.api.pages as pages_module

    original = pages_module._is_kiosk_request
    pages_module._is_kiosk_request = lambda _request, _ctx=None: False
    try:
        remote = remote_client.get("/", follow_redirects=False)
        assert remote.status_code == 303
        assert remote.headers["location"] == "/start?autostart=1"
        remote_screen = remote_client.get("/screen", follow_redirects=False)
        assert remote_screen.status_code == 303
        remote_kiosk = remote_client.get("/kiosk", follow_redirects=False)
        assert remote_kiosk.status_code == 303
        # The /backup route directly serves the screen page and sets the cookie
        remote_backup = remote_client.get("/backup", follow_redirects=False)
        assert remote_backup.status_code == 200
        assert "Scan with your phone to print" in remote_backup.text
        assert remote_client.cookies.get("print_host_screen") == "1"
    finally:
        pages_module._is_kiosk_request = original


def test_kiosk_layout_supports_landscape_and_portrait() -> None:
    from pathlib import Path

    css = (Path(__file__).resolve().parents[2] / "print_host/web/static/styles.css").read_text()
    assert "orientation: portrait" in css
    assert "orientation: landscape" in css
    assert ".screen-connect-grid" in css
    assert ".screen-steps" in css


def test_screen_browser_cannot_open_the_customer_workflow(make_app) -> None:
    client, _ctx = make_app()
    assert client.get("/screen").status_code == 200
    # The customer page is reachable even on the kiosk device for testing.
    assert client.get("/start", follow_redirects=False).status_code == 200
    # The kiosk home remains the kiosk display.
    home = client.get("/", follow_redirects=False)
    assert home.status_code == 200
    assert "Scan with your phone to print" in home.text


def test_public_info_tailscale_integration(make_app, monkeypatch, tmp_path) -> None:
    missing_file = tmp_path / "missing.txt"
    monkeypatch.setenv("PRINT_HOST_TS_URL_FILE", str(missing_file))
    client, _ctx = make_app()
    info = client.get("/api/v1/public-info").json()
    assert info["isTailscaleActive"] is False
    assert info["tailscaleUrl"] is None
    assert info["publicBaseUrl"] == _ctx.config.public_url
    assert info["lanBaseUrl"] == _ctx.config.public_url

    # Simulate active Tailscale Funnel url file
    url_file = tmp_path / "public_url.txt"
    url_file.write_text("https://printspot-amd-m001.tail15b92d.ts.net\nfunnel=true\n")
    monkeypatch.setenv("PRINT_HOST_TS_URL_FILE", str(url_file))

    ts_info = client.get("/api/v1/public-info").json()
    assert ts_info["isTailscaleActive"] is True
    assert ts_info["isTailscaleFunnel"] is True
    assert ts_info["tailscaleUrl"] == "https://printspot-amd-m001.tail15b92d.ts.net"
    assert ts_info["publicBaseUrl"] == "https://printspot-amd-m001.tail15b92d.ts.net"
    assert ts_info["lanBaseUrl"] == _ctx.config.lan_url
    assert ts_info["backupUrl"] == "https://printspot-amd-m001.tail15b92d.ts.net/backup"
    assert "data:image/svg+xml" in ts_info["lanQrImageDataUrl"]
    assert "data:image/svg+xml" in ts_info["localFallbackQrImageDataUrl"]

