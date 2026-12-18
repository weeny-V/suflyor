import asyncio
import logging
import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pytest

from suflyor_engine.adapters.audio.base import AudioChunk, DeviceLost
from suflyor_engine.adapters.audio.fake import FakeAudioSource
from suflyor_engine.adapters.storage.keys import MemoryKeyStore
from suflyor_engine.adapters.stt.fake import FakeSttConnector, FakeSttStream
from suflyor_engine.core.audio_service import AudioService
from suflyor_engine.core.recorder import WavRecorder
from suflyor_engine.core.stt_types import (
    KeyStore,
    SttEndpoint,
    SttError,
    SttErrorKind,
    SttUpdate,
)
from suflyor_engine.core.transcript import Utterance
from suflyor_engine.core.transcript_service import (
    CLOSE_TIMEOUT_S,
    CONNECT_TIMEOUT_S,
    FINISH_TIMEOUT_S,
    HEALTHY_AFTER_S,
    SEND_TIMEOUT_S,
    TranscriptService,
)

KEY = "sk-test-123"
BYTES_PER_S = 32000  # 16 kHz mono int16
# The finish timeout runs on the event loop's monotonic clock, which ticks in ~15.6 ms
# steps on Windows, while perf_counter is precise: a full wait can measure a hair short.
TIMER_SLACK_S = 0.05


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def advance(self, dt: float) -> None:
        self.t += dt


@dataclass
class Sink:
    partials: list[tuple[str, str, str | None]] = field(default_factory=list)
    finals: list[Utterance] = field(default_factory=list)
    latencies: list[int] = field(default_factory=list)
    states: list[tuple[str, str, str | None, float | None]] = field(
        default_factory=list
    )
    errors: list[tuple[str, dict, str]] = field(default_factory=list)

    def partial(self, source, text, lang) -> None:
        self.partials.append((source, text, lang))

    def final(self, u: Utterance, latency_ms: int) -> None:
        self.finals.append(u)
        self.latencies.append(latency_ms)

    def stt_state(self, source, state, provider, retry_in_s) -> None:
        self.states.append((source, state, provider, retry_in_s))

    def error(self, code, details, debug) -> None:
        self.errors.append((code, details, debug))

    @property
    def state_names(self) -> list[str]:
        return [s[1] for s in self.states]


@dataclass
class Rig:
    svc: TranscriptService
    sink: Sink
    conn: FakeSttConnector
    clock: Clock
    delays: list[float]


def make(
    conn: FakeSttConnector | None = None,
    *,
    key: str | None = KEY,
    keys: KeyStore | None = None,
    sink: Sink | None = None,
    sleep_forever: bool = False,
    clock: Clock | None = None,
    connect_timeout_s: float = CONNECT_TIMEOUT_S,
    send_timeout_s: float = SEND_TIMEOUT_S,
) -> Rig:
    clock = clock or Clock()
    conn = conn or FakeSttConnector()
    if keys is None:
        keys = MemoryKeyStore()
        if key:
            keys.set("soniox", key)
    sink = sink or Sink()
    delays: list[float] = []

    async def sleep(d: float) -> None:  # the backoff wait runs on the fake clock
        delays.append(d)
        clock.advance(d)
        if sleep_forever:
            await asyncio.Event().wait()
        await asyncio.sleep(0)

    svc = TranscriptService(
        "them",
        lambda provider: conn,
        keys,
        lambda: "soniox",
        sink,
        clock=clock,
        sleep=sleep,
        connect_timeout_s=connect_timeout_s,
        send_timeout_s=send_timeout_s,
    )
    return Rig(svc, sink, conn, clock, delays)


async def settle(steps: int = 20) -> None:
    """Let pending tasks run without waiting on real time."""
    for _ in range(steps):
        await asyncio.sleep(0)


def pcm(seconds: float, value: int = 0) -> np.ndarray:
    return np.full(round(seconds * 16000), value, np.int16)


async def until(cond: Callable[[], bool], timeout: float = 2.0) -> None:  # noqa: ASYNC109 - test helper, the value feeds wait_for
    async def loop() -> None:
        while not cond():  # noqa: ASYNC110 - polls a plain callable, there is no event to await
            await asyncio.sleep(0.001)

    await asyncio.wait_for(loop(), timeout)


