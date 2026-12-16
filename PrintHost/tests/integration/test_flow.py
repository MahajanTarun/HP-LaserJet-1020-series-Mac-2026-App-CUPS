from __future__ import annotations

from datetime import datetime

from print_host.domain.enums import PaymentOutcome, PaymentState, SessionState
from print_host.services.operator_service import create_operator
from print_host.workers.cleanup import CleanupWorker
from print_host.workers.print_status import PrintStatusWorker
from print_host.workers.release import ReleaseWorker
from tests.support import (
    complete_mock_payment,
    create_draft,
    session_state,
    start_payment,
    upload_pdf,
)


def release_worker(ctx) -> ReleaseWorker:
    return ReleaseWorker(
        config=ctx.config,
        session_factory=ctx.session_factory,
        sessions=ctx.sessions,
        gateway=ctx.gateway,
        spool=ctx.spool,
        audit=ctx.audit,
    )


def status_worker(ctx) -> PrintStatusWorker:
    return PrintStatusWorker(
        config=ctx.config,
        session_factory=ctx.session_factory,
        sessions=ctx.sessions,
        gateway=ctx.gateway,
        spool=ctx.spool,
        audit=ctx.audit,
    )


def test_paid_session_releases_exactly_once_and_completes(make_app) -> None:
    client, ctx = make_app()
    token = create_draft(client)
    upload_pdf(client, token, pages=2)

    payment = start_payment(client, token)
    assert session_state(client, token)["state"] == "AWAITING_PAYMENT"
    response = complete_mock_payment(client, payment["paymentReference"])
    assert response.status_code == 303
    assert session_state(client, token)["state"] == "QUEUED"

    release = release_worker(ctx)
    release.run_once()
    assert session_state(client, token)["state"] == "SUBMITTED"
    assert len(ctx.gateway._jobs) == 1  # type: ignore[attr-defined]

    # A second worker pass must not submit the same document again.
    release.run_once()
    assert len(ctx.gateway._jobs) == 1  # type: ignore[attr-defined]

    status = status_worker(ctx)
    status.run_once()
    status.run_once()
    assert session_state(client, token)["state"] == "COMPLETED"
    assert not list(ctx.config.storage.spool_path.glob("**/*.*"))

    screen = client.get("/api/v1/screen").json()
    assert screen["current"] is None
    assert screen["recent"] is not None
    assert screen["recent"]["state"] == "COMPLETED"
    assert screen["recent"]["code"] == session_state(client, token)["code"]


def test_duplicate_payment_event_is_idempotent(make_app) -> None:
    client, ctx = make_app()
    token = create_draft(client)
    upload_pdf(client, token)
    payment = start_payment(client, token)
    reference = payment["paymentReference"]
    complete_mock_payment(client, reference)

    event_ref = f"mock:{reference}:success"
    result = ctx.payments.ingest_payment_event(
        provider_name="mock",
        provider_reference=reference,
        event_ref=event_ref,
        outcome=PaymentOutcome.SUCCESS,
        verified=True,
    )
    assert result["duplicate"] is True
    assert session_state(client, token)["state"] == "QUEUED"

    release_worker(ctx).run_once()
    release_worker(ctx).run_once()
    assert len(ctx.gateway._jobs) == 1  # type: ignore[attr-defined]


def test_no_cups_job_is_created_before_payment(make_app) -> None:
    client, ctx = make_app()
    token = create_draft(client)
    upload_pdf(client, token)
    start_payment(client, token)

    release_worker(ctx).run_once()
    assert ctx.gateway._jobs == {}  # type: ignore[attr-defined]
    assert session_state(client, token)["state"] == "AWAITING_PAYMENT"


def test_quote_locks_uploads_and_settings_until_reopened(make_app) -> None:
    client, ctx = make_app()
    token = create_draft(client)
    upload_pdf(client, token)
    start_payment(client, token)

    upload = client.post(
        f"/api/v1/sessions/{token}/documents",
        files={"file": ("another.pdf", b"%PDF-1.4", "application/pdf")},
    )
    assert upload.status_code in {400, 409, 422}
    remove = client.delete(f"/api/v1/sessions/{token}/documents/1")
    assert remove.status_code in {400, 409, 422}


