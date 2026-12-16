from __future__ import annotations

from print_host.domain.customer_messages import customer_notice
from print_host.services.operator_service import create_operator
from tests.support import (
    complete_mock_payment,
    create_draft,
    session_state,
    start_payment,
    upload_pdf,
)


def operator_headers(client, ctx) -> dict[str, str]:
    with ctx.session_factory() as db:
        create_operator(db, username="admin", password="correct horse battery")
        db.commit()
    login = client.post(
        "/operator/api/login",
        json={"username": "admin", "password": "correct horse battery"},
    )
    assert login.status_code == 200, login.text
    return {"X-CSRF-Token": login.json()["csrfToken"]}


def test_operator_tracks_sheets_capacity_and_cartridge(make_app) -> None:
    client, ctx = make_app()
    headers = operator_headers(client, ctx)

    response = client.post(
        "/operator/api/consumables",
        json={
            "queue": "HP_LaserJet_1020",
            "sheetsAdded": 250,
            "sheetsCapacity": 250,
            "cartridgeState": "ok",
            "cartridgeNote": "New cartridge, lot A",
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    supply = response.json()["supplies"]
    assert supply["sheetsRemaining"] == 250
    assert supply["sheetsCapacity"] == 250
    assert supply["sheetsAdded"] == 250
    assert supply["sheetsUsed"] == 0
    assert supply["cartridgeState"] == "ok"
    assert supply["cartridgeNote"] == "New cartridge, lot A"
    assert supply["lowSheets"] is False

    overview = client.get("/operator/api/overview").json()
    assert overview["supplies"][0]["sheetsRemaining"] == 250

    too_many = client.post(
        "/operator/api/consumables",
        json={"queue": "HP_LaserJet_1020", "sheetsAdded": 100},
        headers=headers,
    )
    assert too_many.status_code == 422
    assert "above the capacity" in too_many.json()["message"]

    low = client.post(
        "/operator/api/consumables",
        json={"queue": "HP_LaserJet_1020", "sheetsCapacity": 250, "cartridgeState": "low"},
        headers=headers,
    )
    assert low.status_code == 200
    assert low.json()["supplies"]["cartridgeState"] == "low"


def test_completed_print_decrements_supplies_once(make_app) -> None:
    from print_host.workers.print_status import PrintStatusWorker
    from print_host.workers.release import ReleaseWorker

    client, ctx = make_app()
    headers = operator_headers(client, ctx)
    client.post(
        "/operator/api/consumables",
        json={"queue": "HP_LaserJet_1020", "sheetsAdded": 100, "sheetsCapacity": 250},
        headers=headers,
    )

    token = create_draft(client)
    upload_pdf(client, token, pages=3)
    payment = start_payment(client, token)
    complete_mock_payment(client, payment["paymentReference"])

    ReleaseWorker(
        config=ctx.config,
        session_factory=ctx.session_factory,
        sessions=ctx.sessions,
        gateway=ctx.gateway,
        spool=ctx.spool,
        audit=ctx.audit,
    ).run_once()
    assert session_state(client, token)["state"] == "SUBMITTED"

    worker = PrintStatusWorker(
        config=ctx.config,
        session_factory=ctx.session_factory,
        sessions=ctx.sessions,
        gateway=ctx.gateway,
        spool=ctx.spool,
        audit=ctx.audit,
        supplies=ctx.supplies,
    )
    worker.run_once()
    worker.run_once()
    assert session_state(client, token)["state"] == "COMPLETED"

    overview = client.get("/operator/api/overview").json()
    supply = overview["supplies"][0]
    assert supply["sheetsRemaining"] == 97
    assert supply["sheetsUsed"] == 3
    assert supply["pagesPrinted"] == 3

    from print_host.persistence.orm import PrinterUsageEvent
    from sqlalchemy import func, select

    with ctx.session_factory() as db:
        assert db.scalar(select(func.count(PrinterUsageEvent.id))) == 1


def test_customer_notice_covers_failure_and_refund() -> None:
    failed = customer_notice("PAYMENT_FAILED", amount_minor=1000, currency="INR", paid=False)
    assert failed is not None
    assert failed["tone"] == "error"
    assert failed["refund"]["applies"] is True
    assert failed["refund"]["windowHours"] == 24
    assert "24 hours" in failed["refund"]["message"]
    assert "₹10.00" in failed["refund"]["message"]
    assert "In case of any payment is done" in failed["refund"]["message"]

    expired = customer_notice("EXPIRED", amount_minor=1000, currency="INR", paid=False)
    assert expired is not None
    assert expired["retryable"] is True
    assert expired["refund"]["applies"] is True
    assert "In case of any payment is done" in expired["refund"]["message"]

    review = customer_notice("PAYMENT_REQUIRES_REVIEW", amount_minor=1000, currency="INR", paid=True)
    assert review is not None
    assert review["action"] == "contact_operator"
    assert review["refund"]["applies"] is True
    assert "In case of any payment is done" in review["refund"]["message"]

    print_failed = customer_notice("PRINT_FAILED", amount_minor=1000, currency="INR", paid=True)
    assert print_failed is not None
    assert "No automatic reprint" in print_failed["message"]
    assert print_failed["refund"]["displayAmount"] == "₹10.00"
    assert "In case of any payment is done" in print_failed["refund"]["message"]

    cancelled = customer_notice("CANCELLED", amount_minor=0, currency="INR", paid=False)
    assert cancelled is not None
    assert cancelled["refund"]["applies"] is False

    assert customer_notice("AWAITING_PAYMENT", amount_minor=1000) is None
    assert customer_notice("COMPLETED", amount_minor=1000)["tone"] == "ok"


def test_payment_failure_status_includes_refund_notice(make_app) -> None:
    client, ctx = make_app()
    token = create_draft(client)
    upload_pdf(client, token)
    payment = start_payment(client, token)
    complete_mock_payment(client, payment["paymentReference"], action="fail")
    status = session_state(client, token)
    assert status["state"] == "PAYMENT_FAILED"
    notice = status["customerNotice"]
    assert notice["tone"] == "error"
    assert "24 hours" in notice["refund"]["message"]
    assert notice["retryable"] is True


def test_supply_reason_mapping() -> None:
    from print_host.services.supply_service import SupplyService

    issues = SupplyService._issues(("toner-low", "media-empty", "none"))
    assert {item["code"] for item in issues} == {"cartridge_low", "paper_empty"}
    assert SupplyService._issues(("toner-empty",))[0]["severity"] == "error"
    assert SupplyService._detected_cartridge(("toner-low",)) == "low"
    assert SupplyService._detected_cartridge(("marker-supply-empty",)) == "empty"
    assert SupplyService._detected_cartridge(("media-jam",)) == "unknown"


def test_operator_page_contains_supply_controls(make_app) -> None:
    client, _ctx = make_app()
    page = client.get("/operator")
    assert page.status_code == 200
    assert "Paper &amp; cartridge" in page.text
    assert 'id="op-supplies-form"' in page.text
    assert "Sheets added" in page.text

    customer = client.get("/start")
    assert customer.status_code == 200
    assert 'id="session-connection"' in customer.text
    assert 'id="session-notice"' in customer.text

    from pathlib import Path

    customer_js = (Path(__file__).resolve().parents[2] / "print_host/web/static/customer.js").read_text()
    assert "Connection interrupted" in customer.text
    assert "within 24 hours" in customer_js
    screen_js = (Path(__file__).resolve().parents[2] / "print_host/web/static/screen.js").read_text()
    assert "within 24 hours" in screen_js