async def live(rig: Rig, n: int = 1) -> FakeSttStream:
    await until(lambda: rig.sink.state_names.count("live") >= n)
    return rig.conn.streams[-1]


async def test_no_key_reports_stt_no_key():
    rig = make(key=None)
    await rig.svc.start()
    assert [(c, d) for c, d, _ in rig.sink.errors] == [
        ("STT_NO_KEY", {"provider": "soniox"})
    ]
    assert rig.sink.states == [("them", "off", None, None)]
    await settle()
    assert rig.conn.connects == 0


class BrokenKeyStore(MemoryKeyStore):
    def get(self, provider: str) -> str | None:
        raise OSError("credential manager unavailable")


async def test_key_store_failure_reports_failed_and_stays_off():
    rig = make(keys=BrokenKeyStore())
    await rig.svc.start()
    assert [c for c, _, _ in rig.sink.errors] == ["STT_FAILED"]
    assert rig.sink.states == [("them", "off", None, None)]
    assert rig.conn.connects == 0


async def test_connect_timeout_is_a_network_error():
    conn = FakeSttConnector()
    conn.gate = asyncio.Event()  # the provider never answers the handshake
    rig = make(conn, connect_timeout_s=0.05)  # above the ~16 ms Windows timer tick
    await rig.svc.start()
    await until(lambda: "reconnecting" in rig.sink.state_names)
    assert [c for c, _, _ in rig.sink.errors] == ["STT_NETWORK"]
    conn.gate.set()
    await live(rig)
    assert len(rig.conn.open_streams) == 1  # the abandoned attempt left nothing open
    await rig.svc.stop()


async def test_stuck_send_is_a_network_error():
    stuck = FakeSttStream(hang_send=True)
    rig = make(FakeSttConnector([stuck]), send_timeout_s=0.01)
    await rig.svc.start()
    await live(rig)
    rig.svc.feed(pcm(0.1), rig.clock.t)
    await live(rig, 2)
    assert [c for c, _, _ in rig.sink.errors] == ["STT_NETWORK"]
    assert stuck.closed
    await rig.svc.stop()


async def test_start_connects_with_key_then_live():
    rig = make()
    await rig.svc.start()
    await live(rig)
    assert rig.conn.keys == [KEY]
    assert rig.sink.states == [
        ("them", "connecting", "soniox", None),
        ("them", "live", "soniox", None),
    ]
    await rig.svc.stop()
    assert rig.sink.states[-1] == ("them", "off", None, None)


async def test_buffers_audio_while_connecting():
    conn = FakeSttConnector()
    conn.gate = asyncio.Event()
    rig = make(conn)
    await rig.svc.start()
    rig.clock.advance(1.0)
    first = pcm(1.0, 7)
    rig.svc.feed(first, rig.clock.t)
    await settle()
    assert rig.conn.streams == []  # still connecting
    conn.gate.set()
    stream = await live(rig)
    await until(lambda: len(stream.sent) >= BYTES_PER_S)
    assert bytes(stream.sent[:BYTES_PER_S]) == first.tobytes()
    await rig.svc.stop()


async def test_connect_buffer_keeps_last_5s():
    conn = FakeSttConnector()
    conn.gate = asyncio.Event()
    rig = make(conn)
    await rig.svc.start()
    for i in range(7):  # 7 s of audio while the stream is still opening
        rig.clock.advance(1.0)
        rig.svc.feed(pcm(1.0, i + 1), rig.clock.t)
    conn.gate.set()
    stream = await live(rig)
    await until(lambda: len(stream.sent) >= 5 * BYTES_PER_S)
    await settle()
    assert len(stream.sent) == 5 * BYTES_PER_S
    samples = np.frombuffer(bytes(stream.sent), np.int16)
    assert samples[0] == 3 and samples[-1] == 7  # the oldest 2 s were dropped
    await rig.svc.stop()


async def test_pads_silence_when_no_audio():
    rig = make()
    await rig.svc.start()
    stream = await live(rig)
    for _ in range(120):  # 30 s of ticks, WASAPI sends no frames at all
        rig.clock.advance(0.25)
        await rig.svc.tick(rig.clock.t)
        await asyncio.sleep(0)
    await until(lambda: len(stream.sent) >= 29.7 * BYTES_PER_S)
    assert abs(len(stream.sent) - 30 * BYTES_PER_S) <= 0.3 * BYTES_PER_S
    assert not any(stream.sent)  # silence
    assert rig.conn.connects == 1 and not stream.closed
    await rig.svc.stop()


