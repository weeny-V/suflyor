import asyncio
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pytest

from suflyor_engine.adapters.audio.base import (
    AudioChunk,
    AudioSource,
    DeviceLost,
    NoDevice,
)
from suflyor_engine.adapters.audio.fake import FakeAudioSource
from suflyor_engine.core.audio_service import AudioService
from suflyor_engine.core.recorder import RecordError, WavRecorder


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def advance(self, dt: float) -> None:
        self.t += dt


@dataclass
class ErrorCall:
    code: str
    details: dict
    debug: str


@dataclass
class Sink:
    levels: list[float] = field(default_factory=list)
    states: list[tuple[bool, str | None]] = field(default_factory=list)
    rec_states: list[tuple[bool, float]] = field(default_factory=list)
    errors: list[ErrorCall] = field(default_factory=list)
    saved: list[tuple[Path, float]] = field(default_factory=list)
    log: list[str] = field(default_factory=list)  # event kinds in emission order

    def level(self, db: float) -> None:
        self.levels.append(db)

    def state(self, running: bool, device: str | None) -> None:
        self.states.append((running, device))
        self.log.append(f"state:{running}")

    def record_state(self, recording: bool, seconds: float) -> None:
        self.rec_states.append((recording, seconds))
        self.log.append(f"record_state:{recording}")

    def record_saved(self, path: Path, seconds: float) -> None:
        self.saved.append((path, seconds))
        self.log.append("record_saved")

    def error(self, code: str, details: dict, debug: str) -> None:
        self.errors.append(ErrorCall(code, details, debug))
        self.log.append(f"error:{code}")


class ClockedSource:
    """Advances the fake clock before each chunk, like real-time capture."""

    def __init__(
        self, name: str, clock: Clock, n: int, dt: float, frames: int, rate: int
    ):
        self.device_name: str | None = name
        self._clock, self._n, self._dt = clock, n, dt
        self._chunk = chunk(frames, rate)
        self.done = False
        self.go = asyncio.Event()
        self.go.set()

    async def chunks(self) -> AsyncIterator[AudioChunk]:
        await self.go.wait()
        for _ in range(self._n):
            await asyncio.sleep(0)
            self._clock.advance(self._dt)
            yield self._chunk
        self.done = True

    async def close(self) -> None:
        pass


def chunk(frames: int = 480, rate: int = 48000, amp: float = 0.1) -> AudioChunk:
    return AudioChunk(np.full((frames, 2), amp, np.float32), rate)


async def until(cond: Callable[[], bool], timeout: float = 2.0) -> None:  # noqa: ASYNC109 - test helper, the value feeds wait_for
    async def loop() -> None:
        while not cond():  # noqa: ASYNC110 - polls a plain callable, there is no event to await
            await asyncio.sleep(0.001)

    await asyncio.wait_for(loop(), timeout)


def make(
    tmp_path: Path, factory: Callable[[], AudioSource], clock: Clock
) -> tuple[AudioService, Sink]:
    sink = Sink()
    svc = AudioService(
        factory,
        sink,
        WavRecorder(tmp_path),
        clock=clock,
        restart_delay_s=0.001,
        no_device_retry_s=0.001,
    )
    return svc, sink


async def test_emits_state_and_throttled_levels(tmp_path: Path):
    clock = Clock()
    src = ClockedSource("Колонки", clock, 20, 0.01, 480, 48000)
    svc, sink = make(tmp_path, lambda: src, clock)
    await svc.start()
    await until(lambda: src.done)
    await svc.stop()
    assert sink.states[0] == (True, "Колонки")
    assert 1 <= len(sink.levels) <= 3
    assert all(-30 < db < -10 for db in sink.levels)


async def test_restarts_on_device_lost(tmp_path: Path):
    clock = Clock()
    sources = iter(
        [
            FakeAudioSource("Колонки", [chunk(), DeviceLost()]),
            FakeAudioSource("Наушники", [chunk()]),
        ]
    )
    svc, sink = make(tmp_path, lambda: next(sources), clock)
    await svc.start()
    await until(lambda: len(sink.states) >= 2)
    assert sink.states == [(True, "Колонки"), (True, "Наушники")]
    assert sink.errors == []
    await svc.stop()


