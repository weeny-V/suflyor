import asyncio
import json
import logging
import threading
from pathlib import Path
from typing import get_args

import pytest
import websockets
from websockets.asyncio.client import connect

from suflyor_engine import paths
from suflyor_engine.adapters.audio.base import AudioSource, NoDevice
from suflyor_engine.adapters.audio.fake import FakeAudioSource
from suflyor_engine.adapters.storage.settings import Settings, SettingsStore
from suflyor_engine.adapters.stt.fake import FakeSttConnector
from suflyor_engine.core.recorder import RecordError, WavRecorder
from suflyor_engine.core.stt_types import SttEndpoint, SttError, SttUpdate
from suflyor_engine.server import app
from suflyor_engine.server.protocol_models import ErrorCode

from .harness import (
    SNAPSHOT,
    chunk,
    drain,
    free_port,
    listen,
    make_server,
    next_event,
    open_client,
    running,
    serving,
    snapshot,
    wait_for,
)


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
    assert await next_event(client, "pong") == {"type": "pong"}


async def test_bad_message_keeps_server_alive(client, server):
    await client.send("{not json")
    err = await next_event(client, "error")
    assert err["code"] == "BAD_MESSAGE"
    assert "details" not in err
    await client.send('{"type":"nope"}')
    assert (await next_event(client, "error"))["code"] == "BAD_MESSAGE"
    await client.send('{"type":"ping"}')
    await next_event(client, "pong")
    async with await open_client(server) as other:  # others are unaffected
        await other.send('{"type":"ping"}')
        await next_event(other, "pong")


async def test_record_start_stop_emits_saved(client, tmp_path):
    await client.send('{"type":"audio.start"}')
    await next_event(client, "audio.state")
    await client.send('{"type":"record.start","label":"t"}')
    await next_event(client, "record.state", recording=True)
    await asyncio.sleep(0.3)
    await client.send('{"type":"record.stop"}')
    saved = await next_event(client, "record.saved")
    assert Path(saved["path"]).parent == tmp_path
    assert Path(saved["path"]).exists()  # noqa: ASYNC240 - tiny local check in a test
    assert saved["seconds"] > 0


async def test_record_stop_without_recording_errors_only_requester(client, server):
    async with await open_client(server) as other:
        await client.send('{"type":"record.stop"}')
        err = await next_event(client, "error")
        assert err["code"] == "RECORD_FAILED"
        assert err["debug"]
        await other.send('{"type":"ping"}')
        await next_event(other, "pong")  # no stray error before the pong
    await client.send('{"type":"ping"}')
    await next_event(client, "pong")


async def test_audio_levels_flow(client):
    await client.send('{"type":"audio.start"}')
    level = await next_event(client, "audio.level")
    assert -120 <= level["db"] <= 0


async def test_events_broadcast_to_two_clients(server):
    async with await open_client(server) as a, await open_client(server) as b:
        await a.send('{"type":"audio.start"}')
        for c in (a, b):
            while True:
                msg = await next_event(c, "audio.state")
                if msg["running"]:
                    break
            assert msg["device"] == "Fake Speakers"


async def test_new_client_gets_current_audio_state(server):
    async with await open_client(server) as a:
        await a.send('{"type":"audio.start"}')
        while not (await next_event(a, "audio.state"))["running"]:
            pass
        async with await open_client(server) as b:
            await next_event(b, "engine.ready")
            state = await next_event(b, "audio.state")
            assert state["running"] is True and state["device"] == "Fake Speakers"


async def test_new_client_gets_current_record_state(server):
    """A UI that reconnects (e.g. after an engine restart) must not guess."""
    async with await open_client(server) as a:
        await a.send('{"type":"record.start"}')
        await next_event(a, "record.state", recording=True)
        async with await open_client(server) as b:
            assert [
                json.loads(await asyncio.wait_for(b.recv(), 5))["type"]
                for _ in range(3)
            ] == [
                "engine.ready",
                "audio.state",
                "record.state",
            ]
        async with await open_client(server) as c:
            rec = await next_event(c, "record.state")
            assert rec["recording"] is True and rec["seconds"] >= 0
        await a.send('{"type":"record.stop"}')
        await next_event(a, "record.saved")


