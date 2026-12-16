"""Sortable, high-entropy identifiers (UUIDv7)."""

from __future__ import annotations

import os
import threading
import time
import uuid

_lock = threading.Lock()
_last_ms = 0
_sequence = 0


def uuid7() -> str:
    """Return a UUIDv7 string.

    The timestamp occupies the high bits so IDs sort by creation time.  A small
    in-process sequence prevents collisions when many IDs are minted in the same
    millisecond.
    """
    global _last_ms, _sequence
    with _lock:
        now_ms = int(time.time() * 1000)
        if now_ms < _last_ms:
            # Clock went backwards; keep issuing monotonically increasing IDs.
            now_ms = _last_ms
        if now_ms == _last_ms:
            _sequence = (_sequence + 1) & 0xFFF
        else:
            _last_ms = now_ms
            _sequence = 0
        rand = int.from_bytes(os.urandom(10), "big")
        value = (
            ((now_ms & 0xFFFFFFFFFFFF) << 80)
            | (0x7 << 76)
            | ((_sequence & 0xFFF) << 64)
            | (0x2 << 62)
            | (rand & ((1 << 62) - 1))
        )
        return str(uuid.UUID(int=value))