async def test_feed_fills_gap_before_late_audio_with_silence():
    rig = make()
    await rig.svc.start()
    stream = await live(rig)
    rig.clock.advance(2.0)  # 1 s gap, then a 1 s chunk that ends now
    rig.svc.feed(pcm(1.0, 5), rig.clock.t)
    await until(lambda: len(stream.sent) >= 2 * BYTES_PER_S)
    samples = np.frombuffer(bytes(stream.sent), np.int16)
    assert len(samples) == 32000
    assert not samples[:16000].any() and (samples[16000:] == 5).all()
    await rig.svc.stop()


async def test_reconnects_with_backoff():
    conn = FakeSttConnector([SttError("network"), SttError("network")])
    rig = make(conn)
    await rig.svc.start()
    await live(rig)
    assert rig.delays == [1.0, 2.0]
    assert rig.sink.states == [
        ("them", "connecting", "soniox", None),
        ("them", "reconnecting", "soniox", 1.0),
        ("them", "reconnecting", "soniox", 2.0),
        ("them", "live", "soniox", None),
    ]
    assert [(c, d) for c, d, _ in rig.sink.errors] == [
        ("STT_NETWORK", {"provider": "soniox"})
    ]  # once per failure streak, not per retry
    assert rig.conn.connects == 3
    await rig.svc.stop()


async def test_backoff_grows_to_10s_and_resets_after_a_healthy_stream():
    e = SttError("network")
    # the provider answered once, so the stream was healthy before it died
    dies = FakeSttStream([SttUpdate("", "э", "ru", 100), SttError("rate_limit")])
    conn = FakeSttConnector([e, e, e, e, e, dies, e])
    rig = make(conn)
    await rig.svc.start()
    await live(rig, 2)
    assert rig.delays == [1.0, 2.0, 5.0, 10.0, 10.0, 1.0, 2.0]
    assert [c for c, _, _ in rig.sink.errors] == ["STT_NETWORK", "STT_RATE_LIMIT"]
    assert dies.closed
    await rig.svc.stop()


async def test_streams_failing_right_after_opening_keep_backing_off():
    # the socket opens, then the provider rejects it before sending anything
    rejecting = [FakeSttStream([SttError("rate_limit")]) for _ in range(4)]
    rig = make(FakeSttConnector(rejecting))
    await rig.svc.start()
    await live(rig, 5)
    assert rig.delays == [1.0, 2.0, 5.0, 10.0]
    assert [c for c, _, _ in rig.sink.errors] == ["STT_RATE_LIMIT"]  # one streak
    assert all(s.closed for s in rejecting)
    await rig.svc.stop()


async def test_unexpected_exception_is_failed_and_retried():
    conn = FakeSttConnector([RuntimeError("boom")])
    rig = make(conn)
    await rig.svc.start()
    await live(rig)
    assert [c for c, _, _ in rig.sink.errors] == ["STT_FAILED"]
    assert rig.delays == [1.0]
    await rig.svc.stop()


async def test_stream_ending_on_its_own_reconnects():
    first = FakeSttStream()
    rig = make(FakeSttConnector([first]))
    await rig.svc.start()
    await live(rig)
    first.end()
    await live(rig, 2)
    assert rig.conn.connects == 2 and first.closed
    await rig.svc.stop()