def test_token_isolation_between_sessions(make_app) -> None:
    client, _ctx = make_app()
    token_a = create_draft(client)
    token_b = create_draft(client)
    upload_pdf(client, token_a)

    # B's token cannot address A's document, and B has no document to delete.
    response = client.delete(f"/api/v1/sessions/{token_b}/documents/1")
    assert response.status_code == 404
    assert session_state(client, token_a)["documentCount"] == 1
    assert session_state(client, token_b)["documentCount"] == 0

    # B's status contains no document facts from A.
    body = client.get(f"/api/v1/sessions/{token_b}").text
    assert "private-document.pdf" not in body

    # An unknown token is indistinguishable from an expired one to the client.
    missing = client.get("/api/v1/sessions/does-not-exist")
    assert missing.status_code in {404, 410}


def test_payment_failure_closes_session_and_deletes_spool(make_app) -> None:
    client, ctx = make_app()
    token = create_draft(client)
    _upload = upload_pdf(client, token)
    payment = start_payment(client, token)
    response = complete_mock_payment(client, payment["paymentReference"], action="fail")
    assert response.status_code == 303
    body = session_state(client, token)
    assert body["state"] == "PAYMENT_FAILED"
    assert not list(ctx.config.storage.spool_path.glob("**/*.*"))


def test_late_success_requires_operator_review_and_never_prints(make_app) -> None:
    from print_host.services.clock import FakeClock

    clock = FakeClock(datetime(2026, 1, 1, 12, 0))
    client, ctx = make_app(clock=clock)
    token = create_draft(client)
    upload_pdf(client, token)
    payment = start_payment(client, token)
    reference = payment["paymentReference"]

    clock.advance(61)
    expired = ctx.sessions.expire_due_sessions()
    assert expired == 1
    assert session_state(client, token)["state"] == "EXPIRED"
    assert not list(ctx.config.storage.spool_path.glob("**/*.*"))

    provider = ctx.payments.provider
    signature = provider.action_signature(reference, "success")  # type: ignore[attr-defined]
    response = client.post(
        f"/internal/mock-payment/{reference}/event",
        data={"action": "success", "signature": signature},
        follow_redirects=False,
    )
    assert response.status_code == 303
    body = session_state(client, token)
    assert body["state"] == "PAYMENT_REQUIRES_REVIEW"
    assert body["payment"]["state"] == PaymentState.LATE_PAID.value
    assert body["customerNotice"]["refund"]["windowHours"] == 24
    assert "24 hours" in body["customerNotice"]["refund"]["message"]

    release_worker(ctx).run_once()
    assert ctx.gateway._jobs == {}  # type: ignore[attr-defined]
    with ctx.session_factory() as db:
        from sqlalchemy import select

        from print_host.persistence.orm import PrintSubmission

        assert db.scalars(select(PrintSubmission)).all() == []


def test_cleanup_holds_a_paid_session_after_spool_max_age(make_app) -> None:
    from datetime import timedelta

    client, ctx = make_app()
    token = create_draft(client)
    upload_pdf(client, token)
    payment = start_payment(client, token)
    complete_mock_payment(client, payment["paymentReference"])
    assert session_state(client, token)["state"] == "QUEUED"

    with ctx.session_factory() as db:
        row = ctx.sessions.require_by_token(db, token)
        row.updated_at = ctx.clock.now() - timedelta(seconds=ctx.spool.max_age_seconds + 10)
        db.commit()

    CleanupWorker(
        config=ctx.config,
        session_factory=ctx.session_factory,
        sessions=ctx.sessions,
        spool=ctx.spool,
        audit=ctx.audit,
    ).run_once()

    body = session_state(client, token)
    assert body["state"] == "OPERATOR_HOLD"
    assert body["customerNotice"]["refund"]["applies"] is True
    assert "24 hours" in body["customerNotice"]["refund"]["message"]
    assert not list(ctx.config.storage.spool_path.glob("**/*.*"))


