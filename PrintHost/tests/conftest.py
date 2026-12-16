from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from print_host.config import AppConfig, clone_config
from print_host.main import create_app


@pytest.fixture(autouse=True)
def isolate_tailscale_env(monkeypatch, tmp_path):
    monkeypatch.setenv("PRINT_HOST_TS_URL_FILE", str(tmp_path / "ts_test_missing.txt"))


@pytest.fixture
def app_config(tmp_path):
    return clone_config(
        AppConfig(),
        server={
            "dev_mode": True,
            "bind_host": "127.0.0.1",
            "port": 8091,
            "public_base_url": "http://127.0.0.1:8091",
        },
        storage={
            "database_path": tmp_path / "data" / "print-host.db",
            "spool_path": tmp_path / "data" / "spool",
            "backup_path": tmp_path / "data" / "backups",
        },
        printing={
            "mock_cups": True,
            "eligible_queues": ["HP_LaserJet_1020"],
            "default_queue": "HP_LaserJet_1020",
        },
        payment={"provider": "mock", "payment_deadline_seconds": 60},
        workers={"enabled": False},
        security={"token_secret": "test-token-secret-that-is-long-enough"},
    )


@pytest.fixture
def make_app(app_config):
    clients: list[TestClient] = []

    def _make(*, clock=None, config=None):
        app = create_app(config or app_config, clock=clock, start_workers=False)
        client = TestClient(app)
        client.__enter__()
        clients.append(client)
        return client, app.state.ctx

    yield _make
    for client in clients:
        client.__exit__(None, None, None)


@pytest.fixture
def app_client(make_app):
    return make_app()[0]
