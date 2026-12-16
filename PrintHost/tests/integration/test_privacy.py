from __future__ import annotations

import json
import sqlite3

from sqlalchemy import LargeBinary, text

from print_host.persistence.database import verify_integrity
from print_host.persistence.orm import Base
from tests.support import create_draft, upload_pdf

FORBIDDEN_COLUMN_FRAGMENTS = (
    "filename",
    "file_name",
    "filepath",
    "file_path",
    "filesystem",
    "preview",
    "content",
    "document_text",
    "extracted",
    "blob",
    "spool_path",
    "document_path",
)


def test_orm_and_migrated_schema_have_no_document_storage_columns(make_app) -> None:
    _client, ctx = make_app()
    for table in Base.metadata.tables.values():
        for column in table.columns:
            name = column.name.lower()
            for fragment in FORBIDDEN_COLUMN_FRAGMENTS:
                assert fragment not in name, f"{table.name}.{column.name} looks like document storage"
            assert not isinstance(column.type, LargeBinary), f"{table.name}.{column.name} is binary"

    with ctx.engine.connect() as connection:
        tables = [
            row[0]
            for row in connection.execute(
                text("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
            )
        ]
    assert "sessions" in tables
    assert "document_manifests" in tables
    assert "price_quotes" in tables
    assert "payment_orders" in tables
    assert "print_submissions" in tables
    for table in tables:
        with ctx.engine.connect() as connection:
            columns = connection.execute(text(f'PRAGMA table_info("{table}")')).fetchall()
        for _cid, name, declared_type, *_rest in columns:
            lowered = name.lower()
            assert "blob" not in (declared_type or "").lower()
            for fragment in FORBIDDEN_COLUMN_FRAGMENTS:
                assert fragment not in lowered, f"{table}.{name} looks like document storage"


def test_database_token_column_is_only_a_hash_and_documents_are_absent(make_app) -> None:
    client, ctx = make_app()
    token = create_draft(client)
    marker = b"UNIQUE-EPHEMERAL-DOCUMENT-MARKER"
    upload_pdf(client, token, pages=1, marker=marker)
    filename = "private-document.pdf"

    with ctx.engine.connect() as connection:
        stored = connection.execute(text("SELECT public_token_hash FROM sessions")).scalar_one()
    assert stored != token
    assert len(stored) == 64
    assert token not in stored

    db_path = ctx.config.storage.database_path
    candidates = [db_path, db_path.with_name(db_path.name + "-wal")]
    existing = [path for path in candidates if path.exists()]
    assert existing
    for path in existing:
        payload = path.read_bytes()
        assert token.encode() not in payload
        assert filename.encode() not in payload
        assert marker not in payload


def test_backup_excludes_spool_content_and_document_facts(make_app) -> None:
    client, ctx = make_app()
    token = create_draft(client)
    marker = b"BACKUP-MUST-NOT-CONTAIN-THIS"
    upload_pdf(client, token, marker=marker)
    assert list(ctx.config.storage.spool_path.glob("**/*.*"))

    destination = ctx.backup()
    assert destination.is_file()
    payload = destination.read_bytes()
    assert marker not in payload
    assert b"private-document.pdf" not in payload
    assert token.encode() not in payload
    assert str(ctx.config.storage.spool_path).encode() not in payload

    connection = sqlite3.connect(str(destination))
    try:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        assert "sessions" in tables
        assert not any("spool" == name or "document_data" == name for name in tables)
    finally:
        connection.close()

    verify_integrity(ctx.engine)


def test_migrations_reach_the_expected_head(make_app) -> None:
    _client, ctx = make_app()
    with ctx.engine.connect() as connection:
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert version == "0006_document_settings"


def test_public_status_payload_omits_document_storage_fields(make_app) -> None:
    client, _ctx = make_app()
    token = create_draft(client)
    upload_pdf(client, token)
    payload = client.get(f"/api/v1/sessions/{token}").json()
    serialized = json.dumps(payload).lower()
    for forbidden in ("filename", "file_name", "path", "preview", "content", "extracted"):
        assert forbidden not in serialized
    assert payload["documents"][0]["ordinal"] == 1
    assert "private-document.pdf" not in serialized
    # The public session token is not echoed back in document/status payloads.
    assert token not in serialized


def test_access_logs_contain_route_templates_not_tokens(make_app, caplog) -> None:
    client, _ctx = make_app()
    token = create_draft(client)
    with caplog.at_level("INFO"):
        client.get(f"/s/{token}")
        client.get(f"/api/v1/sessions/{token}")
        client.get(f"/api/v1/sessions/{token}/qr.svg")
    service_logs = "\n".join(
        record.getMessage() for record in caplog.records if record.name.startswith("print_host")
    )
    assert token not in service_logs
    assert "/s/{token}" in service_logs
