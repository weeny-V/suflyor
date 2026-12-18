import asyncio
import json
import socket
from collections.abc import AsyncIterator
from pathlib import Path
from typing import get_args

import numpy as np
import pytest
import websockets
from websockets.asyncio.client import ClientConnection, connect

from suflyor_engine import paths
from suflyor_engine.adapters.audio.base import AudioChunk
from suflyor_engine.adapters.audio.fake import FakeAudioSource
from suflyor_engine.core.audio_service import AudioService, AudioSink
from suflyor_engine.core.recorder import WavRecorder
from suflyor_engine.server.app import EngineServer
from suflyor_engine.server.protocol_models import ErrorCode

TOKEN = "secret"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _chunk() -> AudioChunk:
    return AudioChunk(np.full((1600, 2), 0.1, np.float32), 16000)


@pytest.fixture
async def server(tmp_path: Path) -> AsyncIterator[EngineServer]:
    def factory(sink: AudioSink) -> AudioService:
        return AudioService(
            lambda: FakeAudioSource("Fake Speakers", [_chunk()] * 200, delay_s=0.02),
            sink,
            WavRecorder(tmp_path),
        )

    srv = EngineServer(TOKEN, factory, "9.9.9")
    ready = asyncio.Event()
    srv.port = _free_port()
    task = asyncio.create_task(srv.serve(srv.port, on_listening=ready.set))
    await asyncio.wait_for(ready.wait(), 5)
    yield srv
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def _open(server: EngineServer) -> ClientConnection:
    return await connect(f"ws://127.0.0.1:{server.port}/?token={TOKEN}")


@pytest.fixture
async def client(server: EngineServer) -> AsyncIterator[ClientConnection]:
    async with await _open(server) as c:
        yield c


async def _next(c: ClientConnection, type_: str, timeout: float = 5) -> dict:
    async def go() -> dict:
        while True:
            msg = json.loads(await c.recv())
            if msg["type"] == type_:
                return msg

    return await asyncio.wait_for(go(), timeout)


async def test_rejects_wrong_token(server):
    with pytest.raises(websockets.InvalidStatus) as e:
        await connect(f"ws://127.0.0.1:{server.port}/?token=bad")
    assert e.value.response.status_code == 401


async def test_rejects_missing_token(server):
    with pytest.raises(websockets.InvalidStatus) as e:
        await connect(f"ws://127.0.0.1:{server.port}/")
    assert e.value.response.status_code == 401


async def test_ready_on_connect(client):
    msg = json.loads(await client.recv())
    assert msg == {"type": "engine.ready", "version": "9.9.9"}
    state = json.loads(await client.recv())
    assert state == {"type": "audio.state", "running": False, "device": None}


async def test_ping_pong(client):
    await client.send('{"type":"ping"}')
    assert await _next(client, "pong") == {"type": "pong"}


async def test_bad_message_keeps_server_alive(client, server):
    await client.send("{not json")
    err = await _next(client, "error")
    assert err["code"] == "BAD_MESSAGE"
    assert "details" not in err
    await client.send('{"type":"nope"}')
    assert (await _next(client, "error"))["code"] == "BAD_MESSAGE"
    await client.send('{"type":"ping"}')
    await _next(client, "pong")
    async with await _open(server) as other:  # others are unaffected
        await other.send('{"type":"ping"}')
        await _next(other, "pong")


async def test_record_start_stop_emits_saved(client, tmp_path):
    await client.send('{"type":"audio.start"}')
    await _next(client, "audio.state")
    await client.send('{"type":"record.start","label":"t"}')
    assert (await _next(client, "record.state"))["recording"] is True
    await asyncio.sleep(0.3)
    await client.send('{"type":"record.stop"}')
    saved = await _next(client, "record.saved")
    assert Path(saved["path"]).parent == tmp_path
    assert Path(saved["path"]).exists()
    assert saved["seconds"] > 0


async def test_record_stop_without_recording_errors_only_requester(client, server):
    async with await _open(server) as other:
        await client.send('{"type":"record.stop"}')
        err = await _next(client, "error")
        assert err["code"] == "RECORD_FAILED"
        assert err["debug"]
        await other.send('{"type":"ping"}')
        await _next(other, "pong")  # no stray error before the pong
    await client.send('{"type":"ping"}')
    await _next(client, "pong")


async def test_audio_levels_flow(client):
    await client.send('{"type":"audio.start"}')
    level = await _next(client, "audio.level")
    assert -120 <= level["db"] <= 0


async def test_events_broadcast_to_two_clients(server):
    async with await _open(server) as a, await _open(server) as b:
        await a.send('{"type":"audio.start"}')
        for c in (a, b):
            while True:
                msg = await _next(c, "audio.state")
                if msg["running"]:
                    break
            assert msg["device"] == "Fake Speakers"


async def test_new_client_gets_current_audio_state(server):
    async with await _open(server) as a:
        await a.send('{"type":"audio.start"}')
        while not (await _next(a, "audio.state"))["running"]:
            pass
        async with await _open(server) as b:
            await _next(b, "engine.ready")
            state = await _next(b, "audio.state")
            assert state["running"] is True and state["device"] == "Fake Speakers"


def test_audio_service_error_codes_are_valid_protocol_codes():
    import re

    src = (
        Path(__file__).parents[2] / "suflyor_engine/core/audio_service.py"
    ).read_text(encoding="utf-8")
    emitted = set(re.findall(r'error\(\s*"([A-Z_]+)"', src))
    assert emitted  # sanity: the regex found something
    valid = set(get_args(ErrorCode.model_fields["root"].annotation))
    assert emitted <= valid


def test_paths_use_appdata(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert paths.data_dir() == tmp_path / "Suflyor"
    assert paths.recordings_dir() == tmp_path / "Suflyor" / "recordings"
    assert paths.logs_dir() == tmp_path / "Suflyor" / "logs"
    assert paths.recordings_dir().is_dir()
