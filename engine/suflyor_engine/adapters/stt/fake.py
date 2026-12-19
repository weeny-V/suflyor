"""Scripted speech recognition stream for tests (core, server and later tasks)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterable, Sequence

from suflyor_engine.core.stt_types import SttEndpoint, SttStream, SttUpdate

Event = SttUpdate | SttEndpoint
_END = object()


class FakeSttStream:
    """Plays scripted events (an Exception in the script is raised from events()).

    Records every byte sent. `push`/`fail`/`end` drive it from a test while it runs.
    `finish()` delivers `on_finish` events and ends the stream, unless `answer_finish`
    is False: then it never answers and only `close()` ends it. With `hang_send` every
    `send()` blocks until the stream is closed (a stuck connection).
    """

    def __init__(
        self,
        script: Iterable[Event | Exception] = (),
        *,
        answer_finish: bool = True,
        on_finish: Iterable[Event] = (),
        send_error: Exception | None = None,
        hang_send: bool = False,
    ) -> None:
        self._queue: asyncio.Queue[object] = asyncio.Queue()
        for item in script:
            self._queue.put_nowait(item)
        self._answer_finish = answer_finish
        self._on_finish = list(on_finish)
        self.send_error = send_error
        self.hang_send = hang_send
        self._closed_event = asyncio.Event()
        self.sent = bytearray()
        self.chunks: list[bytes] = []
        self.finished = False
        self.closed = False

    # --- test controls ------------------------------------------------

    def push(self, ev: Event) -> None:
        self._queue.put_nowait(ev)

    def fail(self, err: Exception) -> None:
        self._queue.put_nowait(err)

    def end(self) -> None:
        """The provider ends the stream on its own."""
        self._queue.put_nowait(_END)

    def last_words(self, *events: Event) -> None:
        """What `finish()` will deliver."""
        self._on_finish = list(events)

    # --- SttStream ----------------------------------------------------

    async def send(self, pcm: bytes) -> None:
        if self.send_error is not None:
            raise self.send_error
        if self.hang_send:
            await self._closed_event.wait()
        self.chunks.append(pcm)
        self.sent += pcm

    async def events(self) -> AsyncIterator[Event]:
        while True:
            item = await self._queue.get()
            if item is _END:
                return
            if isinstance(item, Exception):
                raise item
            assert isinstance(item, SttUpdate | SttEndpoint)
            yield item

    async def finish(self) -> None:
        self.finished = True
        if self._answer_finish:
            for ev in self._on_finish:
                self._queue.put_nowait(ev)
            self._queue.put_nowait(_END)

    async def close(self) -> None:
        self.closed = True
        self._closed_event.set()
        self._queue.put_nowait(_END)


class FakeSttConnector:
    """An `SttConnect`: each call opens the next scripted outcome.

    Outcomes are FakeSttStream objects or exceptions to raise; when they run out a new
    FakeSttStream is opened. Set `gate` to hold connections until the event is set.
    """

    def __init__(
        self,
        outcomes: Iterable[FakeSttStream | Exception] = (),
        *,
        answer_finish: bool = True,
    ) -> None:
        self._outcomes = list(outcomes)
        self._answer_finish = answer_finish
        self.gate: asyncio.Event | None = None
        self.keys: list[str] = []
        self.languages: list[tuple[str, ...]] = []
        self.streams: list[FakeSttStream] = []

    @property
    def connects(self) -> int:
        return len(self.keys)

    @property
    def open_streams(self) -> list[FakeSttStream]:
        return [s for s in self.streams if not s.closed]

    async def __call__(self, key: str, languages: Sequence[str] = ()) -> SttStream:
        self.keys.append(key)
        self.languages.append(tuple(languages))
        if self.gate is not None:
            await self.gate.wait()
        if self._outcomes:
            outcome = self._outcomes.pop(0)
        else:
            outcome = FakeSttStream(answer_finish=self._answer_finish)
        if isinstance(outcome, Exception):
            raise outcome
        self.streams.append(outcome)
        return outcome
