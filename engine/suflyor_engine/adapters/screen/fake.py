"""Scripted screen grabber for tests."""

from __future__ import annotations

import asyncio

from suflyor_engine.core.llm_types import ImagePart
from suflyor_engine.core.screen_types import ScreenRect


class FakeGrabber:
    """`result` is delivered or raised; while `gate` is set, only after that event."""

    def __init__(self, result: ImagePart | Exception) -> None:
        self.result = result
        self.gate: asyncio.Event | None = None
        self.rects: list[ScreenRect] = []

    async def grab(self, rect: ScreenRect) -> ImagePart:
        self.rects.append(rect)
        if self.gate is not None:
            await self.gate.wait()
        if isinstance(self.result, Exception):
            raise self.result
        return self.result