async def test_reconnect_keeps_transcribing_with_session_times():
    rig = make()
    await rig.svc.start()
    s1 = await live(rig)
    rig.clock.advance(2.0)
    rig.svc.feed(pcm(2.0, 1), rig.clock.t)
    await until(lambda: len(s1.sent) >= 2 * BYTES_PER_S)
    s1.push(SttUpdate("Раз ", "", "ru", 1500))
    s1.push(SttEndpoint())
    await until(lambda: len(rig.sink.finals) == 1)
    s1.push(SttUpdate("", "два", "ru", 1900))  # a tail that never became final
    await until(lambda: len(rig.sink.partials) >= 1)
    s1.fail(SttError("network"))
    s2 = await live(rig, 2)  # reconnect wait moved the clock to 3 s
    assert rig.sink.finals[1].text == "два"  # the lost stream's tail is not dropped
    rig.clock.advance(1.0)
    rig.svc.feed(pcm(1.0, 2), rig.clock.t)
    await until(lambda: len(s2.sent) >= 2 * BYTES_PER_S)
    s2.push(SttUpdate("Три", "", "ru", 1800, 1500))  # stream time restarts at 0
    s2.push(SttEndpoint())
    await until(lambda: len(rig.sink.finals) == 3)
    u1, _, u3 = rig.sink.finals
    assert (u1.id, u1.end_ms) == (1, 1500)
    assert (u3.id, u3.text, u3.end_ms) == (3, "Три", 2000 + 1800)
    assert u3.start_ms == 2000 + 1500  # the provider's start, offset like end_ms
    assert u3.start_ms >= u1.end_ms
    await rig.svc.stop()


@pytest.mark.parametrize(
    "where, kind, code",
    [("connect", "bad_key", "STT_BAD_KEY"), ("stream", "no_balance", "STT_NO_BALANCE")],
)
async def test_no_retry_on_bad_key(where: str, kind: SttErrorKind, code: str):
    err = SttError(kind)
    outcome = err if where == "connect" else FakeSttStream([err])
    rig = make(FakeSttConnector([outcome]))
    await rig.svc.start()
    await until(lambda: "stopped" in rig.sink.state_names)
    await settle()
    assert [(c, d) for c, d, _ in rig.sink.errors] == [(code, {"provider": "soniox"})]
    assert rig.sink.states[-1] == ("them", "stopped", "soniox", None)
    assert rig.conn.connects == 1 and rig.delays == []
    assert rig.conn.open_streams == []
    await rig.svc.stop()
    assert rig.sink.states[-1] == ("them", "off", None, None)


class CrashingSink(Sink):
    """A sink with a bug: the first `live` state raises; `error` may raise too."""

    def __init__(self, error_raises: bool = False) -> None:
        super().__init__()
        self.error_raises = error_raises
        self.crashed = False
        self.error_calls = 0

    def stt_state(self, source, state, provider, retry_in_s) -> None:
        super().stt_state(source, state, provider, retry_in_s)
        if state == "live" and not self.crashed:
            self.crashed = True
            raise RuntimeError("sink bug")

    def error(self, code, details, debug) -> None:
        self.error_calls += 1
        super().error(code, details, debug)
        if self.error_raises:
            raise RuntimeError("sink bug in error")


async def test_crash_in_run_loop_reports_failed_and_stops(
    caplog: pytest.LogCaptureFixture,
):
    rig = make(sink=CrashingSink())
    await rig.svc.start()
    await until(lambda: rig.svc.state == "stopped")
    await settle()
    assert [(c, d) for c, d, _ in rig.sink.errors] == [
        ("STT_FAILED", {"provider": "soniox"})
    ]
    assert rig.sink.states[-1] == ("them", "stopped", "soniox", None)
    assert rig.conn.connects == 1 and rig.conn.open_streams == []
    assert "stt soniox service crashed" in caplog.text
    await rig.svc.stop()
    assert rig.sink.states[-1] == ("them", "off", None, None)


async def test_start_logs_a_crashed_task_before_replacing_it(
    caplog: pytest.LogCaptureFixture,
):
    sink = CrashingSink(error_raises=True)  # even the crash report fails
    rig = make(sink=sink)
    await rig.svc.start()
    await until(lambda: sink.error_calls == 1)
    await settle()
    caplog.clear()
    sink.error_raises = False
    await rig.svc.start()
    assert "stt task failed" in caplog.text and "sink bug in error" in caplog.text
    await live(rig, 2)  # the first "live" was the one that crashed
    assert rig.conn.connects == 2 and len(rig.conn.open_streams) == 1
    await rig.svc.stop()


async def test_start_after_stopped_opens_new_stream():
    rig = make(FakeSttConnector([SttError("bad_key")]))
    await rig.svc.start()
    await until(lambda: rig.svc.state == "stopped")
    await rig.svc.start()  # e.g. after the user saved a new key
    await live(rig)
    assert rig.conn.connects == 2 and len(rig.conn.open_streams) == 1
    await rig.svc.stop()