async def test_record_start_without_listening_starts_capture(client, tmp_path):
    await client.send('{"type":"record.start","label":"t"}')
    while not (await next_event(client, "audio.state"))["running"]:
        pass
    await next_event(client, "audio.level")
    await asyncio.sleep(0.3)
    await client.send('{"type":"record.stop"}')
    saved = await next_event(client, "record.saved")
    assert saved["seconds"] > 0


async def test_listening_can_start_during_a_recording(client, stt):
    """Ctrl+Shift+L relies on it: the recording goes on, until listening stops."""
    stt.keys.set("soniox", "s-key")
    await client.send('{"type":"record.start"}')
    await next_event(client, "audio.state", running=True)
    await client.send('{"type":"audio.start"}')
    await next_event(client, "stt.state", state="live")
    await next_event(client, "record.state", recording=True)
    await client.send('{"type":"audio.stop"}')
    await next_event(client, "record.saved")


async def until_capture_stops(c) -> list[dict]:
    """The events up to the one that says so."""
    got: list[dict] = []
    async with asyncio.timeout(3):  # in all: the sound level never stops coming
        while True:
            got.append(json.loads(await c.recv()))
            if got[-1]["type"] == "audio.state" and not got[-1]["running"]:
                return got


async def test_capture_stops_after_a_recording_alone(server, stt):
    """Nothing else could stop it but to start the paid recognition first."""
    stt.keys.set("soniox", "s-key")
    stt.keys.set("anthropic", "a-key")
    async with await open_client(server) as a, await open_client(server) as b:
        await snapshot(a)
        await snapshot(b)
        await a.send('{"type":"record.start"}')
        await next_event(a, "audio.state", running=True)
        await a.send('{"type":"record.stop"}')
        for c in (a, b):
            kinds = [e["type"] for e in await until_capture_stops(c)]
            assert "record.saved" in kinds
            assert not {"session.started", "stt.state", "answers.state"} & set(kinds)
        assert "audio.level" not in "".join(await drain(a, 0.6))
    assert stt.connectors["soniox"].keys == []
    assert stt.llm.calls == []


async def test_capture_stops_after_a_recording_that_failed(tmp_path, stt):
    class FullDisk(WavRecorder):
        def write(self, pcm16k) -> None:
            raise RecordError("no space left")

    srv = make_server(tmp_path, stt, recorder=FullDisk(tmp_path))
    async with running(srv), await open_client(srv) as c:
        await snapshot(c)
        await c.send('{"type":"record.start"}')
        kinds = [e["type"] for e in await until_capture_stops(c)]
        assert "error" in kinds and "record.saved" not in kinds


async def test_recording_made_while_listening_leaves_it_on(client, stt):
    stt.keys.set("soniox", "s-key")
    await listen(client, stt)
    await client.send('{"type":"record.start"}')
    await next_event(client, "record.state", recording=True)
    await client.send('{"type":"record.stop"}')
    await next_event(client, "record.saved")
    later = [json.loads(m) for m in await drain(client, 0.8)]
    assert {e["type"] for e in later} == {"audio.level"}
    assert len(stt.open_streams()) == 1


async def test_listening_started_as_a_recording_ends_stays_on(server, stt):
    stt.keys.set("soniox", "s-key")
    async with await open_client(server) as a, await open_client(server) as b:
        await a.send('{"type":"record.start"}')
        await next_event(a, "audio.state", running=True)
        await a.send('{"type":"record.stop"}')
        await b.send('{"type":"audio.start"}')
        await next_event(b, "stt.state", state="live")
        await drain(b, 0.6)
        states = [e for e in map(json.loads, b.frames) if e["type"] == "audio.state"]
        assert states[-1]["running"] is True


@pytest.mark.parametrize("pause", ["at once", "after the capture has stopped"])
async def test_new_recording_after_a_recording_alone(client, pause):
    await client.send('{"type":"record.start"}')
    await next_event(client, "audio.state", running=True)
    await client.send('{"type":"record.stop"}')
    if pause != "at once":
        await until_capture_stops(client)
    await client.send('{"type":"record.start"}')
    await drain(client, 0.8)
    states = [e for e in map(json.loads, client.frames) if e["type"] == "audio.state"]
    assert states[-1]["running"] is True
    await client.send('{"type":"record.stop"}')
    assert (await next_event(client, "record.saved"))["seconds"] >= 0.7
    await until_capture_stops(client)


