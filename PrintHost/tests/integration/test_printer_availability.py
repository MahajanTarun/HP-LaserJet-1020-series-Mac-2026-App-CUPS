from __future__ import annotations

from pathlib import Path

from tests.support import create_draft, quote, upload_pdf


def test_unavailable_queue_blocks_sessions_and_is_reported(make_app) -> None:
    client, ctx = make_app()
    queue = ctx.config.printing.default_queue

    ctx.gateway.set_queue_enabled(queue, False)  # type: ignore[attr-defined]
    created = client.post("/api/v1/sessions", json={"entryPoint": "lan"})
    assert created.status_code == 503
    assert created.json()["error"] == "printer_unavailable"

    public = client.get("/api/v1/public-info").json()
    assert public["printerAvailable"] is False
    assert public["printerStatus"]["available"] is False
    assert public["printerStatus"]["reason"] == "queue_disabled"
    assert public["acceptsNewSessions"] is False

    screen = client.get("/api/v1/screen").json()
    assert screen["printer"]["available"] is False
    assert screen["printer"]["reason"] == "queue_disabled"

    health = client.get("/healthz")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "degraded"
    assert body["printerReady"] is False
    assert body["checks"]["printer"] is False

    ctx.gateway.set_queue_enabled(queue, True)  # type: ignore[attr-defined]
    available = client.get("/api/v1/public-info").json()
    assert available["printerAvailable"] is True
    assert available["acceptsNewSessions"] is True
    assert client.post("/api/v1/sessions", json={"entryPoint": "lan"}).status_code == 201


def test_kiosk_overlay_and_customer_notice_exist(make_app) -> None:
    client, _ctx = make_app()
    customer = client.get("/start")
    assert 'id="printer-unavailable"' in customer.text
    assert "Printer unavailable" in customer.text

    screen = client.get("/screen")
    assert "Printer Unaccessible" in screen.text
    assert 'id="printer-overlay"' in screen.text
    assert 'id="screen-printer-pill"' in screen.text

    root = Path(__file__).resolve().parents[2]
    screen_js = (root / "print_host/web/static/screen.js").read_text()
    assert "renderPrinter" in screen_js
    assert "main.inert = !available" in screen_js


def test_payment_is_blocked_if_printer_becomes_unavailable(make_app) -> None:
    client, ctx = make_app()
    token = create_draft(client)
    upload_pdf(client, token)
    quoted = quote(client, token)
    queue = ctx.config.printing.default_queue

    ctx.gateway.set_queue_enabled(queue, False)  # type: ignore[attr-defined]
    payment = client.post(
        f"/api/v1/sessions/{token}/payment",
        json={"quoteVersion": quoted["quoteVersion"]},
    )
    assert payment.status_code == 409
    assert payment.json()["error"] == "printer_unavailable"

    ctx.gateway.set_queue_enabled(queue, True)  # type: ignore[attr-defined]
    allowed = client.post(
        f"/api/v1/sessions/{token}/payment",
        json={"quoteVersion": quoted["quoteVersion"]},
    )
    assert allowed.status_code == 200