def chunk(frames: int, rate: int, channels: int) -> AudioChunk:
    return AudioChunk(np.full((frames, channels), 0.1, np.float32), rate)


class Silent:
    def level(self, db: float) -> None: ...
    def state(self, running: bool, device: str | None) -> None: ...
    def record_state(self, recording: bool, seconds: float) -> None: ...
    def record_saved(self, path: Path, seconds: float) -> None: ...
    def error(self, code: str, details: dict, debug: str) -> None: ...


async def test_device_switch_keeps_stream(tmp_path: Path):
    clock = Clock()
    rig = make(clock=clock)
    sources = iter(
        [
            FakeAudioSource("Колонки", [*[chunk(4800, 48000, 2)] * 5, DeviceLost()]),
            FakeAudioSource("Наушники", [chunk(4410, 44100, 1)] * 5),
        ]
    )
    audio = AudioService(
        lambda: next(sources),
        Silent(),
        WavRecorder(tmp_path),
        clock=clock,
        restart_delay_s=0.001,
    )
    audio.add_pcm_listener(rig.svc.feed)
    await rig.svc.start()
    stream = await live(rig)
    await audio.start()
    await until(lambda: len(stream.sent) >= 0.95 * BYTES_PER_S)
    await audio.stop()
    assert rig.conn.connects == 1 and rig.conn.streams == [stream]
    assert not stream.closed
    assert abs(len(stream.sent) - BYTES_PER_S) <= 0.05 * BYTES_PER_S
    await rig.svc.stop()


async def test_restart_does_not_duplicate_stream():
    rig = make()
    await rig.svc.start()
    await live(rig)
    await rig.svc.start()  # already running: no second stream
    await rig.svc.stop()
    await rig.svc.start()
    await live(rig, 2)
    assert len(rig.conn.open_streams) == 1 and rig.conn.connects == 2
    # «Стоп» and «Слушать» racing each other
    await asyncio.gather(rig.svc.stop(), rig.svc.start(), rig.svc.start())
    await live(rig, 3)
    await settle()
    assert len(rig.conn.open_streams) == 1 and rig.conn.connects == 3
    await rig.svc.stop()
    assert rig.conn.open_streams == []


async def test_close_is_bounded():
    rig = make(FakeSttConnector(answer_finish=False))  # never answers finish
    await rig.svc.start()
    stream = await live(rig)
    stream.push(SttUpdate("Слово ", "незакон", "ru", 700))
    await until(lambda: len(rig.sink.partials) == 1)
    t = time.perf_counter()
    await rig.svc.stop()
    assert time.perf_counter() - t <= 2.0
    assert FINISH_TIMEOUT_S + CLOSE_TIMEOUT_S < 2.0
    assert stream.finished and stream.closed
    assert [u.text for u in rig.sink.finals] == ["Слово незакон"]
    assert rig.sink.states[-1] == ("them", "off", None, None)


async def test_shorter_stop_cuts_a_finish_in_progress():
    """Exit right after «Стоп»: the exit's shorter limit also bounds the stop that
    is already waiting for a provider that never answers."""
    rig = make(FakeSttConnector(answer_finish=False))
    await rig.svc.start()
    stream = await live(rig)
    first = asyncio.create_task(rig.svc.stop())  # default finish timeout
    await until(lambda: stream.finished)
    t = time.perf_counter()
    await rig.svc.stop(finish_timeout_s=0.2)
    assert time.perf_counter() - t < FINISH_TIMEOUT_S / 2
    assert first.done() and stream.closed
    assert rig.sink.states[-1] == ("them", "off", None, None)
    # the next session gets the full finish timeout again
    await rig.svc.start()
    stream = await live(rig, 2)
    t = time.perf_counter()
    await rig.svc.stop()
    assert time.perf_counter() - t >= FINISH_TIMEOUT_S - TIMER_SLACK_S


async def test_stop_gets_last_words_after_finish():
    stream = FakeSttStream(on_finish=[SttUpdate("до конца", "", "ru", 900)])
    rig = make(FakeSttConnector([stream]))
    await rig.svc.start()
    await live(rig)
    rig.clock.advance(0.5)
    rig.svc.feed(pcm(0.5, 3), rig.clock.t)
    await rig.svc.stop()
    assert len(stream.sent) == BYTES_PER_S // 2  # buffered audio is sent before finish
    assert [u.text for u in rig.sink.finals] == ["до конца"]
    assert stream.closed


