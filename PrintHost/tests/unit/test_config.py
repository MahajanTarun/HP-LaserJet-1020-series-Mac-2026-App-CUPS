from __future__ import annotations

import os
import stat

import pytest

from print_host.config import ConfigError, load_config


def write_config(tmp_path, text: str):
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    return path


def base_storage(tmp_path) -> str:
    return f'''
[storage]
database_path = "{tmp_path / "data" / "print-host.db"}"
spool_path = "{tmp_path / "data" / "spool"}"
backup_path = "{tmp_path / "data" / "backups"}"
'''


def test_loads_a_safe_dev_config_and_creates_private_paths(tmp_path) -> None:
    path = write_config(
        tmp_path,
        f'''
[server]
bind_host = "127.0.0.1"
port = 8095
public_base_url = "http://127.0.0.1:8095"
dev_mode = true

{base_storage(tmp_path)}

[printing]
eligible_queues = ["Test_Queue"]
default_queue = "Test_Queue"
mock_cups = true

[payment]
provider = "mock"
''',
    )
    config = load_config(path, apply_env=False)
    assert config.server.dev_mode is True
    assert config.printing.mock_cups is True
    assert config.storage.database_path.is_absolute()
    assert config.security.token_secret
    secret_path = config.storage.database_path.parent / ".token_secret"
    assert secret_path.exists()
    assert stat.S_IMODE(os.stat(secret_path).st_mode) == 0o600


def test_unknown_keys_and_secrets_in_toml_are_rejected(tmp_path) -> None:
    unknown = write_config(
        tmp_path,
        f'''
{base_storage(tmp_path)}
[server]
unknown_setting = 1
''',
    )
    with pytest.raises(ConfigError):
        load_config(unknown, apply_env=False)

    secret = write_config(
        tmp_path,
        f'''
{base_storage(tmp_path)}
[security]
token_secret = "do-not-store-this"
''',
    )
    with pytest.raises(ConfigError):
        load_config(secret, apply_env=False)


def test_mock_cups_requires_dev_mode_and_explicit_lan_opt_in(tmp_path) -> None:
    non_dev = write_config(
        tmp_path,
        f'''
{base_storage(tmp_path)}
[printing]
mock_cups = true
''',
    )
    with pytest.raises(ConfigError):
        load_config(non_dev, apply_env=False)

    non_loopback = write_config(
        tmp_path,
        f'''
[server]
bind_host = "0.0.0.0"
port = 8095
public_base_url = "http://printer.local:8095"
dev_mode = true

{base_storage(tmp_path)}

[printing]
mock_cups = true
''',
    )
    with pytest.raises(ConfigError):
        load_config(non_loopback, apply_env=False)

    lan_dev = write_config(
        tmp_path,
        f'''
[server]
bind_host = "192.168.1.20"
port = 8095
public_base_url = "http://192.168.1.20:8095"
dev_mode = true
allow_lan_dev = true

{base_storage(tmp_path)}

[printing]
mock_cups = true
''',
    )
    assert load_config(lan_dev, apply_env=False).server.allow_lan_dev is True


def test_relative_storage_paths_are_rejected(tmp_path) -> None:
    path = write_config(
        tmp_path,
        '''
[storage]
database_path = "relative/print-host.db"
spool_path = "relative/spool"
backup_path = "relative/backups"
''',
    )
    with pytest.raises(ConfigError):
        load_config(path, apply_env=False)


def test_database_cannot_live_in_the_spool(tmp_path) -> None:
    path = write_config(
        tmp_path,
        f'''
[storage]
database_path = "{tmp_path / "spool" / "print-host.db"}"
spool_path = "{tmp_path / "spool"}"
backup_path = "{tmp_path / "backups"}"
''',
    )
    with pytest.raises(ConfigError):
        load_config(path, apply_env=False)


