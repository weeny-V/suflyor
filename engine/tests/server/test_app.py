import asyncio
import json
import logging
import socket
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, get_args

import numpy as np
import pytest
import websockets
from websockets.asyncio.client import ClientConnection, connect

from suflyor_engine import paths
from suflyor_engine.adapters.audio.base import AudioChunk, AudioSource, NoDevice
from suflyor_engine.adapters.audio.fake import FakeAudioSource
from suflyor_engine.adapters.storage.keys import MemoryKeyStore
from suflyor_engine.adapters.storage.settings import SettingsStore
from suflyor_engine.adapters.stt.fake import FakeSttConnector, FakeSttStream
from suflyor_engine.core.audio_service import AudioService, AudioSink
from suflyor_engine.core.recorder import WavRecorder
from suflyor_engine.core.stt_types import SttEndpoint, SttError, SttUpdate
from suflyor_engine.server.app import EngineServer
from suflyor_engine.server.protocol_models import ErrorCode

TOKEN = "secret"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _chunk() -> AudioChunk:
    return AudioChunk(np.full((1600, 2), 0.1, np.float32), 16000)


@dataclass
class Stt:
    """Fake speech recognition, key store and key checks behind the server."""

    tmp_path: Path
    keys: MemoryKeyStore = field(default_factory=MemoryKeyStore)
    connectors: dict[str, FakeSttConnector] = field(
        default_factory=lambda: {
            "soniox": FakeSttConnector(),
            "gladia": FakeSttConnector(),
        }
    )
    # provider -> what its key check does: None = accept, an exception = raise it
    check_outcome: dict[str, BaseException | None] = field(default_factory=dict)
    checked_keys: list[str] = field(default_factory=list)
    check_gate: asyncio.Event | None = None

    @property
    def settings_path(self) -> Path:
        return self.tmp_path / "settings.json"

    def checker(self, provider: str):
        async def check(key: str) -> None:
            self.checked_keys.append(key)
            if self.check_gate is not None:
                await self.check_gate.wait()
            outcome = self.check_outcome.get(provider)
            if outcome is not None:
                raise outcome

        return check

    def open_streams(self) -> list[FakeSttStream]:
        return [s for c in self.connectors.values() for s in c.open_streams]


@pytest.fixture
def stt(tmp_path: Path) -> Stt:
    s = Stt(tmp_path)
    # Pinned rather than relying on the default provider (Gladia), so these
    # tests keep exercising a non-default choice; tests may overwrite it.
    s.settings_path.write_text('{"stt_provider": "soniox"}', encoding="utf-8")
    return s


def _speakers() -> AudioSource:
    return FakeAudioSource("Fake Speakers", [_chunk()] * 200, delay_s=0.02)


def _make_server(
    tmp_path: Path,
    stt: Stt,
    *,
    source: Callable[[], AudioSource] = _speakers,
    **kw: object,
) -> EngineServer:
    def factory(sink: AudioSink) -> AudioService:
        return AudioService(source, sink, WavRecorder(tmp_path))

    return EngineServer(
        TOKEN,
        factory,
        "9.9.9",
        key_store=stt.keys,
        settings_store=SettingsStore(stt.settings_path),
        connectors=dict(stt.connectors),
        checkers={p: stt.checker(p) for p in ("soniox", "gladia")},
        **kw,  # type: ignore[arg-type]
    )


@pytest.fixture
async def server(tmp_path: Path, stt: Stt) -> AsyncIterator[EngineServer]:
    srv = _make_server(tmp_path, stt, check_timeout_s=0.5)
    ready = asyncio.Event()
    srv.port = _free_port()
    task = asyncio.create_task(srv.serve(srv.port, on_listening=ready.set))
    await asyncio.wait_for(ready.wait(), 5)
    yield srv
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