async def test_stop_during_reconnect_wait_is_prompt():
    rig = make(FakeSttConnector([SttError("network")]), sleep_forever=True)
    await rig.svc.start()
    await until(lambda: rig.delays == [1.0])  # now inside the backoff wait
    t = time.perf_counter()
    await rig.svc.stop()
    assert time.perf_counter() - t < 0.3
    await settle()  # the cancelled wait must not reconnect later
    assert rig.conn.connects == 1
    assert rig.sink.states[-1] == ("them", "off", None, None)


async def test_stop_while_connecting_is_prompt():
    conn = FakeSttConnector()
    conn.gate = asyncio.Event()  # the connection never opens
    rig = make(conn)
    await rig.svc.start()
    await settle()
    t = time.perf_counter()
    await rig.svc.stop()
    assert time.perf_counter() - t < 0.3
    assert rig.conn.streams == []
    assert rig.sink.states[-1] == ("them", "off", None, None)


async def test_stop_racing_a_just_opened_connection_leaks_no_stream():
    rig = make()
    await rig.svc.start()
    await asyncio.sleep(0)  # the run task asks for a connection
    await asyncio.sleep(0)  # the connection opens; the run task has not resumed yet
    await rig.svc.stop()
    assert "live" not in rig.sink.state_names
    assert rig.conn.streams and rig.conn.open_streams == []


async def test_log_has_no_transcript_text(caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.DEBUG)
    rig = make()
    await rig.svc.start()
    stream = await live(rig)
    rig.clock.advance(1.5)
    stream.push(SttUpdate("секретный ", "текст", "ru", 600))
    stream.push(SttUpdate("текст", "", "ru", 1000))
    stream.push(SttEndpoint())
    await until(lambda: len(rig.sink.finals) == 1)
    await rig.svc.stop()
    assert "stt utterance id=1 lang=ru latency_ms=500" in caplog.text
    assert "секретный" not in caplog.text and "текст" not in caplog.text


async def test_key_never_in_debug_or_log(caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.DEBUG)
    conn = FakeSttConnector(
        [SttError("network", f"refused key={KEY}"), RuntimeError("boom")]
    )
    rig = make(conn)
    await rig.svc.start()
    await live(rig)
    await rig.svc.stop()
    assert rig.sink.errors and all(KEY not in d for _, _, d in rig.sink.errors)
    assert KEY not in caplog.text


async def test_partials_are_throttled_to_10_per_second():
    rig = make()
    await rig.svc.start()
    stream = await live(rig)
    for word in ["а", "а б", "а б в", "а б в г"]:
        stream.push(SttUpdate("", word, "ru", None))
    await until(lambda: len(rig.sink.partials) >= 1)
    await settle()
    assert [t for _, t, _ in rig.sink.partials] == ["а"]
    rig.clock.advance(0.1)
    await rig.svc.tick(rig.clock.t)
    assert [t for _, t, _ in rig.sink.partials] == ["а", "а б в г"]
    await rig.svc.stop()


async def test_history_keeps_last_20():
    rig = make()
    await rig.svc.start()
    stream = await live(rig)
    for i in range(25):
        stream.push(SttUpdate(f"реплика {i}", "", "ru", i * 100))
        stream.push(SttEndpoint())
    await until(lambda: len(rig.sink.finals) == 25)
    assert [u.id for u in rig.svc.history] == list(range(6, 26))
    await rig.svc.stop()


# --- the speech timeline follows the wall clock -----------------------


async def run_cycles(rig: Rig, cycles: int, pattern: str) -> None:
    """Cycles of 2 s: 1 s of audio in 100 ms frames, then 1 s without frames, ticks every
    0.25 s. Pattern "late": all frames come 250 ms late (the clock must not lose them).
    Pattern "burst": the source stalls for 0.45 s and delivers the missed frames in a
    burst, after a tick has padded silence for them (the clock must not count them twice)."""
    for _ in range(cycles):
        t = round(rig.clock.t * 1000)
        if pattern == "late":
            due = [100 * (k + 1) + 250 for k in range(10)]
        else:
            due = [100, 200, 300] + [750] * 4 + [800, 900, 1000]
        for step in range(1, 41):  # 50 ms steps
            rig.clock.t = (t + step * 50) / 1000
            while due and due[0] <= step * 50:
                due.pop(0)
                rig.svc.feed(pcm(0.1, 3), rig.clock.t)
            if step % 5 == 0:
                await rig.svc.tick(rig.clock.t)
            await asyncio.sleep(0)
        await settle()


