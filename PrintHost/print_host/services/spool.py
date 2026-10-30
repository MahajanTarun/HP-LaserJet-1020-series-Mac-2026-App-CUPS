"""Private, ephemeral per-session document spool.

Directory and file names are random and are never derived from a session token,
database ID, customer filename, or content.  No path is persisted in SQLite.
"""

from __future__ import annotations

import os
import shutil
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, Iterable

from ..config import AppConfig
from ..domain.errors import SpoolError
from ..logging import get_logger

logger = get_logger(__name__)


@dataclass
class SpoolSession:
    spool_id: str
    path: Path
    documents: dict[int, Path] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)


class EphemeralSpool:
    def __init__(self, config: AppConfig) -> None:
        self.root = Path(config.storage.spool_path).resolve()
        self.max_age_seconds = config.storage.max_spool_age_seconds
        self.min_free_bytes = config.storage.min_free_spool_bytes
        self._lock = threading.RLock()
        self._sessions: dict[str, SpoolSession] = {}
        self._ensure_root()

    def _ensure_root(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.root, 0o700)
        except OSError:
            pass

    def free_bytes(self) -> int:
        try:
            return shutil.disk_usage(self.root).free
        except OSError:
            return 0

    def create_session(self, session_id: str) -> SpoolSession:
        with self._lock:
            existing = self._sessions.get(session_id)
            if existing is not None and existing.path.exists():
                return existing
            spool_id = uuid.uuid4().hex
            path = self.root / f"spool-{spool_id}"
            try:
                path.mkdir(mode=0o700, parents=False, exist_ok=False)
                os.chmod(path, 0o700)
            except OSError as exc:
                raise SpoolError("Unable to create a private document workspace.") from exc
            record = SpoolSession(spool_id=spool_id, path=path)
            self._sessions[session_id] = record
            return record

    def get(self, session_id: str) -> SpoolSession | None:
        with self._lock:
            return self._sessions.get(session_id)

    def has_active(self, session_id: str) -> bool:
        record = self.get(session_id)
        return bool(record and record.path.exists())

    def active_spool_ids(self) -> set[str]:
        with self._lock:
            return {record.spool_id for record in self._sessions.values()}

    def save_upload(
        self,
        session_id: str,
        ordinal: int,
        stream: BinaryIO | Iterable[bytes],
        *,
        max_bytes: int,
    ) -> tuple[int, Path]:
        record = self.create_session(session_id)
        final_path = record.path / f"doc-{ordinal:04d}-{uuid.uuid4().hex}.upload"
        temp_path = final_path.with_name(final_path.name + ".part")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        total = 0
        fd: int | None = None
        try:
            fd = os.open(temp_path, flags, 0o600)
            chunks = stream if hasattr(stream, "__iter__") and not hasattr(stream, "read") else self._read_chunks(stream)
            with os.fdopen(fd, "wb") as handle:
                fd = None
                for chunk in chunks:
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > max_bytes:
                        raise SpoolError(
                            "Document exceeds the configured size limit.",
                            code="document_too_large",
                        )
                    handle.write(chunk)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, final_path)
            os.chmod(final_path, 0o600)
        except SpoolError:
            self._safe_unlink(temp_path)
            raise
        except OSError as exc:
            self._safe_unlink(temp_path)
            raise SpoolError("Unable to store the document securely.") from exc
        finally:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
        with self._lock:
            record.documents[ordinal] = final_path
        return total, final_path

    @staticmethod
    def _read_chunks(stream: BinaryIO, chunk_size: int = 256 * 1024) -> Iterable[bytes]:
        while True:
            chunk = stream.read(chunk_size)
            if not chunk:
                return
            yield chunk

    def path_for(self, session_id: str, ordinal: int) -> Path:
        with self._lock:
            record = self._sessions.get(session_id)
            path = record.documents.get(ordinal) if record else None
        if not path or not path.exists():
            raise SpoolError("The document is no longer available for this session.", code="spool_missing")
        return path

    def finalize_name(self, session_id: str, ordinal: int, suffix: str) -> Path:
        """Rename an uploaded file to a neutral extension for CUPS MIME detection."""
        suffix = "".join(ch for ch in suffix.lower() if ch.isalnum())[:8] or "bin"
        with self._lock:
            record = self._sessions.get(session_id)
            path = record.documents.get(ordinal) if record else None
            if record is None or path is None or not path.exists():
                raise SpoolError("The document is no longer available.", code="spool_missing")
            target = record.path / f"doc-{ordinal:04d}-{uuid.uuid4().hex}.{suffix}"
            try:
                os.replace(path, target)
                os.chmod(target, 0o600)
            except OSError as exc:
                raise SpoolError("Unable to prepare the document for printing.") from exc
            record.documents[ordinal] = target
            return target

    def replace_with(self, session_id: str, ordinal: int, source: Path, suffix: str) -> Path:
        suffix = "".join(ch for ch in suffix.lower() if ch.isalnum())[:8] or "bin"
        with self._lock:
            record = self._sessions.get(session_id)
            if record is None:
                raise SpoolError("The document workspace is no longer available.", code="spool_missing")
            target = record.path / f"doc-{ordinal:04d}-{uuid.uuid4().hex}.{suffix}"
            try:
                os.replace(source, target)
                os.chmod(target, 0o600)
            except OSError as exc:
                raise SpoolError("Unable to prepare the converted document.") from exc
            previous = record.documents.get(ordinal)
            record.documents[ordinal] = target
            if previous and previous != target:
                self._safe_unlink(previous)
            return target

    def remove_document(self, session_id: str, ordinal: int) -> bool:
        with self._lock:
            record = self._sessions.get(session_id)
            path = record.documents.pop(ordinal, None) if record else None
        if path is None:
            return False
        self._safe_unlink(path)
        return True

    def delete_session(self, session_id: str) -> bool:
        with self._lock:
            record = self._sessions.pop(session_id, None)
        if record is None:
            return False
        return self._safe_rmtree(record.path)

    def _safe_rmtree(self, path: Path) -> bool:
        try:
            resolved = path.resolve()
            if resolved == self.root or not resolved.is_relative_to(self.root):
                logger.error("Refusing to delete a path outside the spool root.")
                return False
            if resolved.is_symlink():
                resolved.unlink(missing_ok=True)
                return True
            shutil.rmtree(resolved, ignore_errors=False)
            return True
        except OSError:
            logger.warning("Spool cleanup failed; will retry on the next watchdog pass.")
            return False

    def cleanup_orphans(
        self,
        *,
        max_age_seconds: int | None = None,
        active_session_ids: set[str] | None = None,
    ) -> int:
        """Delete spool directories not owned by a live in-memory session."""
        max_age = self.max_age_seconds if max_age_seconds is None else max_age_seconds
        cutoff = time.time() - max_age
        active_spool_ids = self.active_spool_ids()
        if active_session_ids is not None:
            active_spool_ids = {
                record.spool_id
                for session_id, record in list(self._sessions.items())
                if session_id in active_session_ids
            }
        removed = 0
        try:
            entries = list(self.root.iterdir())
        except OSError:
            return 0
        for entry in entries:
            if not entry.is_dir() or entry.is_symlink():
                continue
            if entry.name in {f"spool-{spool_id}" for spool_id in active_spool_ids}:
                continue
            try:
                age = time.time() - entry.stat().st_mtime
            except OSError:
                continue
            if age >= max_age and self._safe_rmtree(entry):
                removed += 1
        if removed:
            logger.info("Removed %s orphaned spool director(ies).", removed)
        return removed

    def startup_cleanup(self) -> int:
        """On restart no ephemeral session is considered recoverable."""
        with self._lock:
            self._sessions.clear()
        removed = 0
        try:
            entries = list(self.root.iterdir())
        except OSError:
            return 0
        for entry in entries:
            if entry.is_dir() and not entry.is_symlink() and self._safe_rmtree(entry):
                removed += 1
        return removed

    @staticmethod
    def _safe_unlink(path: Path) -> None:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