class RecordingConnection(ClientConnection):
    """A client that keeps every frame it receives (`frames`)."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.frames: list[str] = []

    async def recv(self, decode: bool | None = None) -> Any:  # pyright: ignore[reportIncompatibleMethodOverride]
        data = await super().recv(decode)
        self.frames.append(data if isinstance(data, str) else data.decode())
        return data


async def _open(server: EngineServer) -> RecordingConnection:
    ws = await connect(
        f"ws://127.0.0.1:{server.port}/?token={TOKEN}",
        create_connection=RecordingConnection,
    )
    assert isinstance(ws, RecordingConnection)
    return ws


@pytest.fixture
async def client(server: EngineServer) -> AsyncIterator[ClientConnection]:
    async with await _open(server) as c:
        yield c


async def _next(
    c: ClientConnection,
    type_: str,
    timeout: float = 5,  # noqa: ASYNC109 - test helper, the value feeds asyncio.timeout
    **fields: object,
) -> dict:
    """Next event of this type (and with these field values)."""

    async def go() -> dict:
        while True:
            msg = json.loads(await c.recv())
            if msg["type"] == type_ and all(msg[k] == v for k, v in fields.items()):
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
    rec = json.loads(await asyncio.wait_for(client.recv(), 5))
    assert rec == {"type": "record.state", "recording": False, "seconds": 0.0}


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
    await _next(client, "record.state", recording=True)
    await asyncio.sleep(0.3)
    await client.send('{"type":"record.stop"}')
    saved = await _next(client, "record.saved")
    assert Path(saved["path"]).parent == tmp_path
    assert Path(saved["path"]).exists()  # noqa: ASYNC240 - tiny local check in a test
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


async def test_new_client_gets_current_record_state(server):
    """A UI that reconnects (e.g. after an engine restart) must not guess."""
    async with await _open(server) as a:
        await a.send('{"type":"record.start"}')
        await _next(a, "record.state", recording=True)
        async with await _open(server) as b:
            assert [
                json.loads(await asyncio.wait_for(b.recv(), 5))["type"]
                for _ in range(3)
            ] == [
                "engine.ready",
                "audio.state",
                "record.state",
            ]
        async with await _open(server) as c:
            rec = await _next(c, "record.state")
            assert rec["recording"] is True and rec["seconds"] >= 0
        await a.send('{"type":"record.stop"}')
        await _next(a, "record.saved")


async def test_record_start_without_listening_starts_capture(client, tmp_path):
    await client.send('{"type":"record.start","label":"t"}')
    while not (await _next(client, "audio.state"))["running"]:
        pass
    await _next(client, "audio.level")
    await asyncio.sleep(0.3)
    await client.send('{"type":"record.stop"}')
    saved = await _next(client, "record.saved")
    assert saved["seconds"] > 0


async def test_audio_stop_saves_recording_before_stopping(client):
    await client.send('{"type":"audio.start"}')
    await client.send('{"type":"record.start"}')
    await _next(client, "record.state", recording=True)
    await asyncio.sleep(0.2)
    await client.send('{"type":"audio.stop"}')
    order = []
    while not order or order[-1] != "audio.state":
        msg = json.loads(await asyncio.wait_for(client.recv(), 5))
        if msg["type"] in ("record.state", "record.saved", "audio.state"):
            if msg["type"] == "record.state" and msg["recording"]:
                continue  # per-second ticks before the stop
            if msg["type"] == "audio.state" and msg["running"]:
                continue
            order.append(msg["type"])
    assert order == ["record.state", "record.saved", "audio.state"]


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


# --- speech recognition ---------------------------------------------------


async def _drain(c: ClientConnection, seconds: float = 0.3) -> list[str]:
    """Every raw message that arrives within `seconds`."""
    out: list[str] = []
    try:
        async with asyncio.timeout(seconds):
            while True:
                out.append(str(await c.recv()))
    except TimeoutError:
        pass
    return out


async def _snapshot(c: ClientConnection) -> list[dict]:
    return [json.loads(await asyncio.wait_for(c.recv(), 5)) for _ in range(7)]


async def _wait_for(cond, timeout: float = 5) -> None:  # noqa: ASYNC109 - test helper, the value feeds asyncio.timeout
    async with asyncio.timeout(timeout):
        while not cond():  # noqa: ASYNC110 - polls a plain callable, there is no event to await
            await asyncio.sleep(0.01)


async def test_snapshot_on_connect_has_stt_keys_settings_history(stt):
    stt.keys.set("gladia", "g-key")
    stt.settings_path.write_text('{"stt_provider": "gladia"}', encoding="utf-8")
    # settings are read when the server starts: restart it on the prepared file
    srv = _make_server(stt.tmp_path, stt)
    ready = asyncio.Event()
    task = asyncio.create_task(srv.serve(_free_port(), on_listening=ready.set))
    try:
        await asyncio.wait_for(ready.wait(), 5)
        async with await _open(srv) as c:
            events = await _snapshot(c)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert [e["type"] for e in events] == [
        "engine.ready",
        "audio.state",
        "record.state",
        "stt.state",
        "keys.state",
        "settings.state",
        "transcript.history",
    ]
    assert events[3] == {
        "type": "stt.state",
        "source": "them",
        "state": "off",
        "provider": None,
    }
    assert events[4] == {
        "type": "keys.state",
        "soniox": False,
        "gladia": True,
        "anthropic": False,
    }
    assert events[5] == {
        "type": "settings.state",
        "stt_provider": "gladia",
        "stt_languages": ["ru", "uk", "en"],
        "answer_model": "claude-sonnet-5-5",
        "detector_model": "claude-haiku-5-5",
        "overlay_size": "medium",
    }
    assert events[6] == {"type": "transcript.history", "items": []}


async def test_audio_start_opens_stt_stream_and_streams_transcript(server, stt):
    stt.keys.set("soniox", "s-key")
    async with await _open(server) as c:
        await c.send('{"type":"audio.start"}')
        live = await _next(c, "stt.state", state="live")
        assert live["source"] == "them" and live["provider"] == "soniox"
        soniox = stt.connectors["soniox"]
        assert soniox.keys == ["s-key"] and stt.connectors["gladia"].connects == 0
        (stream,) = soniox.streams
        await _wait_for(lambda: len(stream.sent) > 0)  # captured audio reaches STT

        stream.push(SttUpdate(final="Привет", pending=" мир", lang="ru", end_ms=900))
        partial = await _next(c, "transcript.partial")
        assert partial == {
            "type": "transcript.partial",
            "source": "them",
            "text": "Привет мир",
            "lang": "ru",
        }
        stream.push(SttUpdate(final=" мир", pending="", lang="ru", end_ms=1200))
        stream.push(SttEndpoint())
        final = await _next(c, "transcript.final")
        assert final["source"] == "them" and final["text"] == "Привет мир"
        assert final["lang"] == "ru" and final["id"] == 1

        async with await _open(server) as late:  # a reconnecting UI gets the history
            history = await _next(late, "transcript.history")
            assert history["items"] == [final]

        await c.send('{"type":"audio.stop"}')
        off = await _next(c, "stt.state", state="off")
        assert off["provider"] is None
        assert stream.finished and stream.closed
        assert stt.open_streams() == []


async def test_audio_start_without_key_reports_no_key(server, stt):
    async with await _open(server) as c:
        await c.send('{"type":"audio.start"}')
        err = await _next(c, "error", code="STT_NO_KEY")
        assert err["details"] == {"provider": "soniox"}
        await _next(c, "stt.state", state="off")
        assert stt.connectors["soniox"].connects == 0


async def test_keys_set_never_echoes_key(server, stt, caplog):
    secret = "SECRET-key-123"
    caplog.set_level(
        logging.INFO
    )  # the engine's level (websockets traces frames at DEBUG)
    async with await _open(server) as a, await _open(server) as b:
        await _snapshot(a)
        await _snapshot(b)
        await a.send(
            json.dumps(
                {"type": "keys.set", "provider": "soniox", "key": f"  {secret} \n"}
            )
        )
        for c in (a, b):  # everyone learns that a key exists, never the key
            assert await _next(c, "keys.state") == {
                "type": "keys.state",
                "soniox": True,
                "gladia": False,
                "anthropic": False,
            }
        assert stt.keys.get("soniox") == secret  # stored trimmed
        # malformed commands that carry the key must not echo it either
        await a.send(json.dumps({"type": "keys.set", "key": secret}))
        await _next(a, "error", code="BAD_MESSAGE")
        await a.send(json.dumps({"type": "keys.set", "provider": "x", "key": secret}))
        await _next(a, "error", code="BAD_MESSAGE")
        await a.send('{"type":"keys.check","provider":"soniox"}')
        await _next(a, "keys.checked")
        await a.send('{"type":"audio.start"}')
        await _next(a, "stt.state", state="live")
        await a.send('{"type":"audio.stop"}')
        await _next(a, "stt.state", state="off")
        await a.send(
            json.dumps({"type": "keys.set", "provider": "soniox", "key": "   "})
        )
        assert (await _next(a, "keys.state"))["soniox"] is False  # blank deletes
        assert stt.keys.get("soniox") is None
        await _drain(a)
        await _drain(b)
        seen = a.frames + b.frames  # every frame either client received
    assert sum('"BAD_MESSAGE"' in m for m in seen) == 2  # sanity: errors are in
    assert any('"keys.checked"' in m for m in seen)
    assert all(secret not in m for m in seen)
    assert caplog.records  # sanity: the engine did log
    assert all(secret not in r.getMessage() for r in caplog.records)


async def test_keys_checked_goes_only_to_requester(server, stt):
    stt.keys.set("soniox", "s-key")
    async with await _open(server) as a, await _open(server) as b:
        await _snapshot(b)
        await a.send('{"type":"keys.check","provider":"soniox"}')
        assert await _next(a, "keys.checked") == {
            "type": "keys.checked",
            "provider": "soniox",
            "ok": True,
        }
        assert stt.checked_keys == ["s-key"]
        await b.send('{"type":"ping"}')
        assert [json.loads(m)["type"] for m in await _drain(b)] == ["pong"]


async def test_keys_check_does_not_block_other_commands(server, stt):
    stt.keys.set("soniox", "s-key")
    stt.check_gate = asyncio.Event()
    async with await _open(server) as a:
        await a.send('{"type":"keys.check","provider":"soniox"}')
        await a.send('{"type":"ping"}')
        await _next(a, "pong")
        stt.check_gate.set()
        assert (await _next(a, "keys.checked"))["ok"] is True


@pytest.mark.parametrize(
    ("outcome", "code"),
    [
        (SttError("bad_key", "HTTP 401"), "STT_BAD_KEY"),
        (SttError("no_balance", "HTTP 402"), "STT_NO_BALANCE"),
        (SttError("rate_limit", "HTTP 429"), "STT_RATE_LIMIT"),
        (SttError("network", "ConnectError"), "STT_NETWORK"),
        (SttError("failed", "HTTP 500"), "STT_FAILED"),
        (RuntimeError("bug"), "STT_FAILED"),
    ],
)
async def test_keys_check_maps_failures(server, stt, outcome, code):
    stt.keys.set("gladia", "g-key")
    stt.check_outcome["gladia"] = outcome
    async with await _open(server) as a:
        await a.send('{"type":"keys.check","provider":"gladia"}')
        assert await _next(a, "keys.checked") == {
            "type": "keys.checked",
            "provider": "gladia",
            "ok": False,
            "code": code,
        }


async def test_keys_check_without_key_or_in_time(server, stt):
    async with await _open(server) as a:
        await a.send('{"type":"keys.check","provider":"soniox"}')
        checked = await _next(a, "keys.checked")
        assert checked["ok"] is False and checked["code"] == "STT_NO_KEY"
        assert stt.checked_keys == []  # nothing to check
        stt.keys.set("soniox", "s-key")
        stt.check_gate = asyncio.Event()  # the provider never answers
        await a.send('{"type":"keys.check","provider":"soniox"}')
        checked = await _next(a, "keys.checked")  # check_timeout_s=0.5
        assert checked["ok"] is False and checked["code"] == "STT_NETWORK"


async def test_settings_switch_reopens_stream(server, stt):
    stt.keys.set("soniox", "s-key")
    stt.keys.set("gladia", "g-key")
    async with await _open(server) as a, await _open(server) as b:
        await a.send('{"type":"audio.start"}')
        await _next(a, "stt.state", state="live", provider="soniox")
        (old,) = stt.connectors["soniox"].streams
        await a.send('{"type":"settings.set","stt_provider":"gladia"}')
        for c in (a, b):
            await _next(c, "settings.state", stt_provider="gladia")
        await _next(a, "stt.state", state="live", provider="gladia")
        assert old.closed
        assert stt.connectors["gladia"].keys == ["g-key"]
        assert len(stt.open_streams()) == 1  # exactly one stream afterwards
        assert json.loads(stt.settings_path.read_text("utf-8")) == {
            "stt_provider": "gladia",
            "stt_languages": ["ru", "uk", "en"],
        }
        async with await _open(server) as late:
            assert (await _next(late, "settings.state"))["stt_provider"] == "gladia"
        await a.send('{"type":"audio.stop"}')
        await _next(a, "stt.state", state="off")
        assert stt.open_streams() == []


async def test_settings_languages_only_saves_broadcasts_and_restarts(server, stt):
    stt.keys.set("soniox", "s-key")
    soniox = stt.connectors["soniox"]
    async with await _open(server) as a, await _open(server) as b:
        await a.send('{"type":"audio.start"}')
        await _next(a, "stt.state", state="live", provider="soniox")
        (old,) = soniox.streams
        assert soniox.languages == [("ru", "uk", "en")]
        # sent out of order: stored and applied in the canonical order
        await a.send('{"type":"settings.set","stt_languages":["en","uk"]}')
        for c in (a, b):
            msg = await _next(c, "settings.state", stt_languages=["uk", "en"])
            assert msg["stt_provider"] == "soniox"  # untouched
        await _next(a, "stt.state", state="live", provider="soniox")
        assert old.closed
        assert soniox.languages == [("ru", "uk", "en"), ("uk", "en")]
        assert len(stt.open_streams()) == 1
        assert json.loads(stt.settings_path.read_text("utf-8")) == {
            "stt_provider": "soniox",
            "stt_languages": ["uk", "en"],
        }
        async with await _open(server) as late:
            assert (await _next(late, "settings.state"))["stt_languages"] == [
                "uk",
                "en",
            ]
        await a.send('{"type":"audio.stop"}')
        await _next(a, "stt.state", state="off")


async def test_settings_same_languages_do_not_restart(server, stt):
    stt.keys.set("soniox", "s-key")
    async with await _open(server) as a:
        await a.send('{"type":"audio.start"}')
        await _next(a, "stt.state", state="live", provider="soniox")
        await a.send('{"type":"settings.set","stt_languages":["ru","uk","en"]}')
        await _next(a, "settings.state")
        await a.send('{"type":"ping"}')
        await _next(a, "pong")
        assert stt.connectors["soniox"].connects == 1


async def test_settings_provider_only_keeps_languages(server, stt):
    stt.settings_path.write_text(
        '{"stt_provider": "soniox", "stt_languages": ["uk"]}', encoding="utf-8"
    )
    srv = _make_server(stt.tmp_path, stt)
    ready = asyncio.Event()
    task = asyncio.create_task(srv.serve(_free_port(), on_listening=ready.set))
    try:
        await asyncio.wait_for(ready.wait(), 5)
        async with await _open(srv) as a:
            await a.send('{"type":"settings.set","stt_provider":"gladia"}')
            msg = await _next(a, "settings.state", stt_provider="gladia")
            assert msg["stt_languages"] == ["uk"]
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize(
    "payload",
    [
        '{"type":"settings.set","stt_languages":[]}',
        '{"type":"settings.set","stt_languages":["de"]}',
        '{"type":"settings.set","stt_languages":["uk","uk"]}',
        '{"type":"settings.set","stt_languages":"uk"}',
        '{"type":"settings.set"}',
        '{"type":"settings.set","stt_provider":"gladia","stt_languages":[]}',
    ],
)
async def test_settings_invalid_languages_change_nothing(server, stt, payload):
    stt.keys.set("soniox", "s-key")
    before = stt.settings_path.read_text("utf-8")
    async with await _open(server) as a:
        await a.send('{"type":"audio.start"}')
        await _next(a, "stt.state", state="live", provider="soniox")
        await a.send(payload)
        await _next(a, "error", code="BAD_MESSAGE")
        await a.send('{"type":"ping"}')
        await _next(a, "pong")
        assert stt.connectors["soniox"].connects == 1
        assert stt.settings_path.read_text("utf-8") == before


async def test_settings_set_when_not_listening_opens_nothing(server, stt):
    stt.keys.set("gladia", "g-key")
    async with await _open(server) as a:
        await a.send('{"type":"settings.set","stt_provider":"gladia"}')
        await _next(a, "settings.state", stt_provider="gladia")
        await a.send('{"type":"ping"}')
        await _next(a, "pong")
    assert stt.connectors["gladia"].connects == 0


async def test_keys_set_restarts_stream_stopped_by_key(server, stt):
    async with await _open(server) as a:
        await a.send('{"type":"audio.start"}')
        await _next(a, "error", code="STT_NO_KEY")
        await _next(a, "stt.state", state="off")
        await a.send('{"type":"keys.set","provider":"soniox","key":"s-key"}')
        await _next(a, "stt.state", state="live", provider="soniox")
        assert stt.connectors["soniox"].keys == ["s-key"]

        # a rejected key stops the stream; a new key brings it back
        (stream,) = stt.connectors["soniox"].streams
        stream.fail(SttError("bad_key", "HTTP 401"))
        await _next(a, "error", code="STT_BAD_KEY")
        await _next(a, "stt.state", state="stopped")
        await a.send('{"type":"keys.set","provider":"soniox","key":"s-key-2"}')
        await _next(a, "stt.state", state="live", provider="soniox")
        assert stt.connectors["soniox"].keys == ["s-key", "s-key-2"]
        assert len(stt.open_streams()) == 1

        # a key for the other provider does not touch the running stream
        await a.send('{"type":"keys.set","provider":"gladia","key":"g-key"}')
        await _next(a, "keys.state", gladia=True)
        assert stt.connectors["soniox"].connects == 2
        assert stt.connectors["gladia"].connects == 0


async def test_deleting_active_key_stops_stream(server, stt):
    stt.keys.set("soniox", "s-key")
    async with await _open(server) as a:
        await a.send('{"type":"audio.start"}')
        await _next(a, "stt.state", state="live")
        (stream,) = stt.connectors["soniox"].streams
        await a.send('{"type":"keys.set","provider":"soniox","key":""}')
        err = await _next(a, "error", code="STT_NO_KEY")
        assert err["details"] == {"provider": "soniox"}
        await _next(a, "stt.state", state="off")
        assert stream.closed and stt.open_streams() == []
        rest = [json.loads(m) for m in await _drain(a)]
        assert [m for m in rest if m["type"] == "error"] == []  # reported once
        # a new key brings the stream back
        await a.send('{"type":"keys.set","provider":"soniox","key":"s-key-2"}')
        await _next(a, "stt.state", state="live")
        assert stt.connectors["soniox"].keys == ["s-key", "s-key-2"]


async def test_deleting_another_providers_key_changes_nothing(server, stt):
    stt.keys.set("soniox", "s-key")
    stt.keys.set("gladia", "g-key")
    async with await _open(server) as a:
        await a.send('{"type":"audio.start"}')
        await _next(a, "stt.state", state="live")
        await a.send('{"type":"keys.set","provider":"gladia","key":""}')
        await _next(a, "keys.state", gladia=False)
        rest = [json.loads(m) for m in await _drain(a)]
        assert [m for m in rest if m["type"] in ("error", "stt.state")] == []
        assert len(stt.open_streams()) == 1


async def test_keys_set_when_not_listening_opens_nothing(server, stt):
    async with await _open(server) as a:
        await a.send('{"type":"keys.set","provider":"soniox","key":"s-key"}')
        await _next(a, "keys.state", soniox=True)
    assert stt.connectors["soniox"].connects == 0


class BrokenKeyStore:
    """Credential Manager unavailable (no keyring backend)."""

    def get(self, provider: str) -> str | None:
        raise RuntimeError("no backend")

    def set(self, provider: str, key: str) -> None:
        raise RuntimeError("no backend")

    def delete(self, provider: str) -> None:
        raise RuntimeError("no backend")


async def test_key_store_failure_reports_stt_failed(tmp_path, stt, caplog):
    stt.keys = BrokenKeyStore()  # type: ignore[assignment]
    srv = _make_server(tmp_path, stt)
    ready = asyncio.Event()
    task = asyncio.create_task(srv.serve(_free_port(), on_listening=ready.set))
    try:
        await asyncio.wait_for(ready.wait(), 5)
        async with await _open(srv) as a:
            await _next(a, "settings.state")  # the snapshot still arrives
            await a.send('{"type":"keys.set","provider":"soniox","key":"SECRET"}')
            err = await _next(a, "error", code="STT_FAILED")
            assert "SECRET" not in json.dumps(err)
            await a.send('{"type":"keys.check","provider":"soniox"}')
            checked = await _next(a, "keys.checked")
            assert checked == {
                "type": "keys.checked",
                "provider": "soniox",
                "ok": False,
                "code": "STT_FAILED",
            }
            await a.send('{"type":"ping"}')
            await _next(a, "pong")
            frames = [json.loads(m) for m in a.frames]
            after_set = frames[frames.index(err) + 1 :]
            # one answer to the check, no extra error
            assert [m["type"] for m in after_set] == ["keys.checked", "pong"]
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert any("key" in r.getMessage() and r.exc_info for r in caplog.records)


async def _serving(srv: EngineServer) -> asyncio.Task[None]:
    ready = asyncio.Event()
    task = asyncio.create_task(srv.serve(_free_port(), on_listening=ready.set))
    await asyncio.wait_for(ready.wait(), 5)
    return task


async def test_key_read_failure_on_connect_still_sends_keys_state(tmp_path, stt):
    """The main window waits for keys.state: a broken key store must not leave it
    on «connecting» forever."""
    stt.keys = BrokenKeyStore()  # type: ignore[assignment]
    srv = _make_server(tmp_path, stt)
    task = await _serving(srv)
    try:
        async with await _open(srv) as a:
            await _next(a, "settings.state")
            events = [json.loads(m) for m in a.frames]
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    errors = [e for e in events if e["type"] == "error"]
    assert [e["code"] for e in errors] == ["STT_FAILED"]
    keys = [e for e in events if e["type"] == "keys.state"]
    assert keys == [
        {"type": "keys.state", "soniox": False, "gladia": False, "anthropic": False}
    ]


async def test_audio_stop_stops_stt_when_capture_never_started(tmp_path, stt):
    """No output device: capture never runs, but the paid stream does; «Стоп» ends it."""

    def no_device() -> AudioSource:
        raise NoDevice("none")

    stt.keys.set("soniox", "s-key")
    srv = _make_server(tmp_path, stt, source=no_device)
    task = await _serving(srv)
    try:
        async with await _open(srv) as c:
            await c.send('{"type":"audio.start"}')
            await _next(c, "stt.state", state="live")
            (stream,) = stt.connectors["soniox"].streams
            assert srv._audio_state.running is False  # capture never started
            await c.send('{"type":"audio.stop"}')
            await _next(c, "stt.state", state="off")
            assert stream.closed
            assert stt.open_streams() == []
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_stage3_snapshot_defaults_and_anthropic_key_is_not_stored(server, stt):
    """Until the answer service lands: keys.state says no Claude key, settings.state
    carries the default models and size, and an Anthropic key is refused, not stored."""
    async with await _open(server) as c:
        events = await _snapshot(c)
        assert events[4] == {
            "type": "keys.state",
            "soniox": False,
            "gladia": False,
            "anthropic": False,
        }
        assert events[5] == {
            "type": "settings.state",
            "stt_provider": "soniox",
            "stt_languages": ["ru", "uk", "en"],
            "answer_model": "claude-sonnet-5-5",
            "detector_model": "claude-haiku-5-5",
            "overlay_size": "medium",
        }
        await c.send('{"type":"keys.set","provider":"anthropic","key":"sk-ant-x"}')
        await _next(c, "error", code="BAD_MESSAGE")
        await c.send('{"type":"keys.check","provider":"anthropic"}')
        await _next(c, "error", code="BAD_MESSAGE")
        await c.send('{"type":"settings.set","stt_provider":"anthropic"}')
        await _next(c, "error", code="BAD_MESSAGE")
        await c.send('{"type":"settings.set","overlay_size":"large"}')
        await _next(c, "error", code="BAD_MESSAGE")
    assert stt.keys.get("anthropic") is None
    assert stt.checked_keys == []
    assert stt.settings_path.read_text(encoding="utf-8") == '{"stt_provider": "soniox"}'


@pytest.mark.parametrize(
    "raw",
    [
        '{"type":"answer.last"}',
        '{"type":"models.refresh"}',
        '{"type":"profiles.select","id":null}',
        '{"type":"profiles.delete","id":"p"}',
        '{"type":"profiles.save","id":null,"name":"n","note":"","mode":"all","names":[],"answer_model":null}',
    ],
)
async def test_unhandled_stage3_commands_get_bad_message_not_a_crash(server, raw):
    async with await _open(server) as c:
        await _snapshot(c)
        await c.send(raw)
        await _next(c, "error", code="BAD_MESSAGE")
        await c.send('{"type":"ping"}')
        await _next(c, "pong")