async def test_no_device_reports_and_retries(tmp_path: Path):
    clock = Clock()
    calls = []

    def factory() -> AudioSource:
        calls.append(1)
        if len(calls) == 1:
            raise NoDevice()
        return FakeAudioSource("Колонки", [chunk()])

    svc, sink = make(tmp_path, factory, clock)
    await svc.start()
    await until(lambda: bool(sink.states))
    assert sink.errors[0].code == "AUDIO_NO_DEVICE"
    assert sink.states[0] == (True, "Колонки")
    await svc.stop()


async def test_no_device_raised_while_iterating_also_retries(tmp_path: Path):
    clock = Clock()
    sources = iter(
        [
            FakeAudioSource("Колонки", [NoDevice()]),
            FakeAudioSource("Наушники", [chunk()]),
        ]
    )
    svc, sink = make(tmp_path, lambda: next(sources), clock)
    await svc.start()
    await until(lambda: (True, "Наушники") in sink.states)
    assert [e.code for e in sink.errors] == ["AUDIO_NO_DEVICE"]
    await svc.stop()


async def test_silence_without_chunks_reports_after_10s(tmp_path: Path):
    clock = Clock()
    svc, sink = make(tmp_path, lambda: FakeAudioSource("Колонки", []), clock)
    await svc.start()
    await until(lambda: bool(sink.states))
    while clock.t < 10.5:
        clock.advance(0.25)
        await svc.tick()
    silences = [e for e in sink.errors if e.code == "AUDIO_SILENCE"]
    assert len(silences) == 1
    assert silences[0].details == {"device": "Колонки", "seconds": 10}
    assert -120.0 in sink.levels
    await svc.stop()


async def test_silence_without_chunks_is_padded_in_recording(tmp_path: Path):
    clock = Clock()
    svc, sink = make(tmp_path, lambda: FakeAudioSource("Колонки", []), clock)
    await svc.start()
    await until(lambda: bool(sink.states))
    await svc.start_recording("t")
    for _ in range(8):
        clock.advance(0.25)
        await svc.tick()
    result = svc.stop_recording()
    assert abs(result.seconds - 2.0) <= 0.3
    assert result.path.exists()
    assert sink.rec_states[0] == (True, 0.0)
    assert sink.rec_states[-1][0] is False
    assert any(r and s >= 1.0 for r, s in sink.rec_states)
    await svc.stop()


async def test_recording_real_chunks_has_real_duration(tmp_path: Path):
    clock = Clock()
    src = ClockedSource("Колонки", clock, 10, 0.1, 4800, 48000)
    src.go.clear()
    svc, sink = make(tmp_path, lambda: src, clock)
    await svc.start()
    await until(lambda: bool(sink.states))
    await svc.start_recording(None)
    src.go.set()
    await until(lambda: src.done)
    result = svc.stop_recording()
    assert abs(result.seconds - 1.0) <= 0.1
    await svc.stop()


async def test_stop_reports_not_running(tmp_path: Path):
    clock = Clock()
    svc, sink = make(tmp_path, lambda: FakeAudioSource("Колонки", []), clock)
    await svc.start()
    await until(lambda: bool(sink.states))
    await svc.stop()
    assert sink.states[-1] == (False, None)


class LateNameSource(FakeAudioSource):
    """Like the real adapter used to be: name known only once chunks() runs."""

    def __init__(self) -> None:
        super().__init__("Наушники", [chunk()])
        self.device_name = None

    async def chunks(self) -> AsyncIterator[AudioChunk]:
        self.device_name = "Наушники"
        async for c in super().chunks():
            yield c


async def test_never_reports_running_without_device_name(tmp_path: Path):
    clock = Clock()
    svc, sink = make(tmp_path, lambda: LateNameSource(), clock)
    await svc.start()
    await until(lambda: bool(sink.states))
    assert sink.states == [(True, "Наушники")]
    await svc.stop()


async def test_no_device_emits_no_running_state(tmp_path: Path):
    clock = Clock()
    calls = []

    def factory() -> AudioSource:
        calls.append(1)
        if len(calls) < 3:
            raise NoDevice()
        return FakeAudioSource("Колонки", [chunk()])

    svc, sink = make(tmp_path, factory, clock)
    await svc.start()
    await until(lambda: bool(sink.states))
    assert [e.code for e in sink.errors] == ["AUDIO_NO_DEVICE"] * 2
    assert sink.states == [(True, "Колонки")]
    await svc.stop()


