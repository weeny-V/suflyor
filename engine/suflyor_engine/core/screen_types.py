"""Screen capture interface shared by core and the screen adapters. No external dependencies."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from suflyor_engine.core.llm_types import ImagePart


@dataclass(frozen=True)
class ScreenRect:
    """A rectangle of the virtual screen in physical pixels. `x` and `y` may be
    negative: a monitor to the left of or above the main one."""

    x: int
    y: int
    width: int
    height: int


class ScreenError(Exception):
    """The picture could not be taken or is useless. The text is a short fixed code:
    it never holds what was on the screen, and never a path."""


class ScreenGrabber(Protocol):
    async def grab(self, rect: ScreenRect) -> ImagePart:
        """The region as a picture ready for the model. Raises ScreenError."""
        ...
