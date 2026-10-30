from __future__ import annotations

import io
import os
import time
from pathlib import Path

import pytest

from print_host.domain.errors import SpoolError
from print_host.services.spool import EphemeralSpool


def test_upload_is_private_and_names_are_opaque(app_config) -> None:
    spool = EphemeralSpool(app_config)
    total, path = spool.save_upload("session-a", 1, io.BytesIO(b"%PDF-1.4 test"), max_bytes=1024)
    assert total == len(b"%PDF-1.4 test")
    assert path.is_file()
    assert "session-a" not in path.name
    assert path.read_bytes() == b"%PDF-1.4 test"
    assert os.stat(path).st_mode & 0o777 == 0o600
    assert os.stat(path.parent).st_mode & 0o777 == 0o700
    assert spool.path_for("session-a", 1) == path


def test_size_limit_discards_partial_files(app_config) -> None:
    spool = EphemeralSpool(app_config)
    with pytest.raises(SpoolError):
        spool.save_upload("session-a", 1, io.BytesIO(b"x" * 64), max_bytes=10)
    record = spool.get("session-a")
    assert record is not None
    assert list(record.path.iterdir()) == []
    assert record.documents == {}


def test_finalize_name_sanitises_extension_and_removes_original(app_config) -> None:
    spool = EphemeralSpool(app_config)
    _total, original = spool.save_upload("session-a", 1, io.BytesIO(b"data"), max_bytes=1024)
    final = spool.finalize_name("session-a", 1, "../../evil@name!")
    assert final.parent == original.parent
    assert final.suffix == ".evilname"
    assert not original.exists()
    assert final.exists()


def test_remove_and_delete_session_clear_files(app_config) -> None:
    spool = EphemeralSpool(app_config)
    _total, path = spool.save_upload("session-a", 1, io.BytesIO(b"data"), max_bytes=1024)
    assert spool.remove_document("session-a", 1)
    assert not path.exists()
    assert spool.remove_document("session-a", 1) is False

    _total, path2 = spool.save_upload("session-a", 2, io.BytesIO(b"data"), max_bytes=1024)
    assert spool.delete_session("session-a")
    assert not path2.exists()
    assert spool.get("session-a") is None


def test_refuses_to_delete_outside_the_spool_root(app_config, tmp_path) -> None:
    spool = EphemeralSpool(app_config)
    victim = tmp_path / "do-not-delete"
    victim.mkdir()
    (victim / "keep.txt").write_text("keep", encoding="utf-8")
    assert spool._safe_rmtree(victim) is False
    assert victim.exists()


def test_cleanup_removes_orphans_but_keeps_active_sessions(app_config) -> None:
    spool = EphemeralSpool(app_config)
    active = spool.create_session("active-session")
    _total, active_path = spool.save_upload("active-session", 1, io.BytesIO(b"data"), max_bytes=1024)
    orphan = spool.root / "spool-orphan"
    orphan.mkdir()
    (orphan / "stale").write_bytes(b"stale")
    old = time.time() - 7200
    os.utime(orphan, (old, old))

    removed = spool.cleanup_orphans(max_age_seconds=60, active_session_ids={"active-session"})
    assert removed == 1
    assert not orphan.exists()
    assert active_path.exists()
    assert active.path.exists()


def test_startup_cleanup_removes_every_spool_directory(app_config) -> None:
    spool = EphemeralSpool(app_config)
    _total, path = spool.save_upload("session-a", 1, io.BytesIO(b"data"), max_bytes=1024)
    assert path.exists()
    assert spool.startup_cleanup() == 1
    assert not path.parent.exists()
    assert spool.get("session-a") is None


def test_missing_document_path_is_an_error(app_config) -> None:
    spool = EphemeralSpool(app_config)
    with pytest.raises(SpoolError):
        spool.path_for("missing", 1)