@pytest.mark.parametrize("how", ["shutdown", "cancelled"])
async def test_exit_while_the_capture_of_a_recording_closes(tmp_path, stt, how):
    closing = asyncio.Event()

    class SlowlyClosing(FakeAudioSource):
        async def close(self) -> None:
            closing.set()
            await asyncio.sleep(0.5)

    def source() -> AudioSource:
        return SlowlyClosing("A", [chunk()] * 200, delay_s=0.02)

    srv = make_server(tmp_path, stt, source=source)
    task = await serving(srv)
    async with await open_client(srv) as c:
        await c.send('{"type":"record.start"}')
        await next_event(c, "audio.state", running=True)
        await c.send('{"type":"record.stop"}')
        await asyncio.wait_for(closing.wait(), 5)
        if how == "shutdown":
            await asyncio.wait_for(srv.shutdown(), 1.9)
            await next_event(c, "audio.state", running=False)
        task.cancel()
        done, _ = await asyncio.wait({task}, timeout=2)
        assert done


async def test_audio_stop_saves_recording_before_stopping(client):
    await client.send('{"type":"audio.start"}')
    await client.send('{"type":"record.start"}')
    await next_event(client, "record.state", recording=True)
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


async def test_snapshot_on_connect_has_stt_keys_settings_history(stt):
    stt.keys.set("gladia", "g-key")
    stt.settings_path.write_text('{"stt_provider": "gladia"}', encoding="utf-8")
    # settings are read when the server starts: restart it on the prepared file
    srv = make_server(stt.tmp_path, stt)
    ready = asyncio.Event()
    task = asyncio.create_task(srv.serve(free_port(), on_listening=ready.set))
    try:
        await asyncio.wait_for(ready.wait(), 5)
        async with await open_client(srv) as c:
            events = await snapshot(c)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert tuple(e["type"] for e in events) == SNAPSHOT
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
        "verdicts": [],
    }
    assert events[5] == {
        "type": "settings.state",
        "stt_provider": "gladia",
        "stt_languages": ["ru", "uk", "en"],
        "answer_model": "claude-sonnet-5-5",
        "detector_model": "claude-haiku-5-5",
        "screen_model": "claude-sonnet-5-5",
        "overlay_size": "medium",
    }
    assert events[8] == {"type": "transcript.history", "items": []}


async def test_audio_start_opens_stt_stream_and_streams_transcript(server, stt):
    stt.keys.set("soniox", "s-key")
    async with await open_client(server) as c:
        await c.send('{"type":"audio.start"}')
        live = await next_event(c, "stt.state", state="live")
        assert live["source"] == "them" and live["provider"] == "soniox"
        soniox = stt.connectors["soniox"]
        assert soniox.keys == ["s-key"] and stt.connectors["gladia"].connects == 0
        (stream,) = soniox.streams
        await wait_for(lambda: len(stream.sent) > 0)  # captured audio reaches STT

        stream.push(SttUpdate(final="Привет", pending=" мир", lang="ru", end_ms=900))
        partial = await next_event(c, "transcript.partial")
        assert partial == {
            "type": "transcript.partial",
            "source": "them",
            "text": "Привет мир",
            "lang": "ru",
        }
        stream.push(SttUpdate(final=" мир", pending="", lang="ru", end_ms=1200))
        stream.push(SttEndpoint())
        final = await next_event(c, "transcript.final")
        assert final["source"] == "them" and final["text"] == "Привет мир"
        assert final["lang"] == "ru" and final["id"] == 1

        async with await open_client(
            server
        ) as late:  # a reconnecting UI gets the history
            history = await next_event(late, "transcript.history")
            assert history["items"] == [final]

        await c.send('{"type":"audio.stop"}')
        off = await next_event(c, "stt.state", state="off")
        assert off["provider"] is None
        assert stream.finished and stream.closed
        assert stt.open_streams() == []