def test_hotspot_configuration_requires_a_complete_ssid_url_and_password(tmp_path, monkeypatch) -> None:
    partial = write_config(
        tmp_path,
        f'''
[server]
bind_host = "127.0.0.1"
port = 8095
public_base_url = "http://127.0.0.1:8095"
dev_mode = true
hotspot_ssid = "PrintHost-Test"

{base_storage(tmp_path)}
''',
    )
    with pytest.raises(ConfigError):
        load_config(partial, apply_env=False)

    secret_in_toml = write_config(
        tmp_path,
        f'''
[server]
bind_host = "127.0.0.1"
port = 8095
public_base_url = "http://127.0.0.1:8095"
dev_mode = true
hotspot_ssid = "PrintHost-Test"
hotspot_url = "http://10.42.0.1:8095"
hotspot_password = "not-in-toml"

{base_storage(tmp_path)}
''',
    )
    with pytest.raises(ConfigError):
        load_config(secret_in_toml, apply_env=False)

    valid = write_config(
        tmp_path,
        f'''
[server]
bind_host = "127.0.0.1"
port = 8095
public_base_url = "http://127.0.0.1:8095"
dev_mode = true
hotspot_ssid = "PrintHost-Test"
hotspot_url = "http://10.42.0.1:8095"

{base_storage(tmp_path)}
''',
    )
    monkeypatch.setenv("PRINT_HOST_HOTSPOT_PASSWORD", "correct horse battery")
    config = load_config(valid, apply_env=True)
    assert config.server.hotspot_ssid == "PrintHost-Test"
    assert config.server.hotspot_url == "http://10.42.0.1:8095"
    assert config.server.hotspot_password == "correct horse battery"
    summary = config.redacted_summary()
    assert summary["server"]["hotspot_password"] == "<redacted>"

    monkeypatch.setenv("PRINT_HOST_HOTSPOT_PASSWORD", "short")
    with pytest.raises(ConfigError):
        load_config(valid, apply_env=True)


def test_trusted_lan_cidrs_are_validated(tmp_path) -> None:
    path = write_config(
        tmp_path,
        f'''
[server]
bind_host = "127.0.0.1"
port = 8095
public_base_url = "http://127.0.0.1:8095"
trusted_lan_cidrs = ["not-a-network"]
dev_mode = true

{base_storage(tmp_path)}
''',
    )
    with pytest.raises(ConfigError):
        load_config(path, apply_env=False)


def test_production_payment_without_secrets_fails_closed(tmp_path) -> None:
    path = write_config(
        tmp_path,
        f'''
[server]
bind_host = "127.0.0.1"
port = 8095
public_base_url = "https://printer.example.test"
dev_mode = false

{base_storage(tmp_path)}

[payment]
provider = "cashfree"
''',
    )
    with pytest.raises(ConfigError):
        load_config(path, apply_env=False)


def test_currency_mismatch_and_invalid_prices_are_rejected(tmp_path) -> None:
    mismatch = write_config(
        tmp_path,
        f'''
{base_storage(tmp_path)}
[payment]
provider = "mock"
currency = "USD"

[pricing]
currency = "INR"
''',
    )
    with pytest.raises(ConfigError):
        load_config(mismatch, apply_env=False)

    zero = write_config(
        tmp_path,
        f'''
{base_storage(tmp_path)}
[pricing]
per_page_bw_minor = 0
per_page_color_minor = 0
''',
    )
    with pytest.raises(ConfigError):
        load_config(zero, apply_env=False)


def test_open_hotspot_rejects_a_password(tmp_path, monkeypatch) -> None:
    open_config = write_config(
        tmp_path,
        f'''
[server]
bind_host = "127.0.0.1"
port = 8095
public_base_url = "http://127.0.0.1:8095"
dev_mode = true
hotspot_ssid = "PrintSpot-Open"
hotspot_url = "http://10.42.0.1:8095"
hotspot_security = "open"

{base_storage(tmp_path)}
''',
    )
    config = load_config(open_config, apply_env=False)
    assert config.server.hotspot_security == "open"
    assert config.server.hotspot_password == ""

    import pytest
    from print_host.config import ConfigError

    monkeypatch.setenv("PRINT_HOST_HOTSPOT_PASSWORD", "not-for-an-open-network")
    with pytest.raises(ConfigError):
        load_config(open_config, apply_env=True)


