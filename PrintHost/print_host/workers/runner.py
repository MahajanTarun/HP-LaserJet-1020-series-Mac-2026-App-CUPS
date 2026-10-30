"""Supervised in-process worker loop.

One thread per responsibility, each guarded by a renewable database lease.  An
exception is logged as a redacted health event and never reaches HTTP serving.
"""

from __future__ import annotations

import threading
import time
from typing import Protocol

from sqlalchemy.orm import Session, sessionmaker

from ..config import AppConfig
from ..domain.ids import uuid7
from ..logging import get_logger
from .lease import acquire_lease, release_lease

logger = get_logger(__name__)


class PeriodicTask(Protocol):
    name: str
    interval_seconds: float

    def run_once(self) -> None: ...


class WorkerRunner:
    def __init__(
        self,
        *,
        config: AppConfig,
        session_factory: sessionmaker[Session],
        tasks: list[PeriodicTask],
    ) -> None:
        self.config = config
        self.session_factory = session_factory
        self.tasks = tasks
        self.owner_id = uuid7()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        if self._threads:
            return
        for task in self.tasks:
            thread = threading.Thread(
                target=self._loop,
                name=f"print-host-{task.name}",
                args=(task,),
                daemon=True,
            )
            thread.start()
            self._threads.append(thread)
        logger.info("Started %s background worker(s).", len(self._threads))

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        for thread in self._threads:
            thread.join(timeout=timeout)
        self._threads.clear()
        logger.info("Background workers stopped.")

    def _loop(self, task: PeriodicTask) -> None:
        failures = 0
        while not self._stop.is_set():
            started = time.monotonic()
            try:
                with self.session_factory() as db:
                    if acquire_lease(
                        db,
                        task_key=task.name,
                        owner_id=self.owner_id,
                        lease_seconds=self.config.workers.lease_seconds,
                    ):
                        task.run_once()
            except Exception:
                failures += 1
                logger.exception(
                    "Worker iteration failed.",
                    extra={"worker": task.name},
                )
                backoff = min(2 ** min(failures, 5), 30)
                self._stop.wait(backoff)
                continue
            failures = 0
            elapsed = time.monotonic() - started
            wait_for = max(task.interval_seconds - elapsed, 0.2)
            self._stop.wait(wait_for)
