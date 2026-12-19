import asyncio
import base64
import io
import json
import os
import socket
import subprocess
import sys
import time
import wave
from pathlib import Path

import numpy as np
import pytest
from server.harness import frozen_client, make_backlog
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from suflyor_engine.__main__ import run, watch_stdin
from suflyor_engine.adapters.audio.base import AudioChunk
from suflyor_engine.adapters.audio.fake import FakeAudioSource
from suflyor_engine.adapters.llm.fake import FakeLlm
from suflyor_engine.adapters.storage.keys import MemoryKeyStore
from suflyor_engine.adapters.storage.profiles import ProfileStore
from suflyor_engine.adapters.storage.settings import SettingsStore
from suflyor_engine.adapters.stt.fake import FakeSttConnector


def _watch(text: str) -> tuple[int, io.StringIO]:
    stream = io.StringIO(text)
    calls: list[None] = []
    watch_stdin(stream, lambda: calls.append(None))
    return len(calls), stream


def test_watch_stdin_shutdown_line_triggers_once_and_stops_reading() -> None:
    calls, stream = _watch("hello\nSHUTDOWN\nafter\n")
    assert calls == 1
    assert stream.read() == "after\n"


def test_watch_stdin_accepts_crlf() -> None:
    calls, stream = _watch("SHUTDOWN\r\nafter\r\n")
    assert calls == 1
    assert stream.read() == "after\r\n"


def test_watch_stdin_eof_triggers_shutdown() -> None:
    calls, _ = _watch("noise\nmore noise\n")
    assert calls == 1


def test_watch_stdin_empty_stream_triggers_shutdown() -> None:
    calls, _ = _watch("")
    assert calls == 1


