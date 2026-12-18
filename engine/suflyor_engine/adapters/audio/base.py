"""Audio source interface. Dependency-free: core imports only this module from adapters."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Protocol

import numpy as np


@dataclass(frozen=True)
class AudioChunk:
    samples: np.ndarray  # float32, shape (n, channels)
    rate: int


class NoDevice(Exception):
    """No output device to capture from."""


class DeviceLost(Exception):
    """The captured device went away or the default device changed."""


class AudioSource(Protocol):
    device_name: str | None

    def chunks(self) -> AsyncIterator[AudioChunk]: ...

    async def close(self) -> None: ...