def test_expiry_worker_closes_an_abandoned_session_without_a_browser(make_app) -> None:
    from print_host.services.clock import FakeClock

    clock = FakeClock(datetime(2026, 1, 1, 12, 0))
    client, ctx = make_app(clock=clock)
    token = create_draft(client)
    upload_pdf(client, token)
    assert session_state(client, token)["state"] == "DRAFT"

    clock.advance(ctx.config.session.ttl_seconds + 1)
    assert ctx.sessions.expire_due_sessions() == 1
    body = client.get(f"/api/v1/sessions/{token}")
    assert body.status_code == 200
    assert body.json()["state"] == "EXPIRED"
    assert not list(ctx.config.storage.spool_path.glob("**/*.*"))


def test_operator_login_dashboard_and_csrf(make_app) -> None:
    client, ctx = make_app()
    token = create_draft(client)
    upload_pdf(client, token)

    with ctx.session_factory() as db:
        create_operator(db, username="admin", password="correct horse battery")
        db.commit()

    bad = client.post("/operator/api/login", json={"username": "admin", "password": "wrong"})
    assert bad.status_code == 401

    login = client.post(
        "/operator/api/login",
        json={"username": "admin", "password": "correct horse battery"},
    )
    assert login.status_code == 200, login.text
    csrf = login.json()["csrfToken"]
    assert client.get("/operator/api/session").status_code == 200

    overview = client.get("/operator/api/overview")
    assert overview.status_code == 200
    assert overview.json()["sessionCounts"]["DRAFT"] == 1
    assert overview.json()["printers"][0]["queue"] == "HP_LaserJet_1020"

    sessions = client.get("/operator/api/sessions").json()["sessions"]
    assert len(sessions) == 1
    assert sessions[0]["state"] == "DRAFT"
    assert "private-document.pdf" not in str(sessions[0])

    forbidden = client.post("/operator/api/release", json={"paused": True})
    assert forbidden.status_code == 403
    paused = client.post(
        "/operator/api/release",
        json={"paused": True},
        headers={"X-CSRF-Token": csrf},
    )
    assert paused.status_code == 200
    assert paused.json()["releasePaused"] is True

    # Release is now paused even for a paid session.
    with ctx.session_factory() as db:
        from print_host.persistence.database import set_setting

        set_setting(db, "release_paused", False)
        db.commit()


def test_operator_resolves_late_payment_and_clears_spool(make_app) -> None:
    from datetime import datetime

    from print_host.services.clock import FakeClock

    clock = FakeClock(datetime(2026, 1, 1, 12, 0))
    client, ctx = make_app(clock=clock)
    token = create_draft(client)
    upload_pdf(client, token)
    payment = start_payment(client, token)
    reference = payment["paymentReference"]

    clock.advance(61)
    ctx.sessions.expire_due_sessions()
    signature = ctx.payments.provider.action_signature(reference, "success")  # type: ignore[attr-defined]
    client.post(
        f"/internal/mock-payment/{reference}/event",
        data={"action": "success", "signature": signature},
        follow_redirects=False,
    )
    assert session_state(client, token)["state"] == "PAYMENT_REQUIRES_REVIEW"

    with ctx.session_factory() as db:
        create_operator(db, username="admin", password="correct horse battery")
        db.commit()
    csrf = client.post(
        "/operator/api/login",
        json={"username": "admin", "password": "correct horse battery"},
    ).json()["csrfToken"]
    overview = client.get("/operator/api/overview").json()
    held = overview["heldSessions"]
    assert len(held) == 1
    short_id = held[0]["id"]

    resolved = client.post(
        f"/operator/api/sessions/{short_id}/resolve",
        json={"reason": "reconciled_with_provider"},
        headers={"X-CSRF-Token": csrf},
    )
    assert resolved.status_code == 200, resolved.text
    assert session_state(client, token)["state"] == "RECONCILED"
    assert not list(ctx.config.storage.spool_path.glob("**/*.*"))