async def test_audio_start_without_key_reports_no_key(server, stt):
    async with await open_client(server) as c:
        await c.send('{"type":"audio.start"}')
        err = await next_event(c, "error", code="STT_NO_KEY")
        assert err["details"] == {"provider": "soniox"}
        await next_event(c, "stt.state", state="off")
        assert stt.connectors["soniox"].connects == 0


async def test_keys_set_never_echoes_key(server, stt, caplog):
    secret = "SECRET-key-123"
    caplog.set_level(
        logging.INFO
    )  # the engine's level (websockets traces frames at DEBUG)
    async with await open_client(server) as a, await open_client(server) as b:
        await snapshot(a)
        await snapshot(b)
        await a.send(
            json.dumps(
                {"type": "keys.set", "provider": "soniox", "key": f"  {secret} \n"}
            )
        )
        for c in (a, b):  # everyone learns that a key exists, never the key
            assert await next_event(c, "keys.state") == {
                "type": "keys.state",
                "soniox": True,
                "gladia": False,
                "anthropic": False,
                "verdicts": [],
                "changed": "soniox",
            }
        assert stt.keys.get("soniox") == secret  # stored trimmed
        # malformed commands that carry the key must not echo it either
        await a.send(json.dumps({"type": "keys.set", "key": secret}))
        await next_event(a, "error", code="BAD_MESSAGE")
        await a.send(json.dumps({"type": "keys.set", "provider": "x", "key": secret}))
        await next_event(a, "error", code="BAD_MESSAGE")
        await a.send('{"type":"keys.check","provider":"soniox"}')
        await next_event(a, "keys.checked")
        await a.send('{"type":"audio.start"}')
        await next_event(a, "stt.state", state="live")
        await a.send('{"type":"audio.stop"}')
        await next_event(a, "stt.state", state="off")
        await a.send(
            json.dumps({"type": "keys.set", "provider": "soniox", "key": "   "})
        )
        assert (await next_event(a, "keys.state"))["soniox"] is False  # blank deletes
        assert stt.keys.get("soniox") is None
        await drain(a)
        await drain(b)
        seen = a.frames + b.frames  # every frame either client received
    assert sum('"BAD_MESSAGE"' in m for m in seen) == 2  # sanity: errors are in
    assert any('"keys.checked"' in m for m in seen)
    assert all(secret not in m for m in seen)
    assert caplog.records  # sanity: the engine did log
    assert all(secret not in r.getMessage() for r in caplog.records)


async def test_keys_checked_goes_only_to_requester(server, stt):
    stt.keys.set("soniox", "s-key")
    async with await open_client(server) as a, await open_client(server) as b:
        await snapshot(b)
        await a.send('{"type":"keys.check","provider":"soniox"}')
        assert await next_event(a, "keys.checked") == {
            "type": "keys.checked",
            "provider": "soniox",
            "ok": True,
        }
        assert stt.checked_keys == ["s-key"]
        await b.send('{"type":"ping"}')
        # what the key is worth is for everyone
        types = [json.loads(m)["type"] for m in await drain(b)]
        assert types == ["keys.state", "pong"]


async def test_keys_check_does_not_block_other_commands(server, stt):
    stt.keys.set("soniox", "s-key")
    stt.check_gate = asyncio.Event()
    async with await open_client(server) as a:
        await a.send('{"type":"keys.check","provider":"soniox"}')
        await a.send('{"type":"ping"}')
        await next_event(a, "pong")
        stt.check_gate.set()
        assert (await next_event(a, "keys.checked"))["ok"] is True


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
    async with await open_client(server) as a:
        await a.send('{"type":"keys.check","provider":"gladia"}')
        assert await next_event(a, "keys.checked") == {
            "type": "keys.checked",
            "provider": "gladia",
            "ok": False,
            "code": code,
        }


async def test_keys_check_without_key_or_in_time(server, stt):
    async with await open_client(server) as a:
        await a.send('{"type":"keys.check","provider":"soniox"}')
        checked = await next_event(a, "keys.checked")
        assert checked["ok"] is False and checked["code"] == "STT_NO_KEY"
        assert stt.checked_keys == []  # nothing to check
        stt.keys.set("soniox", "s-key")
        stt.check_gate = asyncio.Event()  # the provider never answers
        await a.send('{"type":"keys.check","provider":"soniox"}')
        checked = await next_event(a, "keys.checked")  # check_timeout_s=0.5
        assert checked["ok"] is False and checked["code"] == "STT_NETWORK"