async def steady(rig: Rig, seconds: float, jitter_ms: Callable[[], int] | None = None):
    """Frames of 100 ms that arrive on time (or `jitter_ms` late, never out of order),
    ticks every 0.25 s; the clock moves in 10 ms steps."""
    start = round(rig.clock.t * 1000)
    end = start + round(seconds * 1000)
    arrivals = []  # (arrival ms, frame)
    k = 1
    last = start
    while start + k * 100 <= end:
        last = max(last, start + k * 100 + (jitter_ms() if jitter_ms else 0))
        arrivals.append(last)
        k += 1
    i = 0
    for ms in range(start + 10, end + 1, 10):
        rig.clock.t = ms / 1000
        while i < len(arrivals) and arrivals[i] <= ms:
            rig.svc.feed(pcm(0.1, 3), rig.clock.t)
            i += 1
        if ms % 250 == 0:
            await rig.svc.tick(rig.clock.t)
        if ms % 1000 == 0:
            await asyncio.sleep(0)
    await settle()


async def stall(rig: Rig, seconds: float) -> None:
    """The source delivers nothing for `seconds` (ticks go on), then all the frames it
    held back at once."""
    for _ in range(round(seconds / 0.25)):
        rig.clock.advance(0.25)
        await rig.svc.tick(rig.clock.t)
        await asyncio.sleep(0)
    for _ in range(round(seconds / 0.1)):
        rig.svc.feed(pcm(0.1, 3), rig.clock.t)
    await settle()


async def final_latency(rig: Rig, stream: FakeSttStream) -> int:
    """The last audio is in; the provider recognises it 0.4 s later."""
    await until(lambda: len(stream.sent) > 0)
    await settle()
    # the provider's clock at the end of speech
    spoken_ms = round(len(stream.sent) / 32)
    rig.clock.advance(0.4)
    stream.push(SttUpdate("Раз", "", "ru", spoken_ms))
    stream.push(SttEndpoint())
    await until(lambda: len(rig.sink.finals) >= 1)
    return rig.sink.latencies[-1]


async def test_timeline_does_not_drift_after_many_silences():
    # late frames: the stream's samples must keep pace with the wall clock. (After a
    # burst the stream holds more samples than the wall has seconds; that is made up by
    # the offset, which the latency tests below check.)
    rig = make()
    await rig.svc.start()
    stream = await live(rig)
    await run_cycles(rig, 100, "late")
    await settle()
    assert abs(len(stream.sent) / BYTES_PER_S - rig.clock.t) <= 0.35
    await rig.svc.stop()


@pytest.mark.parametrize("pattern", ["late", "burst"])
async def test_latency_is_not_understated_after_silences(pattern: str):
    rig = make()
    await rig.svc.start()
    stream = await live(rig)
    await run_cycles(rig, 50, pattern)
    rig.clock.advance(0.1)
    rig.svc.feed(pcm(0.1, 3), rig.clock.t)  # the last words of the utterance
    assert 250 <= await final_latency(rig, stream) <= 750
    await rig.svc.stop()


@pytest.mark.parametrize("stall_s", [1.0, 2.0])
async def test_stall_does_not_leave_the_clock_ahead(stall_s: float):
    rig = make()
    await rig.svc.start()
    stream = await live(rig)
    await steady(rig, 5.0)
    await stall(rig, stall_s)
    await steady(rig, 300.0)  # minutes of ordinary frames behind it
    assert 250 <= await final_latency(rig, stream) <= 750
    await rig.svc.stop()


async def test_frame_jitter_keeps_the_latency_right():
    rig = make()
    await rig.svc.start()
    stream = await live(rig)
    rng = random.Random(7)
    await steady(rig, 300.0, jitter_ms=lambda: rng.randrange(0, 90))
    assert 250 <= await final_latency(rig, stream) <= 750
    await rig.svc.stop()


