"""Live transcription of one audio source: one STT stream, reconnects, utterances.

Concurrency: `feed()` and `tick()` only append to an in-memory buffer (capped at 5 s, oldest
dropped) and wake the sender; they never await the network. One run task owns the stream:
it connects, then runs a sender (buffer -> stream.send) and a receiver (stream.events() ->
assembler -> sink) side by side until the stream fails or `stop()` sets the stop event.
Failures close the stream and either wait out a backoff or end the task (bad key, no money).
`start()`/`stop()` are serialized by a lock, so there is never more than one stream.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections import deque
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from typing import Protocol

import numpy as np

from suflyor_engine.core.stt_types import (
    KeyStore,
    Source,
    SttConnect,
    SttEndpoint,
    SttError,
    SttErrorKind,
    SttState,
    SttStream,
    SttUpdate,
)
from suflyor_engine.core.transcript import TranscriptAssembler, Utterance

log = logging.getLogger(__name__)

RATE = 16000
BYTES_PER_S = RATE * 2  # mono int16
MAX_BUFFER_S = 5.0
NO_FRAMES_S = 0.3
PARTIAL_INTERVAL_S = 0.1  # transcript.partial at most 10 times a second
CONNECT_TIMEOUT_S = 10.0
SEND_TIMEOUT_S = 5.0
FINISH_TIMEOUT_S = 1.5
CLOSE_TIMEOUT_S = 0.4  # finish + close stay within the 2 s budget
BACKOFF_S = (1.0, 2.0, 5.0, 10.0)
HISTORY_SIZE = 20
HEALTHY_AFTER_S = 60.0  # a stream this old counts as healthy even without an event

ERROR_CODES: dict[SttErrorKind, str] = {
    "bad_key": "STT_BAD_KEY",
    "no_balance": "STT_NO_BALANCE",
    "rate_limit": "STT_RATE_LIMIT",
    "network": "STT_NETWORK",
    "failed": "STT_FAILED",
}


class TranscriptSink(Protocol):
    def partial(self, source: Source, text: str, lang: str | None) -> None: ...
    def final(self, u: Utterance, latency_ms: int) -> None: ...
    def stt_state(
        self,
        source: Source,
        state: SttState,
        provider: str | None,
        retry_in_s: float | None,
    ) -> None: ...
    def error(self, code: str, details: dict, debug: str) -> None: ...


class TranscriptService:
    def __init__(
        self,
        source: Source,
        connect_for: Callable[[str], SttConnect],
        keys: KeyStore,
        provider: Callable[[], str],
        sink: TranscriptSink,
        clock: Callable[[], float] = time.monotonic,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        backoff_s: Sequence[float] = BACKOFF_S,
        connect_timeout_s: float = CONNECT_TIMEOUT_S,
        send_timeout_s: float = SEND_TIMEOUT_S,
        finish_timeout_s: float = FINISH_TIMEOUT_S,
        close_timeout_s: float = CLOSE_TIMEOUT_S,
    ) -> None:
        self._source: Source = source
        self._connect_for = connect_for
        self._keys = keys
        self._provider_of = provider
        self._sink = sink
        self._clock = clock
        self._sleep = sleep
        self._backoff = tuple(backoff_s)
        self._connect_timeout_s = connect_timeout_s
        self._send_timeout_s = send_timeout_s
        self._finish_timeout_s = finish_timeout_s
        # a stop that must be quicker (exit) caps the finish, also one under way
        self._finish_cap = math.inf
        self._finishing: asyncio.Timeout | None = None
        self._close_timeout_s = close_timeout_s
        self._assembler = TranscriptAssembler(source)
        self._history: deque[Utterance] = deque(maxlen=HISTORY_SIZE)
        self._lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        self._state: SttState = "off"
        self._key = ""  # only to scrub it from error texts
        self._stop = asyncio.Event()
        # a stream is open: stop() then finishes it instead of cancelling the task
        self._live = False
        # the open stream has delivered an event: only then do backoff and error streak reset
        self._healthy = False
        self._buf = bytearray()  # audio not yet sent, ends at _audio_end
        self._audio = asyncio.Event()
        self._t0 = 0.0  # session start
        self._audio_end = 0.0  # audio (real or padded) is buffered or sent up to here
        # session time of the current stream's first sample; a float so that many tiny
        # corrections add up exactly, rounded only where it is applied
        self._offset_ms = 0.0
        self._partial: tuple[str, str | None] | None = None  # throttled, not yet sent
        self._last_partial = -math.inf

    @property
    def history(self) -> list[Utterance]:
        return list(self._history)

    def clear_history(self) -> None:
        self._history.clear()

    @property
    def state(self) -> SttState:
        return self._state

    @property
    def _running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def start(self) -> None:
        async with self._lock:
            if self._running:
                return
            old, self._task = self._task, None  # ended: bad key, no balance or a crash
            if old is not None and not old.cancelled() and old.exception() is not None:
                log.error("stt task failed", exc_info=old.exception())
            provider = self._provider_of()
            try:  # Credential Manager is blocking I/O: keep it off the event loop
                key = await asyncio.to_thread(self._keys.get, provider)
            except Exception as e:
                log.exception("stt key store failed")
                self._sink.error(
                    "STT_FAILED",
                    {"provider": provider},
                    f"cannot read the key: {type(e).__name__}",
                )
                self._set_state("off", None)
                return
            if not key:
                self._sink.error(
                    "STT_NO_KEY", {"provider": provider}, "no API key saved"
                )
                self._set_state("off", None)
                return
            connect = self._connect_for(provider)
            self._key = key
            self._t0 = self._audio_end = self._clock()
            self._buf.clear()
            self._audio.clear()
            self._stop.clear()
            self._partial = None
            self._finish_cap = math.inf
            self._set_state("connecting", provider)
            self._task = asyncio.create_task(self._run(connect, key, provider))

    async def stop(self, finish_timeout_s: float | None = None) -> None:
        """Close the stream within 2 s; the unfinished utterance is emitted as final.

        `finish_timeout_s` shortens the wait for the provider's last words, also for
        a stop already under way (on exit, the shell's deadline comes first)."""
        if finish_timeout_s is not None:
            self._hurry(finish_timeout_s)
        async with self._lock:
            task, self._task = self._task, None
            if task is None:
                if self._state != "off":
                    self._set_state("off", None)
                return
            self._stop.set()
            if not self._live:  # connecting or waiting to reconnect: nothing to finish
                task.cancel()
            try:
                # the task's own CancelledError comes back as a result; ours propagates
                (result,) = await asyncio.gather(task, return_exceptions=True)
                if isinstance(result, Exception):
                    log.error("stt task failed", exc_info=result)
            finally:
                self._live = False
                self._buf.clear()
                self._partial = None
                self._set_state("off", None)

    def _hurry(self, finish_timeout_s: float) -> None:
        self._finish_cap = min(self._finish_cap, finish_timeout_s)
        finishing = self._finishing
        if finishing is not None and not finishing.expired():
            when = asyncio.get_running_loop().time() + finish_timeout_s
            current = finishing.when()
            if current is None or when < current:
                finishing.reschedule(when)

    def feed(self, pcm16k: np.ndarray, now: float) -> None:
        """16 kHz mono int16 audio that arrived at `now`. Never blocks."""
        if not self._running:
            return
        data = pcm16k.astype(np.int16, copy=False).tobytes()
        self._pad(now - len(data) / BYTES_PER_S)
        self._buf += data
        # the audio's length moves the clock, not `now`: a frame that arrives late must not
        # stretch the provider's clock, and a short gap stays unfilled until a later pad
        self._audio_end += len(data) / BYTES_PER_S
        over = self._audio_end - now
        if over > 0:
            # The clock is ahead of the wall (frames that were held back came in a burst on
            # top of the silence padded for them): the open stream's sample times are that
            # much too late. Without a stream the offset is computed from `_audio_end` when
            # it opens.
            self._audio_end = now
            if self._live:
                self._offset_ms -= over * 1000
        self._trim()
        self._audio.set()

    async def tick(self, now: float) -> None:
        """Call every ~0.25 s: fills silence when no frames come, sends throttled partials."""
        if self._running and now - self._audio_end > NO_FRAMES_S:
            self._pad(now)
            self._audio.set()
        self._flush_partial()

    # --- audio buffer -------------------------------------------------

    def _pad(self, until: float) -> None:
        """Fill a gap in the audio with silence: the provider's clock follows the wall clock."""
        gap = until - self._audio_end
        if gap <= NO_FRAMES_S:
            return
        self._audio_end = until
        samples = round(gap * RATE)
        kept = min(samples, int(MAX_BUFFER_S * RATE))
        self._buf += bytes(kept * 2)
        self._dropped((samples - kept) * 2)
        self._trim()

    def _trim(self) -> None:
        excess = len(self._buf) - int(MAX_BUFFER_S * BYTES_PER_S)
        if excess > 0:
            del self._buf[:excess]
            self._dropped(excess)

    def _dropped(self, nbytes: int) -> None:
        """Audio that will never reach the open stream: its clock is that much behind.
        (A stream not yet open takes its offset from what is left in the buffer.)"""
        if self._live:
            self._offset_ms += nbytes * 1000 / BYTES_PER_S

    # --- stream lifecycle ---------------------------------------------

    async def _run(self, connect: SttConnect, key: str, provider: str) -> None:
        try:
            await self._run_loop(connect, key, provider)
        except Exception as e:  # task boundary: a bug must not leave the UI on "live"
            log.exception("stt %s service crashed", provider)
            self._sink.error(
                "STT_FAILED",
                {"provider": provider},
                self._describe(self._as_stt_error(e)),
            )
            self._set_state("stopped", provider)

    async def _run_loop(self, connect: SttConnect, key: str, provider: str) -> None:
        attempt = 0
        streak = False  # an error was already reported for the current run of failures
        while not self._stop.is_set():
            try:
                stream = await self._open(connect, key)
            except SttError as e:
                err = e
            except Exception as e:  # service loop boundary: anything else is "failed"
                log.exception("stt %s connect failed unexpectedly", provider)
                err = self._as_stt_error(e)
            else:
                opened = self._clock()
                failure = await self._serve(stream, provider)
                if failure is None:
                    return  # stopped
                # a stream that opens and dies at once is no recovery; one that lived
                # long enough without an event (a quiet call) is
                if self._healthy or self._clock() - opened >= HEALTHY_AFTER_S:
                    attempt, streak = 0, False
                err = failure
            debug = self._describe(err)
            log.warning("stt %s stream error: %s", provider, debug)
            details = {"provider": provider}
            if not err.retryable:
                self._sink.error(ERROR_CODES[err.kind], details, debug)
                self._set_state("stopped", provider)
                return
            if self._stop.is_set():
                return
            if not streak:
                streak = True
                self._sink.error(ERROR_CODES[err.kind], details, debug)
            delay = self._backoff[min(attempt, len(self._backoff) - 1)]
            attempt += 1
            self._set_state("reconnecting", provider, delay)
            await self._sleep(delay)

    async def _open(self, connect: SttConnect, key: str) -> SttStream:
        fut = asyncio.ensure_future(connect(key))
        try:
            async with asyncio.timeout(self._connect_timeout_s):
                return await fut
        except TimeoutError:
            await self._discard(fut)
            raise SttError(
                "network", f"no connection in {self._connect_timeout_s:.1f} s"
            ) from None
        except asyncio.CancelledError:
            await self._discard(fut)
            raise

    async def _discard(self, fut: asyncio.Future[SttStream]) -> None:
        """A connect abandoned by stop() or a timeout: a stream it just opened is closed."""
        if not fut.done():
            fut.cancel()
        elif not fut.cancelled() and fut.exception() is None:
            await self._close_quietly(fut.result())

    async def _serve(self, stream: SttStream, provider: str) -> SttError | None:
        """Run one open stream. Returns None when stopped, the failure otherwise."""
        self._live = True
        self._healthy = False
        tasks: list[asyncio.Task[object]] = []
        try:
            self._offset_ms = (
                self._audio_end - len(self._buf) / BYTES_PER_S - self._t0
            ) * 1000
            self._set_state("live", provider)
            if self._buf:
                self._audio.set()
            sender = asyncio.create_task(self._send_loop(stream))
            receiver = asyncio.create_task(self._recv_loop(stream))
            stopper = asyncio.create_task(self._stop.wait())
            tasks += [sender, receiver, stopper]
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            if stopper.done():
                await self._finish(stream, sender, receiver)
                return None
            failed = receiver if receiver.done() else sender
            exc = failed.exception() if not failed.cancelled() else None
            if exc is not None and not isinstance(exc, SttError):
                log.error("stt stream failed unexpectedly", exc_info=exc)
            return self._as_stt_error(
                exc or SttError("failed", "the provider ended the stream")
            )
        finally:
            try:
                for t in tasks:
                    t.cancel()
                await self._close_quietly(stream)
                await asyncio.gather(*tasks, return_exceptions=True)
                done = self._assembler.flush()
                if done is not None:
                    self._emit_final(done)
            finally:
                self._live = False

    async def _finish(
        self,
        stream: SttStream,
        sender: asyncio.Task[None],
        receiver: asyncio.Task[None],
    ) -> None:
        """Send what is buffered, end the stream and collect the last words, bounded."""
        limit = min(self._finish_timeout_s, self._finish_cap)
        try:
            async with asyncio.timeout(limit) as finishing:
                self._finishing = finishing
                sender.cancel()  # and wait for it: two sends must never overlap
                await asyncio.gather(sender, return_exceptions=True)
                if self._buf:
                    data = bytes(self._buf)
                    self._buf.clear()
                    await stream.send(data)
                await stream.finish()
                await receiver
        except TimeoutError:
            log.info("stt finish timed out (limit %.1f s)", limit)
        except SttError as e:  # best effort: the stream is closed next anyway
            log.info("stt finish failed: %s", self._describe(e))
        except Exception:
            log.exception("stt finish failed unexpectedly")
        finally:
            self._finishing = None

    async def _send_loop(self, stream: SttStream) -> None:
        while True:
            await self._audio.wait()
            self._audio.clear()
            while self._buf:
                data = bytes(self._buf)
                self._buf.clear()
                try:
                    async with asyncio.timeout(self._send_timeout_s):
                        await stream.send(data)
                except TimeoutError:
                    raise SttError(
                        "network", f"send stuck for {self._send_timeout_s:.1f} s"
                    ) from None

    async def _recv_loop(self, stream: SttStream) -> None:
        async for ev in stream.events():
            self._healthy = True
            self._on_event(ev)

    async def _close_quietly(self, stream: SttStream) -> None:
        try:
            await asyncio.wait_for(stream.close(), self._close_timeout_s)
        except TimeoutError:
            log.warning("stt close timed out")
        except Exception:  # closing must never fail stop()
            log.exception("stt close failed")

    # --- events -------------------------------------------------------

    def _on_event(self, ev: SttUpdate | SttEndpoint) -> None:
        lang = None
        if isinstance(ev, SttUpdate):
            lang = ev.lang
            # stream time -> session time (never before the session began)
            if ev.end_ms is not None:
                ev = replace(ev, end_ms=max(0, round(ev.end_ms + self._offset_ms)))
            if ev.start_ms is not None:
                ev = replace(ev, start_ms=max(0, round(ev.start_ms + self._offset_ms)))
        partial, done = self._assembler.feed(ev)
        if done is not None:
            self._emit_final(done)
        if partial is not None:
            self._partial = (partial, lang)
            self._flush_partial()

    def _flush_partial(self) -> None:
        if self._partial is None:
            return
        now = self._clock()
        if now - self._last_partial < PARTIAL_INTERVAL_S:
            return
        text, lang = self._partial
        self._partial = None
        self._last_partial = now
        self._sink.partial(self._source, text, lang)

    def _emit_final(self, u: Utterance) -> None:
        self._partial = None  # the final replaces the partial
        self._history.append(u)
        latency_ms = round((self._clock() - self._t0) * 1000) - u.end_ms
        self._sink.final(u, latency_ms)
        log.info("stt utterance id=%d lang=%s latency_ms=%d", u.id, u.lang, latency_ms)

    # --- helpers ------------------------------------------------------

    def _set_state(
        self, state: SttState, provider: str | None, retry_in_s: float | None = None
    ) -> None:
        self._state = state
        self._sink.stt_state(self._source, state, provider, retry_in_s)

    @staticmethod
    def _as_stt_error(e: BaseException) -> SttError:
        if isinstance(e, SttError):
            return e
        return SttError("failed", f"{type(e).__name__}: {e}")

    def _describe(self, err: SttError) -> str:
        text = f"{err.kind}: {err.debug}" if err.debug else err.kind
        return text.replace(self._key, "***") if self._key else text