async def test_settings_switch_reopens_stream(server, stt):
    stt.keys.set("soniox", "s-key")
    stt.keys.set("gladia", "g-key")
    async with await open_client(server) as a, await open_client(server) as b:
        await a.send('{"type":"audio.start"}')
        await next_event(a, "stt.state", state="live", provider="soniox")
        (old,) = stt.connectors["soniox"].streams
        await a.send('{"type":"settings.set","stt_provider":"gladia"}')
        for c in (a, b):
            await next_event(c, "settings.state", stt_provider="gladia")
        await next_event(a, "stt.state", state="live", provider="gladia")
        assert old.closed
        assert stt.connectors["gladia"].keys == ["g-key"]
        assert len(stt.open_streams()) == 1  # exactly one stream afterwards
        saved = json.loads(stt.settings_path.read_text("utf-8"))
        saved.pop("key_verdicts")  # see test_keys.py
        assert saved == {
            "stt_provider": "gladia",
            "stt_languages": ["ru", "uk", "en"],
            "answer_model": "claude-sonnet-5-5",
            "detector_model": "claude-haiku-5-5",
            "screen_model": "claude-sonnet-5-5",
            "overlay_size": "medium",
            "active_profile": None,
        }
        async with await open_client(server) as late:
            assert (await next_event(late, "settings.state"))[
                "stt_provider"
            ] == "gladia"
        await a.send('{"type":"audio.stop"}')
        await next_event(a, "stt.state", state="off")
        assert stt.open_streams() == []


async def test_settings_languages_only_saves_broadcasts_and_restarts(server, stt):
    stt.keys.set("soniox", "s-key")
    soniox = stt.connectors["soniox"]
    async with await open_client(server) as a, await open_client(server) as b:
        await a.send('{"type":"audio.start"}')
        await next_event(a, "stt.state", state="live", provider="soniox")
        (old,) = soniox.streams
        assert soniox.languages == [("ru", "uk", "en")]
        # sent out of order: stored and applied in the canonical order
        await a.send('{"type":"settings.set","stt_languages":["en","uk"]}')
        for c in (a, b):
            msg = await next_event(c, "settings.state", stt_languages=["uk", "en"])
            assert msg["stt_provider"] == "soniox"  # untouched
        await next_event(a, "stt.state", state="live", provider="soniox")
        assert old.closed
        assert soniox.languages == [("ru", "uk", "en"), ("uk", "en")]
        assert len(stt.open_streams()) == 1
        saved = json.loads(stt.settings_path.read_text("utf-8"))
        saved.pop("key_verdicts")  # see test_keys.py
        assert saved == {
            "stt_provider": "soniox",
            "stt_languages": ["uk", "en"],
            "answer_model": "claude-sonnet-5-5",
            "detector_model": "claude-haiku-5-5",
            "screen_model": "claude-sonnet-5-5",
            "overlay_size": "medium",
            "active_profile": None,
        }
        async with await open_client(server) as late:
            assert (await next_event(late, "settings.state"))["stt_languages"] == [
                "uk",
                "en",
            ]
        await a.send('{"type":"audio.stop"}')
        await next_event(a, "stt.state", state="off")


async def test_settings_same_languages_do_not_restart(server, stt):
    stt.keys.set("soniox", "s-key")
    async with await open_client(server) as a:
        await a.send('{"type":"audio.start"}')
        await next_event(a, "stt.state", state="live", provider="soniox")
        await a.send('{"type":"settings.set","stt_languages":["ru","uk","en"]}')
        await next_event(a, "settings.state")
        await a.send('{"type":"ping"}')
        await next_event(a, "pong")
        assert stt.connectors["soniox"].connects == 1


