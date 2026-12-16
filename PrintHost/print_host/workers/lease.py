"""Database-assisted worker leases for single-host safety."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy.orm import Session

from ..persistence.database import normalize_datetime
from ..persistence.orm import WorkerLease, utcnow


def acquire_lease(
    db: Session,
    *,
    task_key: str,
    owner_id: str,
    lease_seconds: int = 15,
) -> bool:
    now = utcnow()
    row = db.get(WorkerLease, task_key)
    if row is None:
        db.add(
            WorkerLease(
                task_key=task_key,
                owner_id=owner_id,
                lease_until=now + timedelta(seconds=lease_seconds),
                revision=1,
            )
        )
        db.commit()
        return True
    lease_until = normalize_datetime(row.lease_until)
    if lease_until is not None and lease_until > now and row.owner_id != owner_id:
        return False
    row.owner_id = owner_id
    row.lease_until = now + timedelta(seconds=lease_seconds)
    row.revision = int(row.revision) + 1
    db.commit()
    return True


def release_lease(db: Session, *, task_key: str, owner_id: str) -> None:
    row = db.get(WorkerLease, task_key)
    if row is None or row.owner_id != owner_id:
        return
    row.lease_until = utcnow()
    row.revision = int(row.revision) + 1
    db.commit()
