"""Runs a pure, slow analysis in a thread and keeps the last few results by their input."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Callable, Hashable, Iterable
from typing import Any


class AnalysisCache:
    """
    `scope` holds the restaurant, the branch and every small input, and is compared exactly: that is what keeps one
    restaurant's result from answering another's question. `rows` are the thousands of rows the analysis reads,
    compared by hash because this runs on the event loop. Results are shared, so callers must not change them.
    """

    def __init__(self, *, max_entries: int) -> None:
        self._max_entries = max_entries
        self._results: OrderedDict[Hashable, Any] = OrderedDict()
        self._running: dict[Hashable, asyncio.Task[Any]] = {}

    async def get(
        self, scope: tuple[Hashable, ...], rows: Iterable[Iterable[Hashable]], build: Callable[[], Any]
    ) -> Any:
        key = (scope, tuple(hash(tuple(part)) for part in rows))
        if key in self._results:
            self._results.move_to_end(key)
            return self._results[key]
        task = self._running.get(key)
        if task is None:
            task = self._running[key] = asyncio.create_task(asyncio.to_thread(build))
            task.add_done_callback(lambda done: self._finish(key, done))
        # One caller leaving must not cancel the analysis the others wait for.
        return await asyncio.shield(task)

    def _finish(self, key: Hashable, task: asyncio.Task[Any]) -> None:
        self._running.pop(key, None)
        if task.cancelled() or task.exception() is not None:
            return
        self._results[key] = task.result()
        while len(self._results) > self._max_entries:
            self._results.popitem(last=False)