async def test_settings_provider_only_keeps_languages(server, stt):
    stt.settings_path.write_text(
        '{"stt_provider": "soniox", "stt_languages": ["uk"]}', encoding="utf-8"
    )
    srv = make_server(stt.tmp_path, stt)
    ready = asyncio.Event()
    task = asyncio.create_task(srv.serve(free_port(), on_listening=ready.set))
    try:
        await asyncio.wait_for(ready.wait(), 5)
        async with await open_client(srv) as a:
            await a.send('{"type":"settings.set","stt_provider":"gladia"}')
            msg = await next_event(a, "settings.state", stt_provider="gladia")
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
    async with await open_client(server) as a:
        await a.send('{"type":"audio.start"}')
        await next_event(a, "stt.state", state="live", provider="soniox")
        await a.send(payload)
        await next_event(a, "error", code="BAD_MESSAGE")
        await a.send('{"type":"ping"}')
        await next_event(a, "pong")
        assert stt.connectors["soniox"].connects == 1
        assert stt.settings_path.read_text("utf-8") == before


async def test_settings_set_when_not_listening_opens_nothing(server, stt):
    stt.keys.set("gladia", "g-key")
    async with await open_client(server) as a:
        await a.send('{"type":"settings.set","stt_provider":"gladia"}')
        await next_event(a, "settings.state", stt_provider="gladia")
        await a.send('{"type":"ping"}')
        await next_event(a, "pong")
    assert stt.connectors["gladia"].connects == 0


async def test_keys_set_restarts_stream_stopped_by_key(server, stt):
    async with await open_client(server) as a:
        await a.send('{"type":"audio.start"}')
        await next_event(a, "error", code="STT_NO_KEY")
        await next_event(a, "stt.state", state="off")
        await a.send('{"type":"keys.set","provider":"soniox","key":"s-key"}')
        await next_event(a, "stt.state", state="live", provider="soniox")
        assert stt.connectors["soniox"].keys == ["s-key"]

        # a rejected key stops the stream; a new key brings it back
        (stream,) = stt.connectors["soniox"].streams
        stream.fail(SttError("bad_key", "HTTP 401"))
        await next_event(a, "error", code="STT_BAD_KEY")
        await next_event(a, "stt.state", state="stopped")
        await a.send('{"type":"keys.set","provider":"soniox","key":"s-key-2"}')
        await next_event(a, "stt.state", state="live", provider="soniox")
        assert stt.connectors["soniox"].keys == ["s-key", "s-key-2"]
        assert len(stt.open_streams()) == 1

        # a key for the other provider does not touch the running stream
        await a.send('{"type":"keys.set","provider":"gladia","key":"g-key"}')
        await next_event(a, "keys.state", gladia=True)
        assert stt.connectors["soniox"].connects == 2
        assert stt.connectors["gladia"].connects == 0


async def test_deleting_active_key_stops_stream(server, stt):
    stt.keys.set("soniox", "s-key")
    async with await open_client(server) as a:
        await a.send('{"type":"audio.start"}')
        await next_event(a, "stt.state", state="live")
        (stream,) = stt.connectors["soniox"].streams
        await a.send('{"type":"keys.set","provider":"soniox","key":""}')
        err = await next_event(a, "error", code="STT_NO_KEY")
        assert err["details"] == {"provider": "soniox"}
        await next_event(a, "stt.state", state="off")
        assert stream.closed and stt.open_streams() == []
        rest = [json.loads(m) for m in await drain(a)]
        assert [m for m in rest if m["type"] == "error"] == []  # reported once
        # a new key brings the stream back
        await a.send('{"type":"keys.set","provider":"soniox","key":"s-key-2"}')
        await next_event(a, "stt.state", state="live")
        assert stt.connectors["soniox"].keys == ["s-key", "s-key-2"]


async def test_deleting_another_providers_key_changes_nothing(server, stt):
    stt.keys.set("soniox", "s-key")
    stt.keys.set("gladia", "g-key")
    async with await open_client(server) as a:
        await a.send('{"type":"audio.start"}')
        await next_event(a, "stt.state", state="live")
        await a.send('{"type":"keys.set","provider":"gladia","key":""}')
        await next_event(a, "keys.state", gladia=False)
        rest = [json.loads(m) for m in await drain(a)]
        assert [m for m in rest if m["type"] in ("error", "stt.state")] == []
        assert len(stt.open_streams()) == 1


async def test_keys_set_when_not_listening_opens_nothing(server, stt):
    async with await open_client(server) as a:
        await a.send('{"type":"keys.set","provider":"soniox","key":"s-key"}')
        await next_event(a, "keys.state", soniox=True)
    assert stt.connectors["soniox"].connects == 0


