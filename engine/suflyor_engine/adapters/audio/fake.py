"""Scripted audio source for tests."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from suflyor_engine.adapters.audio.base import AudioChunk


class FakeAudioSource:
    def __init__(
        self,
        device_name: str,
        chunks: list[AudioChunk | Exception],
        delay_s: float = 0.0,
    ) -> None:
        self.device_name: str | None = device_name
        self._items = list(chunks)
        self._delay_s = delay_s
        self.closed = False

    async def chunks(self) -> AsyncIterator[AudioChunk]:
        for item in self._items:
            if self._delay_s:
                await asyncio.sleep(self._delay_s)
            if isinstance(item, Exception):
                raise item
            yield item

    async def close(self) -> None:
        self.closed = True