async def test_stall_while_reconnecting_keeps_the_latency_right():
    conn = FakeSttConnector()
    rig = make(conn)
    await rig.svc.start()
    first = await live(rig)
    await steady(rig, 5.0)
    conn.gate = asyncio.Event()  # the next connection hangs in the handshake
    first.fail(SttError("network"))
    await until(lambda: "reconnecting" in rig.sink.state_names)
    await steady(rig, 2.0)
    await stall(rig, 2.0)
    await steady(rig, 4.0)
    conn.gate.set()
    second = await live(rig, 2)
    await steady(rig, 60.0)
    assert 250 <= await final_latency(rig, second) <= 750
    await rig.svc.stop()


async def test_no_utterance_starts_before_the_session():
    rig = make()
    await rig.svc.start()
    stream = await live(rig)
    rig.clock.advance(0.05)
    rig.svc.feed(pcm(0.1, 3), rig.clock.t)  # captured partly before listening began
    await settle()
    stream.push(SttUpdate("Раз", "", "ru", 100, 0))
    stream.push(SttEndpoint())
    await until(lambda: len(rig.sink.finals) == 1)
    assert rig.sink.finals[0].start_ms >= 0 and rig.sink.finals[0].end_ms >= 0
    await rig.svc.stop()


class SlowSendStream(FakeSttStream):
    """Holds every send until `release` is set: the audio piles up in the buffer."""

    def __init__(self) -> None:
        super().__init__()
        self.release = asyncio.Event()

    async def send(self, pcm: bytes) -> None:
        await self.release.wait()
        await super().send(pcm)


async def test_trimmed_audio_shifts_offset():
    slow = SlowSendStream()
    rig = make(FakeSttConnector([slow]))
    await rig.svc.start()
    await live(rig)
    # 7 s of audio: the first second is in flight, the buffer keeps 5 s
    for _ in range(7):
        rig.clock.advance(1.0)
        rig.svc.feed(pcm(1.0, 3), rig.clock.t)
        await settle()
    slow.release.set()
    # 1 s of the 7 never got there
    await until(lambda: len(slow.sent) == 6 * BYTES_PER_S)
    # stream second 3 is session second 4: the dropped second sits after the first one
    slow.push(SttUpdate("Раз", "", "ru", 3000))
    slow.push(SttEndpoint())
    await until(lambda: len(rig.sink.finals) == 1)
    assert rig.sink.finals[0].end_ms == 4000
    await rig.svc.stop()


async def test_quiet_stream_counts_as_healthy():
    e = SttError("network")
    quiet = FakeSttStream()  # connected, heard nothing, no event for a long call
    rig = make(FakeSttConnector([e, e, quiet, e]))
    await rig.svc.start()
    await live(rig)
    rig.clock.advance(HEALTHY_AFTER_S)
    quiet.fail(SttError("network"))
    await live(rig, 2)
    assert rig.delays == [1.0, 2.0, 1.0, 2.0]
    await rig.svc.stop()


async def test_stream_dying_before_the_healthy_time_keeps_backing_off():
    e = SttError("network")
    young = FakeSttStream()
    rig = make(FakeSttConnector([e, e, young, e]))
    await rig.svc.start()
    await live(rig)
    rig.clock.advance(HEALTHY_AFTER_S - 1)
    young.fail(SttError("network"))
    await live(rig, 2)
    assert rig.delays == [1.0, 2.0, 5.0, 10.0]
    await rig.svc.stop()


async def test_final_carries_latency():
    rig = make()
    await rig.svc.start()
    stream = await live(rig)
    rig.clock.advance(1.4)
    stream.push(SttUpdate("Раз", "", "ru", 1000))
    stream.push(SttEndpoint())
    await until(lambda: len(rig.sink.finals) == 1)
    assert rig.sink.latencies == [400]  # 1.4 s on the wall clock, speech ended at 1.0 s
    await rig.svc.stop()


async def test_clear_history_forgets_past_utterances():
    rig = make()
    await rig.svc.start()
    stream = await live(rig)
    stream.push(SttUpdate("Раз", "", "ru", 500))
    stream.push(SttEndpoint())
    await until(lambda: len(rig.svc.history) == 1)
    rig.svc.clear_history()
    assert rig.svc.history == []
    await rig.svc.stop()
