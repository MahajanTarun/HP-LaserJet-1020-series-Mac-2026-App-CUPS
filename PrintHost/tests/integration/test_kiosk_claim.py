from __future__ import annotations

from datetime import datetime, timedelta, timezone

from print_host.services.clock import FakeClock
from tests.support import create_draft, session_state, upload_pdf


def parse(value: str) -> datetime:
    return datetime.fromisoformat(value)


def test_kiosk_claim_extends_short_handoff_ttl_once(make_app) -> None:
    start = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    clock = FakeClock(start)
    client, ctx = make_app(clock=clock)

    created = client.post("/api/v1/sessions", json={"entryPoint": "kiosk"})
    assert created.status_code == 201
    body = created.json()
    token = body["sessionToken"]
    assert body["state"] == "DRAFT"
    initial_expiry = parse(body["expiresAt"])
    assert initial_expiry == start + timedelta(seconds=ctx.config.session.kiosk_handoff_seconds)

    clock.advance(100)
    status = session_state(client, token)
    assert status["claimed"] is False
    assert parse(status["expiresAt"]) == initial_expiry

    claimed = client.post(f"/api/v1/sessions/{token}/claim")
    assert claimed.status_code == 200
    first = claimed.json()
    assert first["claimed"] is True
    first_expiry = parse(first["expiresAt"])
    assert first_expiry == clock.now() + timedelta(seconds=ctx.config.session.ttl_seconds)

    clock.advance(100)
    again = client.post(f"/api/v1/sessions/{token}/claim")
    assert again.status_code == 200
    assert parse(again.json()["expiresAt"]) == first_expiry

    upload_pdf(client, token)
    assert session_state(client, token)["state"] == "DRAFT"


def test_lan_claim_marks_claimed_but_keeps_normal_ttl(make_app) -> None:
    from print_host.services.clock import FakeClock

    start = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    clock = FakeClock(start)
    client, _ctx = make_app(clock=clock)
    token = create_draft(client)
    before = parse(session_state(client, token)["expiresAt"])

    clock.advance(10)
    after = client.post(f"/api/v1/sessions/{token}/claim").json()
    assert after["claimed"] is True
    assert parse(after["expiresAt"]) == before


def test_kiosk_session_is_listed_in_operator_dashboard(make_app) -> None:
    client, ctx = make_app()
    created = client.post("/api/v1/sessions", json={"entryPoint": "kiosk"})
    token = created.json()["sessionToken"]
    client.post(f"/api/v1/sessions/{token}/claim")

    from print_host.services.operator_service import create_operator

    with ctx.session_factory() as db:
        create_operator(db, username="admin", password="correct horse battery")
        db.commit()
    login = client.post(
        "/operator/api/login",
        json={"username": "admin", "password": "correct horse battery"},
    )
    assert login.status_code == 200
    sessions = client.get("/operator/api/sessions").json()["sessions"]
    assert len(sessions) == 1
    assert sessions[0]["entryPoint"] == "kiosk"
    assert sessions[0]["state"] == "DRAFT"
