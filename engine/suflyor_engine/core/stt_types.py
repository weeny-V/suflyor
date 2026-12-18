"""Speech recognition interfaces shared by core and the STT adapters. No external dependencies."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Literal, Protocol

Source = Literal["them", "me"]
SttState = Literal["off", "connecting", "live", "reconnecting", "stopped"]
SttErrorKind = Literal["bad_key", "no_balance", "rate_limit", "network", "failed"]

RETRYABLE: frozenset[SttErrorKind] = frozenset({"rate_limit", "network", "failed"})


@dataclass(frozen=True)
class SttUpdate:
    """One provider message. `final` became final now and is appended to the utterance;
    `pending` is the whole current non-final tail. `end_ms` and `start_ms` (start of the
    text in this message, if the provider gives it) are in stream time."""

    final: str
    pending: str
    lang: str | None
    end_ms: int | None
    start_ms: int | None = None


@dataclass(frozen=True)
class SttEndpoint:
    """The current utterance is finished."""


class SttError(Exception):
    """A provider failure. `debug` is for logs; adapters must not put the key in it."""

    def __init__(self, kind: SttErrorKind, debug: str = "") -> None:
        super().__init__(f"{kind}: {debug}" if debug else kind)
        self.kind: SttErrorKind = kind
        self.debug = debug
        self.retryable: bool = kind in RETRYABLE


class SttStream(Protocol):
    async def send(self, pcm: bytes) -> None:
        """Send 16 kHz mono int16 little-endian audio."""
        ...

    def events(self) -> AsyncIterator[SttUpdate | SttEndpoint]:
        """Recognition events; raises SttError on failure, ends when the stream is over."""
        ...

    async def finish(self) -> None:
        """Signal end of audio and let the provider deliver its last words."""
        ...

    async def close(self) -> None:
        """Drop the connection at once."""
        ...


SttConnect = Callable[[str], Awaitable[SttStream]]  # argument: the API key


class KeyStore(Protocol):
    def get(self, provider: str) -> str | None: ...
    def set(self, provider: str, key: str) -> None: ...
    def delete(self, provider: str) -> None: ...