def test_venue_wifi_credentials_are_consistent_and_redacted(tmp_path, monkeypatch) -> None:
    base = f'''
[server]
bind_host = "127.0.0.1"
port = 8095
public_base_url = "http://127.0.0.1:8095"
dev_mode = true
wifi_ssid = "Venue-Net"
wifi_security = "wpa"

{base_storage(tmp_path)}

[printing]
mock_cups = true
'''
    path = write_config(tmp_path, base)
    monkeypatch.delenv("PRINT_HOST_WIFI_PASSWORD", raising=False)
    with pytest.raises(ConfigError):
        load_config(path, apply_env=True)

    monkeypatch.setenv("PRINT_HOST_WIFI_PASSWORD", "correct horse battery")
    config = load_config(path, apply_env=True)
    assert config.server.wifi_ssid == "Venue-Net"
    assert config.server.wifi_password == "correct horse battery"
    assert config.redacted_summary()["server"]["wifi_password"] == "<redacted>"

    # A password with an unspecified security mode would emit a misleading QR.
    monkeypatch.setenv("PRINT_HOST_WIFI_SECURITY", "unknown")
    with pytest.raises(ConfigError):
        load_config(path, apply_env=True)

    # Secrets are environment-only, never TOML.
    monkeypatch.delenv("PRINT_HOST_WIFI_SECURITY")
    secret = write_config(tmp_path, base.replace(
        'wifi_security = "wpa"',
        'wifi_security = "wpa"\nwifi_password = "not-in-toml"',
    ))
    with pytest.raises(ConfigError):
        load_config(secret, apply_env=False)


def test_open_venue_wifi_rejects_a_password(tmp_path, monkeypatch) -> None:
    path = write_config(
        tmp_path,
        f'''
[server]
bind_host = "127.0.0.1"
port = 8095
public_base_url = "http://127.0.0.1:8095"
dev_mode = true
wifi_ssid = "Venue-Open"
wifi_security = "open"

{base_storage(tmp_path)}

[printing]
mock_cups = true
''',
    )
    monkeypatch.setenv("PRINT_HOST_WIFI_PASSWORD", "not-for-an-open-network")
    with pytest.raises(ConfigError):
        load_config(path, apply_env=True)
    monkeypatch.delenv("PRINT_HOST_WIFI_PASSWORD")
    assert load_config(path, apply_env=True).server.wifi_security == "open"


def test_preview_and_venue_wifi_ui_are_present() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    js = (root / "print_host/web/static/customer.js").read_text()
    assert "Visual document preview" in js
    assert "confirm-review" in js
    assert "URL.createObjectURL" in js
    main = (root / "print_host/main.py").read_text()
    assert "frame-src 'self' blob:" in main
    screen = (root / "print_host/web/static/screen.js").read_text()
    # The kiosk renders only the join QR: no SSID or password text nodes.
    assert "venueWifi" in screen
    assert "joinQrImageDataUrl" in screen
    assert "screen-ssid" not in screen
    assert "screen-password" not in screen
    assert "hotspot.security" not in screen


def test_lan_ip_detection_and_dynamic_resolution(tmp_path) -> None:
    from print_host.config import detect_lan_ip, is_local_ip, is_ipv4_address

    assert is_local_ip("127.0.0.1") is True
    assert is_local_ip("0.0.0.0") is True
    assert is_local_ip("240.0.0.1") is False
    assert is_ipv4_address("192.168.1.1") is True
    assert is_ipv4_address("not-an-ip") is False

    lan_ip = detect_lan_ip()
    assert lan_ip and is_ipv4_address(lan_ip)

    # Test auto resolution of public_base_url
    auto_cfg = write_config(
        tmp_path,
        f'''
[server]
bind_host = "0.0.0.0"
port = 8095
public_base_url = "http://auto:8095"
dev_mode = true
allow_lan_dev = true

{base_storage(tmp_path)}

[printing]
mock_cups = true
''',
    )
    loaded = load_config(auto_cfg, apply_env=False)
    assert loaded.server.bind_host == "0.0.0.0"
    assert loaded.server.public_base_url == f"http://{lan_ip}:8095"

    # Test stale IP fallback in dev_mode
    stale_cfg = write_config(
        tmp_path,
        f'''
[server]
bind_host = "240.0.0.1"
port = 8095
public_base_url = "http://240.0.0.1:8095"
dev_mode = true
allow_lan_dev = true

{base_storage(tmp_path)}

[printing]
mock_cups = true
''',
    )
    loaded_stale = load_config(stale_cfg, apply_env=False)
    assert loaded_stale.server.bind_host == "0.0.0.0"
    assert loaded_stale.server.public_base_url == f"http://{lan_ip}:8095"