async def test_factory_crash_is_reported_and_retried(tmp_path: Path):
    clock = Clock()
    calls = []

    def factory() -> AudioSource:
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")
        return FakeAudioSource("Колонки", [chunk()])

    svc, sink = make(tmp_path, factory, clock)
    await svc.start()
    await until(lambda: bool(sink.states))
    assert sink.errors[0].code == "AUDIO_NO_DEVICE" and "boom" in sink.errors[0].debug
    await svc.stop()


async def test_record_start_starts_capture(tmp_path: Path):
    clock = Clock()
    svc, sink = make(tmp_path, lambda: FakeAudioSource("Колонки", []), clock)
    await svc.start_recording("t")
    await until(lambda: bool(sink.states))
    assert sink.states[0] == (True, "Колонки")
    assert sink.rec_states[0] == (True, 0.0)
    assert svc.recording
    await svc.stop()


async def test_record_start_failure_leaves_capture_off(tmp_path: Path):
    clock = Clock()
    blocker = tmp_path / "file"
    blocker.write_text("not a directory")
    sink = Sink()
    svc = AudioService(
        lambda: FakeAudioSource("Колонки", []), sink, WavRecorder(blocker), clock=clock
    )
    with pytest.raises(RecordError):
        await svc.start_recording("t")
    await asyncio.sleep(0.01)
    assert sink.states == []
    assert not svc.recording


async def test_audio_stop_saves_active_recording_first(tmp_path: Path):
    clock = Clock()
    svc, sink = make(tmp_path, lambda: FakeAudioSource("Колонки", []), clock)
    await svc.start_recording("t")
    await until(lambda: bool(sink.states))
    clock.advance(1.0)
    await svc.stop()
    assert len(sink.saved) == 1
    path, seconds = sink.saved[0]
    assert path.exists() and abs(seconds - 1.0) <= 0.3
    assert sink.log[-3:] == ["record_state:False", "record_saved", "state:False"]
    assert not svc.recording


async def test_stop_recording_emits_saved(tmp_path: Path):
    clock = Clock()
    svc, sink = make(tmp_path, lambda: FakeAudioSource("Колонки", []), clock)
    await svc.start_recording(None)
    result = svc.stop_recording()
    assert sink.saved == [(result.path, result.seconds)]
    assert sink.log[-2:] == ["record_state:False", "record_saved"]
    await svc.stop()


async def test_recording_keeps_time_while_capture_is_down(tmp_path: Path):
    """No device (capture restarting): the timer and the file keep wall-clock time."""
    clock = Clock()

    def factory() -> AudioSource:
        raise NoDevice()

    svc, sink = make(tmp_path, factory, clock)
    await svc.start_recording("t")
    for _ in range(8):
        clock.advance(0.25)
        await svc.tick()
    assert any(r and s >= 1.0 for r, s in sink.rec_states)
    result = svc.stop_recording()
    assert abs(result.seconds - 2.0) <= 0.3
    await svc.stop()


class FailingCloseRecorder(WavRecorder):
    def stop(self):
        super().stop()
        raise RecordError("disk full")


async def test_failed_finish_still_reports_not_recording(tmp_path: Path):
    clock = Clock()
    sink = Sink()
    svc = AudioService(
        lambda: FakeAudioSource("Колонки", []),
        sink,
        FailingCloseRecorder(tmp_path),
        clock=clock,
    )
    await svc.start_recording(None)
    with pytest.raises(RecordError):
        svc.stop_recording()
    assert sink.rec_states[-1][0] is False
    assert sink.saved == []
    await svc.stop()


async def test_no_device_drops_the_meter_to_floor_once(tmp_path: Path):
    clock = Clock()
    calls = []

    def factory() -> AudioSource:
        calls.append(1)
        if len(calls) == 1:
            return FakeAudioSource("Колонки", [chunk(), DeviceLost()])
        raise NoDevice()

    svc, sink = make(tmp_path, factory, clock)
    await svc.start()
    await until(lambda: len(sink.errors) >= 3)  # several no-device retries
    await svc.stop()
    assert sink.levels[0] > -120.0  # the last real level before the device went away
    assert sink.levels[1:] == [-120.0]