def test_watch_stdin_read_error_triggers_shutdown() -> None:
    stream = io.StringIO("x\n")
    stream.close()
    calls: list[None] = []
    watch_stdin(stream, lambda: calls.append(None))
    assert len(calls) == 1


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start_engine(
    tmp_path: Path, port: int | None = None, modules: Path | None = None
) -> subprocess.Popen[str]:
    """`modules`: a folder whose modules are imported instead of the installed ones."""
    env = {**os.environ, "APPDATA": str(tmp_path)}
    if modules is not None:
        env["PYTHONPATH"] = str(modules)
    proc = subprocess.Popen(
        [sys.executable, "-m", "suflyor_engine", "--port", str(port or _free_port())]
        + ["--token", "t"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env=env,
    )
    assert proc.stdout is not None
    assert proc.stdout.readline().strip() == "READY"
    return proc


@pytest.mark.parametrize("how", ["shutdown_line", "eof"])
def test_engine_exits_gracefully_on_stdin_signal(tmp_path: Path, how: str) -> None:
    proc = _start_engine(tmp_path)
    assert proc.stdin is not None
    try:
        if how == "shutdown_line":
            proc.stdin.write("SHUTDOWN\n")
            proc.stdin.flush()
        else:
            proc.stdin.close()
        assert proc.wait(timeout=15) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    log = (tmp_path / "Suflyor" / "logs" / "engine.log").read_text("utf-8")
    assert "shutdown requested" in log


def _stuck_module(folder: Path, name: str) -> Path:
    """A module that does not finish importing while the test runs. Its file
    `<name>.started` appears as soon as it has begun."""
    folder.mkdir()
    started = folder / f"{name}.started"
    (folder / f"{name}.py").write_text(
        f"import time\nopen({str(started)!r}, 'w').close()\ntime.sleep(60)\n",
        encoding="utf-8",
    )
    return started


async def _seconds_to_exit(proc: subprocess.Popen[str]) -> float:
    assert proc.stdin is not None
    started = time.monotonic()
    proc.stdin.write("SHUTDOWN\n")
    proc.stdin.flush()
    assert await asyncio.to_thread(proc.wait, 15) == 0
    return time.monotonic() - started


async def test_ready_does_not_wait_for_sdk(tmp_path: Path):
    """READY comes while the SDK is still being imported; the engine serves, and exits
    in time although the thread that imports cannot be stopped."""
    importing = _stuck_module(tmp_path / "modules", "anthropic")
    port = _free_port()
    proc = await asyncio.to_thread(_start_engine, tmp_path, port, tmp_path / "modules")
    try:
        async with await _connect(port) as ws:
            await _next(ws, "answer.history")  # the whole snapshot
            await asyncio.wait_for(_until(importing.exists), 5)
            await ws.send('{"type":"ping"}')
            await _next(ws, "pong")
            assert await _seconds_to_exit(proc) < 2.0
    finally:
        proc.kill()
        proc.wait()
    log = (tmp_path / "Suflyor" / "logs" / "engine.log").read_text("utf-8")
    assert "engine stopped" in log  # it was not cut short


async def test_exit_does_not_wait_for_a_file_being_read(tmp_path: Path):
    parsing = _stuck_module(tmp_path / "modules", "pypdfium2")
    port = _free_port()
    proc = await asyncio.to_thread(_start_engine, tmp_path, port, tmp_path / "modules")
    try:
        async with await _connect(port) as ws:
            await ws.send(
                '{"type":"profiles.save","id":null,"name":"Work","note":"",'
                '"mode":"all","names":[],"answer_model":null}'
            )
            await _next(ws, "profiles.state", items=[])
            (profile,) = (await _next(ws, "profiles.state"))["items"]
            pdf = base64.b64encode(b"%PDF-1.7 ...").decode()
            await ws.send(
                json.dumps(
                    {
                        "type": "profiles.add_file",
                        "id": profile["id"],
                        "name": "a.pdf",
                        "data": pdf,
                    }
                )
            )
            await asyncio.wait_for(_until(parsing.exists), 5)
            assert await _seconds_to_exit(proc) < 2.0
    finally:
        proc.kill()
        proc.wait()
    (saved,) = ProfileStore(tmp_path / "Suflyor" / "profiles").load_all()
    assert (saved.name, saved.files) == ("Work", ())


async def _connect(port: int) -> ClientConnection:
    for _ in range(200):
        try:
            return await connect(f"ws://127.0.0.1:{port}/?token=t")
        except OSError:
            await asyncio.sleep(0.025)
    raise TimeoutError("engine did not start listening")


async def _next(c: ClientConnection, type_: str, **fields: object) -> dict:
    async def go() -> dict:
        while True:
            msg = json.loads(await c.recv())
            if msg["type"] == type_ and all(msg[k] == v for k, v in fields.items()):
                return msg

    return await asyncio.wait_for(go(), 5)


async def test_shutdown_saves_active_recording_and_tells_the_ui(tmp_path: Path):
    """Tray «Выход» mid-recording: the file is finished and record.saved arrives
    before the engine closes the socket."""
    chunk = AudioChunk(np.full((1600, 2), 0.1, np.float32), 16000)
    port = _free_port()
    r, w = os.pipe()
    stdin = os.fdopen(r, "r", encoding="utf-8")
    engine = asyncio.create_task(
        run(
            port,
            "t",
            tmp_path,
            source_factory=lambda: FakeAudioSource("Fake", [chunk] * 1000, 0.02),
            stdin=stdin,
            key_store=MemoryKeyStore(),
            settings_store=SettingsStore(tmp_path / "settings.json"),
            llm=FakeLlm(),
            profiles=ProfileStore(tmp_path / "profiles"),
        )
    )
    try:
        async with await _connect(port) as ws:
            await ws.send('{"type":"record.start","label":"bye"}')
            await _next(ws, "record.state", recording=True)
            await asyncio.sleep(0.3)
            os.write(w, b"SHUTDOWN\n")
            saved = await _next(ws, "record.saved")
            with pytest.raises(ConnectionClosed):  # the engine closes after that
                while True:
                    await asyncio.wait_for(ws.recv(), 5)
        await asyncio.wait_for(engine, 5)
    finally:
        os.close(w)
        engine.cancel()
        await asyncio.gather(engine, return_exceptions=True)
    path = Path(saved["path"])
    assert path.parent == tmp_path and path.name.endswith("_bye.wav")
    with wave.open(str(path)) as wf:
        assert wf.getnframes() / wf.getframerate() == pytest.approx(saved["seconds"])
    assert saved["seconds"] > 0.2


async def test_shutdown_closes_stt_within_2s(tmp_path: Path):
    """Exit while listening, with a provider that never confirms the end of the
    stream: the stream is still closed and the engine is gone before the shell's
    2 s kill deadline."""
    (tmp_path / "settings.json").write_text(
        '{"stt_provider": "soniox"}', encoding="utf-8"
    )
    chunk = AudioChunk(np.full((1600, 2), 0.1, np.float32), 16000)
    keys = MemoryKeyStore()
    keys.set("soniox", "s-key")
    soniox = FakeSttConnector(answer_finish=False)
    port = _free_port()
    r, w = os.pipe()
    stdin = os.fdopen(r, "r", encoding="utf-8")
    engine = asyncio.create_task(
        run(
            port,
            "t",
            tmp_path,
            source_factory=lambda: FakeAudioSource("Fake", [chunk] * 1000, 0.02),
            stdin=stdin,
            key_store=keys,
            settings_store=SettingsStore(tmp_path / "settings.json"),
            connectors={"soniox": soniox, "gladia": FakeSttConnector()},
            llm=FakeLlm(),
            profiles=ProfileStore(tmp_path / "profiles"),
        )
    )
    try:
        async with await _connect(port) as ws:
            await ws.send('{"type":"audio.start"}')
            await _next(ws, "stt.state", state="live")
            (stream,) = soniox.streams
            os.write(w, b"SHUTDOWN\n")
            started = time.monotonic()
            await _next(ws, "stt.state", state="off")
            await asyncio.wait_for(engine, 5)
            elapsed = time.monotonic() - started
    finally:
        os.close(w)
        engine.cancel()
        await asyncio.gather(engine, return_exceptions=True)
    assert stream.finished and stream.closed
    assert elapsed < 2.0


async def test_shutdown_after_provider_switch_saves_recording_in_time(tmp_path: Path):
    """Exit right after a provider switch, both providers hung on finish: the
    recording is still saved and the engine is gone well inside the shell's 2 s."""
    (tmp_path / "settings.json").write_text(
        '{"stt_provider": "soniox"}', encoding="utf-8"
    )
    chunk = AudioChunk(np.full((1600, 2), 0.1, np.float32), 16000)
    keys = MemoryKeyStore()
    keys.set("soniox", "s-key")
    keys.set("gladia", "g-key")
    soniox = FakeSttConnector(answer_finish=False)
    gladia = FakeSttConnector(answer_finish=False)
    port = _free_port()
    r, w = os.pipe()
    stdin = os.fdopen(r, "r", encoding="utf-8")
    engine = asyncio.create_task(
        run(
            port,
            "t",
            tmp_path,
            source_factory=lambda: FakeAudioSource("Fake", [chunk] * 1000, 0.02),
            stdin=stdin,
            key_store=keys,
            settings_store=SettingsStore(tmp_path / "settings.json"),
            connectors={"soniox": soniox, "gladia": gladia},
            llm=FakeLlm(),
            profiles=ProfileStore(tmp_path / "profiles"),
        )
    )
    try:
        async with await _connect(port) as ws:
            await ws.send('{"type":"audio.start"}')
            await _next(ws, "stt.state", state="live")
            await ws.send('{"type":"record.start","label":"switch"}')
            await _next(ws, "record.state", recording=True)
            await asyncio.sleep(0.3)
            await ws.send('{"type":"settings.set","stt_provider":"gladia"}')
            await _next(ws, "settings.state", stt_provider="gladia")
            (old,) = soniox.streams
            await asyncio.wait_for(_until(lambda: old.finished), 5)  # switch under way
            os.write(w, b"SHUTDOWN\n")
            started = time.monotonic()
            saved = await _next(ws, "record.saved")
            saved_after = time.monotonic() - started
            await asyncio.wait_for(engine, 5)
            elapsed = time.monotonic() - started
    finally:
        os.close(w)
        engine.cancel()
        await asyncio.gather(engine, return_exceptions=True)
    assert Path(saved["path"]).exists() and saved["seconds"] > 0.2  # noqa: ASYNC240 - tiny local check in a test
    assert saved_after < 0.5  # the recording does not wait for the streams
    assert elapsed < 1.6
    assert old.closed
    assert gladia.connects == 0  # no stream is opened once the exit has begun


async def _until(cond) -> None:
    while not cond():  # noqa: ASYNC110 - polls a plain callable, there is no event to await
        await asyncio.sleep(0.01)


async def test_frozen_client_does_not_hold_the_exit(tmp_path: Path):
    """A window that hangs does not answer when the connection is closed."""
    port = _free_port()
    r, w = os.pipe()
    stdin = os.fdopen(r, "r", encoding="utf-8")
    engine = asyncio.create_task(
        run(
            port,
            "t",
            tmp_path,
            source_factory=lambda: FakeAudioSource("Fake", [], 0.02),
            stdin=stdin,
            key_store=MemoryKeyStore(),
            settings_store=SettingsStore(tmp_path / "settings.json"),
            llm=FakeLlm(),
            profiles=ProfileStore(tmp_path / "profiles"),
        )
    )
    try:
        async with await _connect(port):
            pass  # the engine listens
        async with frozen_client(port, "t"):
            os.write(w, b"SHUTDOWN\n")
            started = time.monotonic()
            await asyncio.wait_for(engine, 15)
            elapsed = time.monotonic() - started
    finally:
        os.close(w)
        engine.cancel()
        await asyncio.gather(engine, return_exceptions=True)
    assert elapsed < 1.0


async def test_frozen_client_with_a_backlog_does_not_hold_the_exit(tmp_path: Path):
    """The shell kills the engine after 2 s, whatever it was about to save."""
    port = _free_port()
    proc = await asyncio.to_thread(_start_engine, tmp_path, port)
    try:
        async with frozen_client(port, "t"), await _connect(port) as ws:
            await make_backlog(ws, 60)
            assert await _seconds_to_exit(proc) < 1.9
    finally:
        proc.kill()
        proc.wait()
    log = (tmp_path / "Suflyor" / "logs" / "engine.log").read_text("utf-8")
    assert "engine stopped" in log
