import tempfile
from pathlib import Path

from print_host.services.tailscale import TailscaleStatus, get_tailscale_status


def test_tailscale_status_missing_file():
    missing = Path("/tmp/does-not-exist-tailscale-status.txt")
    status = get_tailscale_status(missing)
    assert status == TailscaleStatus(active=False, url=None, is_funnel=False)


def test_tailscale_status_funnel_active():
    with tempfile.NamedTemporaryFile("w+", delete=False) as f:
        f.write("https://printspot-amd-m001.tail15b92d.ts.net\nfunnel=true\n")
        f.flush()
        status = get_tailscale_status(Path(f.name))
        assert status.active is True
        assert status.url == "https://printspot-amd-m001.tail15b92d.ts.net"
        assert status.is_funnel is True


def test_tailscale_status_tailnet_only():
    with tempfile.NamedTemporaryFile("w+", delete=False) as f:
        f.write("https://printspot-amd-m001.tail15b92d.ts.net\nfunnel=false\n")
        f.flush()
        status = get_tailscale_status(Path(f.name))
        assert status.active is True
        assert status.url == "https://printspot-amd-m001.tail15b92d.ts.net"
        assert status.is_funnel is False


def test_tailscale_status_invalid_content():
    with tempfile.NamedTemporaryFile("w+", delete=False) as f:
        f.write("garbage content without url scheme\n")
        f.flush()
        status = get_tailscale_status(Path(f.name))
        assert status.active is False
        assert status.url is None


def test_mock_payment_uses_tailscale_url_when_active(monkeypatch, tmp_path):
    from print_host.config import AppConfig, ServerConfig, clone_config
    from print_host.payments.base import PaymentOrderDraft
    from print_host.payments.mock import MockPaymentProvider
    from print_host.services.qr_service import QrService
    from datetime import datetime, timezone, timedelta

    url_file = tmp_path / "ts_public_url.txt"
    url_file.write_text("https://printspot-amd-m001.tail15b92d.ts.net\nfunnel=true\n")
    monkeypatch.setenv("PRINT_HOST_TS_URL_FILE", str(url_file))

    config = clone_config(
        AppConfig(),
        server={"bind_host": "0.0.0.0", "port": 8090, "public_base_url": "http://192.168.1.14:8090"},
    )
    assert config.public_url == "https://printspot-amd-m001.tail15b92d.ts.net"
    assert config.lan_url == "http://192.168.1.14:8090"

    provider = MockPaymentProvider(config, QrService())
    draft = PaymentOrderDraft(
        session_id="sess_123",
        order_id="order_123",
        amount_minor=100,
        currency="INR",
        deadline_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        idempotency_key="idemp_123",
    )
    presentation = provider.create_order(draft)
    assert presentation.url.startswith("https://printspot-amd-m001.tail15b92d.ts.net/mock-pay/")
    assert presentation.qr_content.startswith("https://printspot-amd-m001.tail15b92d.ts.net/mock-pay/")


def test_mock_pay_page_disables_expired_payment_and_shows_support(make_app):
    from datetime import datetime
    from print_host.services.clock import FakeClock
    from tests.support import create_draft, upload_pdf, start_payment

    clock = FakeClock(datetime(2026, 1, 1, 12, 0))
    client, ctx = make_app(clock=clock)
    token = create_draft(client)
    upload_pdf(client, token)
    payment = start_payment(client, token)
    ref = payment["paymentReference"]

    # Before expiry: active buttons present, support notice present
    active_page = client.get(f"/mock-pay/{ref}")
    assert active_page.status_code == 200
    assert "Simulate success" in active_page.text
    assert "support@eminentailabs.com" in active_page.text
    assert "48 hours" in active_page.text

    # Advance clock past payment deadline (60s default)
    clock.advance(65)

    # After expiry: page disables buttons and displays expired notice
    expired_page = client.get(f"/mock-pay/{ref}")
    assert expired_page.status_code == 200
    assert "Simulate success" not in expired_page.text
    assert "This payment window has expired" in expired_page.text
    assert "support@eminentailabs.com" in expired_page.text

    # Status payload also strips QR and URL
    status = client.get(f"/api/v1/sessions/{token}").json()
    assert status["payment"]["state"] == "EXPIRED"
    assert "qrImageDataUrl" not in status["payment"]
    assert "url" not in status["payment"]


def test_cloudflare_tunnel_status():
    with tempfile.NamedTemporaryFile("w+", delete=False) as f:
        f.write("https://spot-print-sample.trycloudflare.com\n")
        f.flush()
        status = get_tailscale_status(Path(f.name))
        assert status.active is True
        assert status.url == "https://spot-print-sample.trycloudflare.com"
        assert status.is_funnel is True