class BrokenKeyStore:
    """Credential Manager unavailable (no keyring backend)."""

    def get(self, provider: str) -> str | None:
        raise RuntimeError("no backend")

    def set(self, provider: str, key: str) -> None:
        raise RuntimeError("no backend")

    def delete(self, provider: str) -> None:
        raise RuntimeError("no backend")


@pytest.mark.parametrize("provider", ["soniox", "gladia", "anthropic"])
@pytest.mark.parametrize("key", ["SECRET", ""])
async def test_key_that_cannot_be_saved_or_deleted(tmp_path, stt, provider, key):
    """One code for all: it is neither the recognition nor an answer that failed."""
    stt.keys = BrokenKeyStore()  # type: ignore[assignment]
    async with running(make_server(tmp_path, stt)) as srv, await open_client(srv) as a:
        await snapshot(a)
        command = {"type": "keys.set", "provider": provider, "key": key}
        await a.send(json.dumps(command))
        await a.send('{"type":"ping"}')
        await next_event(a, "pong")
        errors = [m for m in map(json.loads, a.frames) if m["type"] == "error"]
        assert [(e["code"], e["details"]) for e in errors[-1:]] == [
            ("KEY_SAVE_FAILED", {"provider": provider})
        ]


async def test_key_store_failure_is_reported(tmp_path, stt, caplog):
    stt.keys = BrokenKeyStore()  # type: ignore[assignment]
    srv = make_server(tmp_path, stt)
    ready = asyncio.Event()
    task = asyncio.create_task(srv.serve(free_port(), on_listening=ready.set))
    try:
        await asyncio.wait_for(ready.wait(), 5)
        async with await open_client(srv) as a:
            await next_event(a, "settings.state")  # the snapshot still arrives
            await a.send('{"type":"keys.set","provider":"soniox","key":"SECRET"}')
            err = await next_event(a, "error", code="KEY_SAVE_FAILED")
            assert err["details"] == {"provider": "soniox"}
            assert "SECRET" not in json.dumps(err)
            await a.send('{"type":"keys.check","provider":"soniox"}')
            checked = await next_event(a, "keys.checked")
            assert checked == {
                "type": "keys.checked",
                "provider": "soniox",
                "ok": False,
                "code": "STT_FAILED",
            }
            await a.send('{"type":"ping"}')
            await next_event(a, "pong")
            frames = [json.loads(m) for m in a.frames]
            after_set = frames[frames.index(err) + 1 :]
            # one answer to the check, no extra error
            assert [m["type"] for m in after_set] == ["keys.checked", "pong"]
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert any("key" in r.getMessage() and r.exc_info for r in caplog.records)


async def test_key_read_failure_on_connect_still_sends_keys_state(tmp_path, stt):
    """The main window waits for keys.state: a broken key store must not leave it
    on «connecting» forever."""
    stt.keys = BrokenKeyStore()  # type: ignore[assignment]
    srv = make_server(tmp_path, stt)
    task = await serving(srv)
    try:
        async with await open_client(srv) as a:
            await next_event(a, "settings.state")
            events = [json.loads(m) for m in a.frames]
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    errors = [e for e in events if e["type"] == "error"]
    assert [e["code"] for e in errors] == ["STT_FAILED"]
    keys = [e for e in events if e["type"] == "keys.state"]
    none = {"soniox": False, "gladia": False, "anthropic": False}
    assert keys == [{"type": "keys.state", **none, "verdicts": []}]


