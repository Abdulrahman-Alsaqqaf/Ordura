"""
Short replay window for refresh token rotation.

The browser can lose the response of a successful rotation (a fast reload aborts it), and several
tabs can present the same token at once. Without a window, Token Reuse Detection treats both as
theft and signs the user out. This module remembers, for a few seconds, which token replaced a
consumed one, so the same browser receives the same successor instead of a revoked session.

Scope: process-local memory for the single-process MVP, like `BoundedProcessLocalRateLimiter`.
With several API processes a replay that reaches another process falls back to the database
rule, which revokes the family. Nothing here is persisted or logged.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from contextlib import asynccontextmanager
from dataclasses import dataclass
import time
from typing import Any, AsyncIterator, Callable, Optional
import uuid


@dataclass(frozen=True, slots=True)
class _Entry:
    expires_at: float
    successor_hash: str
    binding: str
    value: Any


class RefreshReplayWindow:
    """Maps a consumed token hash to its successor until the window closes."""

    def __init__(
        self, *, clock: Callable[[], float] = time.monotonic, max_entries: int = 10000
    ) -> None:
        self._clock = clock
        self._max_entries = max_entries
        self._entries: OrderedDict[tuple[uuid.UUID, str], _Entry] = OrderedDict()
        # family -> (lock, number of requests that hold it or wait for it)
        self._locks: dict[uuid.UUID, tuple[asyncio.Lock, int]] = {}

    @property
    def size(self) -> int:
        return len(self._entries)

    @property
    def lock_count(self) -> int:
        return len(self._locks)

    @asynccontextmanager
    async def family_lock(self, family_id: uuid.UUID) -> AsyncIterator[None]:
        """Lets one refresh per session family run at a time, so the second sees the first."""
        lock, users = self._locks.get(family_id, (asyncio.Lock(), 0))
        self._locks[family_id] = (lock, users + 1)
        try:
            async with lock:
                yield
        finally:
            _, users = self._locks[family_id]
            if users == 1:
                del self._locks[family_id]
            else:
                self._locks[family_id] = (lock, users - 1)

    def _drop_expired(self) -> None:
        now = self._clock()
        for key in [k for k, entry in self._entries.items() if entry.expires_at <= now]:
            del self._entries[key]

    def remember(
        self,
        family_id: uuid.UUID,
        consumed_hash: str,
        successor_hash: str,
        *,
        binding: str,
        value: Any,
        window_seconds: int,
    ) -> None:
        self._drop_expired()
        if window_seconds <= 0:
            return
        self._entries[(family_id, consumed_hash)] = _Entry(
            self._clock() + window_seconds, successor_hash, binding, value
        )
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)

    def find(self, family_id: uuid.UUID, presented_hash: str, *, binding: str) -> Optional[Any]:
        """Returns the newest successor's value, or `None` when the database must decide."""
        self._drop_expired()
        found: Optional[_Entry] = None
        entry = self._entries.get((family_id, presented_hash))
        while entry is not None:
            if entry.binding != binding:
                return None
            found = entry
            entry = self._entries.get((family_id, entry.successor_hash))
        return found.value if found is not None else None

    def forget_family(self, family_id: uuid.UUID) -> None:
        for key in [k for k in self._entries if k[0] == family_id]:
            del self._entries[key]


refresh_replay_window = RefreshReplayWindow()


def get_refresh_replay_window() -> RefreshReplayWindow:
    """FastAPI dependency returning the process-local replay window (overridable in tests)."""
    return refresh_replay_window
