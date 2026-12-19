"""Capture loop: levels, silence watchdog, device switching and recording of system audio."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Protocol

import numpy as np

from suflyor_engine.adapters.audio.base import (
    AudioChunk,
    AudioSource,
    DeviceLost,
    NoDevice,
)
from suflyor_engine.core.audio_math import Mono16kStream, rms_dbfs
from suflyor_engine.core.recorder import RecordError, RecordResult, WavRecorder
from suflyor_engine.core.silence import SilenceWatchdog

log = logging.getLogger(__name__)

LEVEL_INTERVAL_S = 0.1
NO_FRAMES_S = 0.3
SILENCE_TIMEOUT_S = 10.0
FLOOR_DB = -120.0

PcmListener = Callable[[np.ndarray, float], None]


class AudioSink(Protocol):
    def level(self, db: float) -> None: ...
    def state(self, running: bool, device: str | None) -> None: ...
    def record_state(self, recording: bool, seconds: float) -> None: ...
    def record_saved(self, path: Path, seconds: float) -> None: ...
    def error(self, code: str, details: dict, debug: str) -> None: ...


class AudioService:
    def __init__(
        self,
        source_factory: Callable[[], AudioSource],
        sink: AudioSink,
        recorder: WavRecorder,
        clock: Callable[[], float] = time.monotonic,
        restart_delay_s: float = 0.5,
        no_device_retry_s: float = 2.0,
    ) -> None:
        self._factory = source_factory
        self._sink = sink
        self._recorder = recorder
        self._clock = clock
        self._restart_delay_s = restart_delay_s
        self._no_device_retry_s = no_device_retry_s
        self._watchdog = SilenceWatchdog(timeout_s=SILENCE_TIMEOUT_S)
        self._task: asyncio.Task[None] | None = None
        # starts and stops of the capture: a new one waits until the old one has closed
        self._capture_lock = asyncio.Lock()
        self._device: str | None = None  # set while a source is active
        self._active = False
        self._announced = False
        self._resampler: Mono16kStream | None = None
        self._resampler_fmt: tuple[int, int] | None = None
        self._listeners: list[PcmListener] = []
        # listeners get their own converter: a recording flushes and resets its one
        self._listen_resampler: Mono16kStream | None = None
        self._listen_fmt: tuple[int, int] | None = None
        self._last_frame = 0.0
        self._last_level = float("-inf")
        self._last_db: float | None = None  # last level sent to the UI
        self._rec_cursor = 0.0  # recording is filled with audio or silence up to here
        self._last_rec_state = 0.0

    @property
    def recording(self) -> bool:
        return self._recorder.recording

    @property
    def capturing(self) -> bool:
        """Capture is on, even if there is no device right now."""
        return self._task is not None

    @property
    def record_seconds(self) -> float:
        return self._recorder.seconds if self._recorder.recording else 0.0

    def add_pcm_listener(self, cb: PcmListener) -> None:
        """`cb(pcm, now)` gets 16 kHz mono int16 audio and its arrival time while capturing."""
        self._listeners.append(cb)

    async def start(self) -> None:
        async with self._capture_lock:
            if self._task is None or self._task.done():
                self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        """Stop listening. An active recording is finished and saved first."""
        try:
            if self._recorder.recording:
                self.stop_recording()
        finally:
            await self._stop_capture()

    async def _stop_capture(self) -> None:
        async with self._capture_lock:
            if self._task is None:
                return
            self._task.cancel()
            # its own CancelledError comes back as a result; ours propagates
            (result,) = await asyncio.gather(self._task, return_exceptions=True)
            if isinstance(result, Exception):
                log.error("audio source did not close", exc_info=result)
            self._task = None
            self._active = False
            self._device = None
            self._sink.state(False, None)

    async def start_recording(self, label: str | None) -> None:
        """Open a new WAV and make sure capture runs: a recording needs audio."""
        self._recorder.start(label, datetime.now())
        self._resampler = None  # fresh filter state for each recording
        now = self._clock()
        self._rec_cursor = now
        self._last_rec_state = now
        self._sink.record_state(True, 0.0)
        await self.start()

    def stop_recording(self) -> RecordResult:
        """Finish the WAV and report record.state(False) and record.saved."""
        if not self._recorder.recording:
            raise RecordError("no recording in progress")
        self._pad_recording(self._clock())
        if self._resampler is not None:
            self._write(self._resampler.flush())
            self._resampler = None
        if not self._recorder.recording:  # the final write failed: already reported
            raise RecordError("recording failed while finishing")
        try:
            result = self._recorder.stop()
        except RecordError:
            self._sink.record_state(False, self._recorder.seconds)
            raise
        self._sink.record_state(False, result.seconds)
        self._sink.record_saved(result.path, result.seconds)
        return result

    async def tick(self) -> None:
        """Time-driven work; call every ~0.25 s. Frames may not arrive at all in silence."""
        now = self._clock()
        if self._active:
            if now - self._last_frame > NO_FRAMES_S:
                self._emit_level(FLOOR_DB, now)
                self._pad_recording(now)
            if self._watchdog.check(now):
                self._sink.error(
                    "AUDIO_SILENCE",
                    {"device": self._device, "seconds": int(SILENCE_TIMEOUT_S)},
                    f"no audible frames for {SILENCE_TIMEOUT_S} s",
                )
        else:
            # capture is (re)starting or has no device: the recording keeps wall-clock time
            self._pad_recording(now)
        if self._recorder.recording and now - self._last_rec_state >= 1.0:
            self._last_rec_state = now
            self._sink.record_state(True, self._recorder.seconds)

    # --- capture loop -------------------------------------------------

    async def _run(self) -> None:
        while True:
            try:
                source = self._factory()
            except NoDevice:
                await self._report_no_device()
                continue
            except Exception as e:
                log.exception("cannot create audio source")
                await self._report_no_device(f"cannot create audio source: {e!r}")
                continue
            self._begin(source)
            try:
                async for chunk in source.chunks():
                    self._announce(source)
                    self._on_chunk(chunk)
                # source ended on its own: stay idle, tick() keeps time-based state going
                await asyncio.Event().wait()
            except DeviceLost:
                log.info("audio device lost: %s", self._device)
            except NoDevice:
                self._active = False
                await self._report_no_device()
                continue
            except Exception:
                log.exception("audio source failed")
            finally:
                self._active = False
                self._flush_listeners()
                await source.close()
            await asyncio.sleep(self._restart_delay_s)

    async def _report_no_device(
        self, debug: str = "no WASAPI loopback device available"
    ) -> None:
        self._sink.error("AUDIO_NO_DEVICE", {}, debug)
        if self._last_db != FLOOR_DB:  # once, so the meter does not freeze mid-scale
            self._last_db = FLOOR_DB
            self._sink.level(FLOOR_DB)
        await asyncio.sleep(self._no_device_retry_s)

    def _begin(self, source: AudioSource) -> None:
        now = self._clock()
        self._device = source.device_name
        self._resampler = None
        self._resampler_fmt = None
        self._listen_resampler = None
        self._listen_fmt = None
        self._last_frame = now
        self._watchdog.reset(now)
        self._active = True
        self._announced = False
        self._announce(source)

    def _announce(self, source: AudioSource) -> None:
        """Report the running state once the device name is known (never with None)."""
        if not self._announced and source.device_name is not None:
            self._announced = True
            self._device = source.device_name
            self._sink.state(True, source.device_name)

    def _on_chunk(self, chunk: AudioChunk) -> None:
        now = self._clock()
        self._last_frame = now
        db = rms_dbfs(chunk.samples)
        self._watchdog.feed(db, now)
        self._emit_level(db, now)
        channels = chunk.samples.shape[1] if chunk.samples.ndim == 2 else 1
        fmt = (chunk.rate, channels)
        if self._listeners:
            self._feed_listeners(chunk, fmt, now)
        if not self._recorder.recording:
            return
        if self._resampler is None or self._resampler_fmt != fmt:
            self._resampler = Mono16kStream(chunk.rate, channels)
            self._resampler_fmt = fmt
        duration = len(chunk.samples) / chunk.rate
        self._pad_recording(now - duration)
        self._write(self._resampler.process(chunk.samples))
        self._rec_cursor = max(self._rec_cursor, now)

    def _feed_listeners(
        self, chunk: AudioChunk, fmt: tuple[int, int], now: float
    ) -> None:
        if self._listen_resampler is None or self._listen_fmt != fmt:
            self._listen_resampler = Mono16kStream(*fmt)
            self._listen_fmt = fmt
        self._deliver(self._listen_resampler.process(chunk.samples), now)

    def _flush_listeners(self) -> None:
        """Hand out the resampler's held-back tail (~20-40 ms) when a capture segment ends."""
        if self._listen_resampler is not None:
            tail = self._listen_resampler.flush()
            self._listen_resampler = None
            self._listen_fmt = None
            self._deliver(tail, self._clock())

    def _deliver(self, pcm: np.ndarray, now: float) -> None:
        if not len(pcm):
            return
        for cb in self._listeners:
            try:
                cb(pcm, now)
            except Exception:
                log.exception("pcm listener failed")

    def _emit_level(self, db: float, now: float) -> None:
        if now - self._last_level >= LEVEL_INTERVAL_S:
            self._last_level = now
            self._last_db = db
            self._sink.level(db)

    def _pad_recording(self, until: float) -> None:
        """Fill a gap in the recording with silence so it keeps wall-clock length."""
        if not self._recorder.recording:
            return
        gap = until - self._rec_cursor
        if gap > NO_FRAMES_S:
            self._rec_cursor = until
            self._write_silence(gap)

    def _write(self, pcm: np.ndarray) -> None:
        try:
            self._recorder.write(pcm)
        except RecordError as e:
            self._fail_recording(e)

    def _write_silence(self, seconds: float) -> None:
        try:
            self._recorder.write_silence(seconds)
        except RecordError as e:
            self._fail_recording(e)

    def _fail_recording(self, e: RecordError) -> None:
        self._sink.error("RECORD_FAILED", {}, str(e))
        with contextlib.suppress(RecordError):
            self._recorder.stop()
        self._sink.record_state(False, 0.0)
