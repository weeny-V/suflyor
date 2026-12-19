"""Work that goes on when whoever asked for it is gone.

A client that leaves cancels its requests, and a cancelled `asyncio.to_thread` lets go of
its lock while the thread still writes. The next write would then run beside it, and the
older one could win. So a change of the settings or the keys runs in a task of its own.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Any


class Finishing:
    def __init__(self) -> None:
        self._tasks: set[asyncio.Task[Any]] = set()

    def start[T](self, work: Coroutine[Any, Any, T]) -> asyncio.Task[T]:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def run[T](self, work: Coroutine[Any, Any, T]) -> T:
        """Its result. If the caller is cancelled, the work is not."""
        return await asyncio.shield(self.start(work))

    async def aclose(self, timeout_s: float) -> None:
        """Wait for what is under way, then give up on it. Safe to call again."""
        tasks = list(self._tasks)
        if not tasks:
            return
        _, late = await asyncio.wait(tasks, timeout=timeout_s)
        for task in late:
            task.cancel()
        await asyncio.gather(*late, return_exceptions=True)
