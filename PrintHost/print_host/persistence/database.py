from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from ..config import AppConfig
from .orm import AppSetting, Base, Printer, utcnow

logger = logging.getLogger(__name__)

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
_PRINTER_NAMESPACE = uuid.UUID("7f2b5f1e-1a2c-4f6d-9b3e-1c5a7d9e2b40")


def sqlite_url(path: Path) -> str:
    return f"sqlite:///{Path(path)}"


def create_engine_for(config: AppConfig) -> Engine:
    path = Path(config.storage.database_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        sqlite_url(path),
        connect_args={"check_same_thread": False, "timeout": 15},
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.execute("PRAGMA secure_delete=ON")
        finally:
            cursor.close()

    return engine


def _alembic_config(config: AppConfig) -> AlembicConfig:
    cfg = AlembicConfig()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    cfg.set_main_option("sqlalchemy.url", sqlite_url(Path(config.storage.database_path)))
    cfg.attributes["configure_logger"] = False
    return cfg


def migrate_database(engine: Engine, config: AppConfig) -> None:
    """Run all packaged migrations under the caller-owned transaction."""
    cfg = _alembic_config(config)
    with engine.begin() as connection:
        cfg.attributes["connection"] = connection
        command.upgrade(cfg, "head")


def init_database(config: AppConfig) -> tuple[Engine, sessionmaker[Session]]:
    engine = create_engine_for(config)
    migrate_database(engine, config)
    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    with factory() as db:
        seed_printers(db, config)
        if get_setting(db, "release_paused") is None:
            set_setting(db, "release_paused", False)
        db.commit()
    verify_integrity(engine)
    return engine, factory


def verify_integrity(engine: Engine) -> None:
    with engine.connect() as connection:
        result = connection.execute(text("PRAGMA integrity_check")).scalar_one()
    if result != "ok":
        raise RuntimeError(f"SQLite integrity check failed: {result}")


def seed_printers(db: Session, config: AppConfig) -> None:
    display_default = "HP LaserJet 1020 Plus"
    for queue in config.printing.eligible_queues:
        row = db.get(Printer, str(uuid.uuid5(_PRINTER_NAMESPACE, queue)))
        is_default = queue == config.printing.default_queue
        if row is None:
            row = Printer(
                id=str(uuid.uuid5(_PRINTER_NAMESPACE, queue)),
                queue_name=queue,
                display_name=display_default if "1020" in queue else queue.replace("_", " "),
                enabled=True,
                capabilities_json="{}",
            )
            db.add(row)
        else:
            row.enabled = True
            if is_default:
                row.display_name = row.display_name or display_default
    db.flush()


def printer_for_queue(db: Session, queue: str) -> Printer | None:
    return db.scalar(select(Printer).where(Printer.queue_name == queue))


def default_printer(db: Session, config: AppConfig) -> Printer | None:
    return printer_for_queue(db, config.printing.default_queue)


def get_setting(db: Session, key: str) -> Any:
    row = db.get(AppSetting, key)
    if row is None:
        return None
    try:
        return json.loads(row.value_json)
    except json.JSONDecodeError:
        return None


def set_setting(db: Session, key: str, value: Any) -> None:
    row = db.get(AppSetting, key)
    payload = json.dumps(value, separators=(",", ":"), sort_keys=True)
    if row is None:
        db.add(AppSetting(key=key, value_json=payload, updated_at=utcnow()))
    else:
        row.value_json = payload
        row.updated_at = utcnow()
    db.flush()


def backup_database(config: AppConfig, *, destination: Path | None = None) -> Path:
    """Create a consistent SQLite backup that excludes the spool entirely."""
    source_path = Path(config.storage.database_path)
    config.storage.backup_path.mkdir(parents=True, exist_ok=True)
    destination = destination or (
        config.storage.backup_path / f"print-host-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.db"
    )
    if destination.resolve() == source_path.resolve():
        raise ValueError("Backup destination must differ from the live database")
    source = sqlite3.connect(str(source_path))
    try:
        target = sqlite3.connect(str(destination))
        try:
            source.backup(target)
            target.execute("PRAGMA journal_mode=WAL")
        finally:
            target.close()
    finally:
        source.close()
    return destination


def normalize_datetime(value: datetime | None) -> datetime | None:
    """SQLite returns naive datetimes; all persisted times are UTC."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
