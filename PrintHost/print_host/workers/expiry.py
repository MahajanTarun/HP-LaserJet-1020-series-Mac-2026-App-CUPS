from __future__ import annotations

from ..services.session_service import SessionService


class ExpiryWorker:
    name = "expiry"

    def __init__(self, *, sessions: SessionService, interval_seconds: float = 1.0) -> None:
        self.sessions = sessions
        self.interval_seconds = interval_seconds

    def run_once(self) -> None:
        # Expiration is server-owned; browsers may be closed.
        self.sessions.expire_due_sessions(limit=50)
