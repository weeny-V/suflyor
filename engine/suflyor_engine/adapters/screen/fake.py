"""Scripted screen grabber for tests."""

from __future__ import annotations

from suflyor_engine.core.llm_types import ImagePart
from suflyor_engine.core.screen_types import ScreenRect


class FakeGrabber:
    def __init__(self, result: ImagePart | Exception) -> None:
        self._result = result
        self.rects: list[ScreenRect] = []

    async def grab(self, rect: ScreenRect) -> ImagePart:
        self.rects.append(rect)
        if isinstance(self._result, Exception):
            raise self._result
        return self._result