async def test_audio_stop_stops_stt_when_capture_never_started(tmp_path, stt):
    """No output device: capture never runs, but the paid stream does; «Стоп» ends it."""

    def no_device() -> AudioSource:
        raise NoDevice("none")

    stt.keys.set("soniox", "s-key")
    srv = make_server(tmp_path, stt, source=no_device)
    task = await serving(srv)
    try:
        async with await open_client(srv) as c:
            await c.send('{"type":"audio.start"}')
            await next_event(c, "stt.state", state="live")
            (stream,) = stt.connectors["soniox"].streams
            assert srv._audio_state.running is False  # capture never started
            await c.send('{"type":"audio.stop"}')
            await next_event(c, "stt.state", state="off")
            assert stream.closed
            assert stt.open_streams() == []
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_key_set_by_another_client_meanwhile_keeps_the_stream(tmp_path, stt):
    """One client deletes the key, another saves a new one before the streams have
    been closed: there is a key, so nothing is closed or reported."""
    stt.keys.set("soniox", "s-key")
    async with running(make_server(tmp_path, stt)) as srv, await open_client(srv) as a:
        await a.send('{"type":"audio.start"}')
        await next_event(a, "stt.state", state="live")
        async with await open_client(srv) as b, srv._listen_lock:
            await snapshot(b)
            await a.send('{"type":"keys.set","provider":"soniox","key":""}')
            await next_event(b, "keys.state", soniox=False)
            await b.send('{"type":"keys.set","provider":"soniox","key":"s-key-2"}')
            await next_event(b, "keys.state", soniox=True)
        rest = [json.loads(m) for m in await drain(a)]
        assert [m for m in rest if m["type"] in ("error", "stt.state")] == []
        assert len(stt.open_streams()) == 1


async def test_deleted_key_is_reported_once_for_all_sources(tmp_path, stt, monkeypatch):
    monkeypatch.setattr(app, "TRANSCRIPT_SOURCES", ("them", "me"))
    stt.connectors["soniox"] = FakeSttConnector(answer_finish=False)  # slow to close
    stt.keys.set("soniox", "s-key")
    async with running(make_server(tmp_path, stt)) as srv, await open_client(srv) as a:
        await a.send('{"type":"audio.start"}')
        await next_event(a, "stt.state", source="them", state="live")
        await next_event(a, "stt.state", source="me", state="live")
        before = len(a.frames)
        started = asyncio.get_running_loop().time()
        await a.send('{"type":"keys.set","provider":"soniox","key":""}')
        await next_event(a, "stt.state", state="off")
        await next_event(a, "stt.state", state="off")
        assert asyncio.get_running_loop().time() - started < 2.5  # side by side
        assert sum('"STT_NO_KEY"' in m for m in a.frames[before:]) == 1
        await a.send('{"type":"keys.set","provider":"soniox","key":"s-key-2"}')
        await next_event(a, "stt.state", source="them", state="live")
        await next_event(a, "stt.state", source="me", state="live")


class SlowSettings(SettingsStore):
    """A write goes on until the test lets it finish."""

    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.saving = threading.Event()
        self.may_save = threading.Event()

    def save(self, s: Settings) -> None:
        self.saving.set()
        self.may_save.wait(20)
        super().save(s)


async def test_change_back_while_the_first_is_being_saved_wins(tmp_path, stt):
    settings = SlowSettings(stt.settings_path)
    async with (
        running(make_server(tmp_path, stt, settings_store=settings)) as srv,
        await open_client(srv) as a,
        await open_client(srv) as b,
    ):
        await a.send('{"type":"settings.set","overlay_size":"large"}')
        await wait_for(settings.saving.is_set)
        await b.send('{"type":"settings.set","overlay_size":"medium"}')  # as before
        await snapshot(b)
        await drain(b, 0.2)  # the server has seen it by now
        settings.may_save.set()
        await snapshot(a)
        for size in ("large", "medium"):
            await next_event(a, "settings.state", overlay_size=size)
        saved = json.loads(stt.settings_path.read_text("utf-8"))
        assert saved["overlay_size"] == "medium"


async def test_settings_changed_by_two_clients_at_once_keep_both(tmp_path, stt):
    async with (
        running(make_server(tmp_path, stt)) as srv,
        await open_client(srv) as a,
        await open_client(srv) as b,
    ):
        for size, lang in (("large", "uk"), ("small", "en"), ("medium", "ru")):
            await a.send(f'{{"type":"settings.set","overlay_size":"{size}"}}')
            await b.send(f'{{"type":"settings.set","stt_languages":["{lang}"]}}')
            both = {"overlay_size": size, "stt_languages": [lang]}
            for c in (a, b):
                await next_event(c, "settings.state", **both)
        saved = json.loads(stt.settings_path.read_text("utf-8"))
        assert (saved["overlay_size"], saved["stt_languages"]) == ("medium", ["ru"])
