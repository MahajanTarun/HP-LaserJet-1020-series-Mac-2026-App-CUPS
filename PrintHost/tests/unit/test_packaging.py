from __future__ import annotations

import tomllib
from pathlib import Path

PACKAGING = Path(__file__).resolve().parents[2] / "packaging"


def load(name: str) -> dict:
    with (PACKAGING / name).open("rb") as handle:
        return tomllib.load(handle)


def test_development_config_is_isolated_and_obviously_mock() -> None:
    config = load("config.dev.toml")
    assert config["server"]["dev_mode"] is True
    assert config["server"]["bind_host"] == "0.0.0.0"
    assert config["server"]["public_base_url"] in {"http://auto:8090", "http://0.0.0.0:8090"}
    assert config["server"]["allow_lan_dev"] is True
    assert "hotspot_ssid" not in config["server"]
    assert "hotspot_url" not in config["server"]
    assert config["printing"]["mock_cups"] is True
    assert config["payment"]["provider"] == "mock"
    for key in ("database_path", "spool_path", "backup_path"):
        assert Path(config["storage"][key]).is_absolute()
    assert config["storage"]["spool_path"].startswith("/tmp/")


def test_hardware_lan_config_uses_the_real_queue_and_lan_address() -> None:
    config = load("config.hardware-lan.toml")
    assert config["printing"]["mock_cups"] is False
    assert config["printing"]["default_queue"] == "HP_LaserJet_1020"
    assert config["server"]["bind_host"] == "0.0.0.0"
    assert config["server"]["public_base_url"] in {"http://auto:8092", "http://0.0.0.0:8092"}
    # Payments stay simulated and labelled until the provider is authorized.
    assert config["payment"]["provider"] == "mock"


def test_example_config_is_production_shaped_but_payment_is_still_mock() -> None:
    config = load("config.example.toml")
    assert config["server"]["dev_mode"] is False
    assert config["printing"]["mock_cups"] is False
    assert config["printing"]["max_release_concurrency"] == 1
    assert "HP_LaserJet_1020" in config["printing"]["eligible_queues"]
    assert config["payment"]["provider"] == "mock"
    for key in ("database_path", "spool_path", "backup_path"):
        path = Path(config["storage"][key])
        assert path.is_absolute()
        assert not str(path).startswith("/tmp/")
    assert config["storage"]["spool_path"] != config["storage"]["backup_path"]


def test_example_config_contains_no_secrets() -> None:
    text = (PACKAGING / "config.example.toml").read_text(encoding="utf-8").lower()
    for forbidden in ("token_secret =", "client_secret =", "webhook_secret =", "password ="):
        assert forbidden not in text


def test_packaging_units_are_least_privilege_and_present() -> None:
    systemd = (PACKAGING / "systemd" / "print-host.service").read_text(encoding="utf-8")
    assert "NoNewPrivileges=true" in systemd
    assert "ProtectSystem=strict" in systemd
    assert "ReadWritePaths=/var/lib/print-host" in systemd
    assert "User=printhost" in systemd

    launchd = (PACKAGING / "launchd" / "com.print-host.service.plist").read_text(encoding="utf-8")
    assert "__PRINT_HOST_USER__" in launchd
    assert "com.print-host.service" in launchd
    assert launchd.count("<key>Label</key>") == 1