async def test_pcm_listener_gets_16k_mono(tmp_path: Path):
    clock = Clock()
    src = ClockedSource("Колонки", clock, 10, 0.1, 4800, 48000)  # 1 s, 48 kHz stereo
    svc, _ = make(tmp_path, lambda: src, clock)
    got: list[tuple[np.ndarray, float]] = []
    svc.add_pcm_listener(lambda pcm, now: got.append((pcm, now)))
    await svc.start()
    await until(lambda: src.done)
    await svc.stop()
    assert got and all(p.dtype == np.int16 and p.ndim == 1 for p, _ in got)
    total = sum(len(p) for p, _ in got)
    assert abs(total - 16000) <= 160  # duration matches within 10 ms
    assert got[-1][1] == clock.t  # arrival time of the chunk
    steady = [p for p, _ in got[1:-1]]  # skip filter warm-up and the flushed tail
    assert steady and all((np.abs(p.astype(int) - 3277) <= 2).all() for p in steady)


async def test_pcm_listener_without_recording(tmp_path: Path):
    clock = Clock()
    svc, _ = make(tmp_path, lambda: FakeAudioSource("Колонки", [chunk()] * 10), clock)
    got: list[np.ndarray] = []
    svc.add_pcm_listener(lambda pcm, now: got.append(pcm))
    await svc.start()
    await until(lambda: bool(got))
    assert not svc.recording
    await svc.stop()
    assert abs(sum(len(p) for p in got) - 1600) <= 160  # 100 ms of audio
    assert list(tmp_path.iterdir()) == []  # nothing written to disk  # noqa: ASYNC240 - tiny local check in a test


async def test_pcm_listener_and_recording_both_get_audio(tmp_path: Path):
    clock = Clock()
    src = ClockedSource("Колонки", clock, 10, 0.1, 4800, 48000)
    src.go.clear()
    svc, _ = make(tmp_path, lambda: src, clock)
    got: list[np.ndarray] = []
    svc.add_pcm_listener(lambda pcm, now: got.append(pcm))
    await svc.start_recording(None)
    src.go.set()
    await until(lambda: src.done)
    result = svc.stop_recording()
    assert abs(result.seconds - 1.0) <= 0.1
    await svc.stop()
    assert abs(sum(len(p) for p in got) - 16000) <= 160


async def test_failing_pcm_listener_does_not_stop_capture(tmp_path: Path):
    clock = Clock()
    src = ClockedSource("Колонки", clock, 5, 0.1, 4800, 48000)
    svc, sink = make(tmp_path, lambda: src, clock)
    good: list[np.ndarray] = []

    def bad(pcm: np.ndarray, now: float) -> None:
        raise RuntimeError("listener bug")

    svc.add_pcm_listener(bad)
    svc.add_pcm_listener(lambda pcm, now: good.append(pcm))
    await svc.start()
    await until(lambda: src.done)
    await svc.stop()
    assert len(good) >= 4
    assert sink.states[0] == (True, "Колонки")


class SlowlyClosing(FakeAudioSource):
    def __init__(self, name: str) -> None:
        super().__init__(name, [chunk()])
        self.closing = asyncio.Event()
        self.may_close = asyncio.Event()

    async def close(self) -> None:
        self.closing.set()
        await self.may_close.wait()
        await super().close()


async def test_start_while_the_old_capture_closes_waits_for_it(tmp_path: Path):
    """Two windows: one stops the capture, the other starts a recording."""
    first = SlowlyClosing("A")
    sources = iter([first, FakeAudioSource("B", [chunk()])])
    svc, sink = make(tmp_path, lambda: next(sources), Clock())
    await svc.start()
    await until(lambda: sink.states == [(True, "A")])
    stopping = asyncio.create_task(svc.stop())
    await first.closing.wait()
    recording = asyncio.create_task(svc.start_recording(None))
    await asyncio.sleep(0.01)
    assert (
        svc.recording
    )  # at once: the time until the sound is there is kept as silence
    assert sink.states == [(True, "A")]
    first.may_close.set()
    await asyncio.gather(stopping, recording)
    await until(lambda: len(sink.states) == 3)
    assert sink.states == [(True, "A"), (False, None), (True, "B")]
    assert svc.capturing
    await svc.stop()
    assert not svc.capturing


async def test_cancelled_stop_does_not_go_on(tmp_path: Path):
    """On exit the one who stops the capture may be cancelled while it closes."""
    source = SlowlyClosing("A")
    svc, sink = make(tmp_path, lambda: source, Clock())
    await svc.start()
    await until(lambda: sink.states == [(True, "A")])
    stopping = asyncio.create_task(svc.stop())
    await source.closing.wait()
    stopping.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(stopping, 2)
    await asyncio.wait_for(svc.stop(), 2)
    assert sink.states[-1] == (False, None)
