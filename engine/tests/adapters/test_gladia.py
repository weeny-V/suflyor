from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import httpx
import pytest
from websockets.asyncio.server import ServerConnection, serve

from suflyor_engine.adapters.stt.gladia import (
    GLADIA_API,
    check_gladia_key,
    connect_gladia,
)
from suflyor_engine.core.stt_types import SttEndpoint, SttError, SttErrorKind, SttUpdate

KEY = "gl-secret-key-123"
TOKEN = "sess-token-xyz"
TEST_SERVER_LOG = logging.getLogger("test-gladia-server")
TEST_SERVER_LOG.setLevel(logging.WARNING)

Scenario = Callable[[ServerConnection], Awaitable[None]]


@asynccontextmanager
async def gladia_server(scenario: Scenario) -> AsyncIterator[str]:
    async def handler(ws: ServerConnection) -> None:
        await scenario(ws)

    async with serve(handler, "127.0.0.1", 0, logger=TEST_SERVER_LOG) as server:
        port = server.sockets[0].getsockname()[1]
        yield f"ws://127.0.0.1:{port}/v2/live?token={TOKEN}"


def init_transport(
    ws_url: str, seen: list[httpx.Request] | None = None
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return httpx.Response(201, json={"id": "abc", "url": ws_url})

    return httpx.MockTransport(handler)


def status_transport(status: int) -> httpx.MockTransport:
    return httpx.MockTransport(lambda request: httpx.Response(status, json={}))


def transcript(
    text: str, start: float, end: float, *, final: bool, lang: str = "ru"
) -> str:
    return json.dumps(
        {
            "type": "transcript",
            "data": {
                "is_final": final,
                "utterance": {
                    "text": text,
                    "language": lang,
                    "start": start,
                    "end": end,
                },
            },
        }
    )


async def collect(events: AsyncIterator[object]) -> list[object]:
    return [ev async for ev in events]


async def _init_body_for(languages: tuple[str, ...] | None) -> dict:
    seen: list[httpx.Request] = []

    async def scenario(ws: ServerConnection) -> None:
        await ws.send(json.dumps({"type": "end_session"}))

    async with gladia_server(scenario) as url:
        transport = init_transport(url, seen)
        if languages is None:
            stream = await connect_gladia(KEY, transport=transport)
        else:
            stream = await connect_gladia(KEY, languages=languages, transport=transport)
        await collect(stream.events())
        await stream.close()
    return json.loads(seen[0].content)


async def test_init_body_carries_the_chosen_languages() -> None:
    body = await _init_body_for(("uk", "en"))
    assert body["language_config"] == {
        "languages": ["uk", "en"],
        "code_switching": True,
    }


async def test_init_body_single_language_turns_code_switching_off() -> None:
    body = await _init_body_for(("uk",))
    assert body["language_config"] == {"languages": ["uk"], "code_switching": False}


async def test_init_body_is_built_per_call() -> None:
    await _init_body_for(("uk",))
    assert (await _init_body_for(None))["language_config"] == {
        "languages": ["ru", "uk", "en"],
        "code_switching": True,
    }


async def test_init_uses_x_gladia_key_and_pcm_body() -> None:
    seen: list[httpx.Request] = []

    async def scenario(ws: ServerConnection) -> None:
        await ws.send(json.dumps({"type": "end_session"}))

    async with gladia_server(scenario) as url:
        stream = await connect_gladia(KEY, transport=init_transport(url, seen))
        await collect(stream.events())
        await stream.close()
    req = seen[0]
    assert req.method == "POST"
    assert str(req.url) == f"{GLADIA_API}/live"
    assert req.headers["x-gladia-key"] == KEY
    assert json.loads(req.content) == {
        "encoding": "wav/pcm",
        "bit_depth": 16,
        "sample_rate": 16000,
        "channels": 1,
        "language_config": {"languages": ["ru", "uk", "en"], "code_switching": True},
        "endpointing": 0.5,
        "messages_config": {"receive_partial_transcripts": True},
    }


async def test_audio_is_binary_frames() -> None:
    frames: list[str | bytes] = []
    got = asyncio.Event()

    async def scenario(ws: ServerConnection) -> None:
        frames.append(await ws.recv())
        frames.append(await ws.recv())
        got.set()
        await ws.wait_closed()

    async with gladia_server(scenario) as url:
        stream = await connect_gladia(KEY, transport=init_transport(url))
        await stream.send(b"\x01\x02")
        await stream.send(b"\x03")
        await asyncio.wait_for(got.wait(), 5)
        await stream.close()
    assert frames == [b"\x01\x02", b"\x03"]


async def test_partial_and_final_mapping() -> None:
    async def scenario(ws: ServerConnection) -> None:
        await ws.send(json.dumps({"type": "audio_chunk", "acknowledged": True}))
        await ws.send(transcript("при", 0.5, 0.9, final=False))
        await ws.send(json.dumps({"type": "speech_start", "data": {}}))
        await ws.send(transcript("привет", 0.5, 1.25, final=True, lang="uk"))
        await ws.send(json.dumps({"type": "end_session"}))

    async with gladia_server(scenario) as url:
        stream = await connect_gladia(KEY, transport=init_transport(url))
        events = await asyncio.wait_for(collect(stream.events()), 5)
        await stream.close()
    assert events == [
        SttUpdate(final="", pending="при", lang="ru", end_ms=None, start_ms=500),
        SttUpdate(final="привет", pending="", lang="uk", end_ms=1250, start_ms=500),
        SttEndpoint(),
    ]


async def test_finish_sends_stop_recording_and_waits_end_session() -> None:
    received: list[str | bytes] = []

    async def scenario(ws: ServerConnection) -> None:
        received.append(await ws.recv())
        await ws.send(transcript("хвост", 1.0, 2.0, final=True))
        await ws.send(json.dumps({"type": "end_session"}))
        await ws.wait_closed()

    async with gladia_server(scenario) as url:
        stream = await connect_gladia(KEY, transport=init_transport(url))
        task = asyncio.create_task(collect(stream.events()))
        await stream.finish()
        events = await asyncio.wait_for(task, 5)
        await stream.close()
    assert json.loads(received[0]) == {"type": "stop_recording"}
    assert events == [
        SttUpdate(final="хвост", pending="", lang="ru", end_ms=2000, start_ms=1000),
        SttEndpoint(),
    ]


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (401, "bad_key"),
        (403, "bad_key"),
        (402, "no_balance"),
        (429, "rate_limit"),
        (500, "network"),
        (503, "network"),
        (400, "failed"),
        (404, "failed"),
    ],
)
async def test_init_errors_map_to_kinds(status: int, kind: SttErrorKind) -> None:
    with pytest.raises(SttError) as info:
        await connect_gladia(KEY, transport=status_transport(status))
    assert info.value.kind == kind
    with pytest.raises(SttError) as info2:
        await check_gladia_key(KEY, transport=status_transport(status))
    assert info2.value.kind == kind
    assert KEY not in str(info.value) and KEY not in info.value.debug


async def test_init_transport_failures_are_network() -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach with {request.headers['x-gladia-key']}")

    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("t", request=request)

    for handler in (boom, slow):
        with pytest.raises(SttError) as info:
            await connect_gladia(KEY, transport=httpx.MockTransport(handler))
        assert info.value.kind == "network"
        assert KEY not in str(info.value) and KEY not in info.value.debug
    with pytest.raises(SttError) as info2:
        await check_gladia_key(KEY, transport=httpx.MockTransport(boom))
    assert info2.value.kind == "network"


async def test_init_value_error_is_not_a_bad_key() -> None:
    """Only a non-ASCII key is a key problem; another ValueError on the way is not."""

    def odd(request: httpx.Request) -> httpx.Response:
        raise ValueError("something odd on the way")

    for call in (connect_gladia, check_gladia_key):
        with pytest.raises(Exception) as info:
            await call(KEY, transport=httpx.MockTransport(odd))
        err = info.value
        assert not (isinstance(err, SttError) and err.kind == "bad_key")


async def test_malformed_init_response_is_failed() -> None:
    for body in (b"not json", json.dumps({"id": "x"}).encode(), b"[1]"):
        transport = httpx.MockTransport(
            lambda r, b=body: httpx.Response(201, content=b)
        )
        with pytest.raises(SttError) as info:
            await connect_gladia(KEY, transport=transport)
        assert info.value.kind == "failed"


async def test_check_key_ok_does_not_open_socket() -> None:
    seen: list[httpx.Request] = []
    # An unreachable ws URL: check must succeed without ever connecting to it.
    await check_gladia_key(KEY, transport=init_transport("ws://127.0.0.1:1/x", seen))
    assert len(seen) == 1
    assert seen[0].headers["x-gladia-key"] == KEY


async def test_ws_connect_failure_is_network_without_token() -> None:
    url = f"ws://127.0.0.1:1/v2/live?token={TOKEN}"
    with pytest.raises(SttError) as info:
        await connect_gladia(KEY, transport=init_transport(url))
    assert info.value.kind == "network"
    assert TOKEN not in str(info.value) and TOKEN not in info.value.debug


async def test_error_message_raises_stt_error() -> None:
    async def scenario(ws: ServerConnection) -> None:
        await ws.send(json.dumps({"type": "error", "data": {"code": 1}}))
        await ws.wait_closed()

    async with gladia_server(scenario) as url:
        stream = await connect_gladia(KEY, transport=init_transport(url))
        with pytest.raises(SttError) as info:
            await asyncio.wait_for(collect(stream.events()), 5)
        await stream.close()
    assert info.value.kind == "failed"


async def test_abnormal_close_is_network_error() -> None:
    async def scenario(ws: ServerConnection) -> None:
        await ws.close(code=1011)

    async with gladia_server(scenario) as url:
        stream = await connect_gladia(KEY, transport=init_transport(url))
        with pytest.raises(SttError) as info:
            await asyncio.wait_for(collect(stream.events()), 5)
        await stream.close()
    assert info.value.kind == "network"
    assert TOKEN not in info.value.debug


async def test_close_is_idempotent() -> None:
    async def scenario(ws: ServerConnection) -> None:
        await ws.wait_closed()

    async with gladia_server(scenario) as url:
        stream = await connect_gladia(KEY, transport=init_transport(url))
        await stream.close()
        await stream.close()


async def test_key_not_in_logs(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    errors: list[SttError] = []

    async def scenario(ws: ServerConnection) -> None:
        await ws.send(transcript("secret words", 0, 1, final=True))
        await ws.send(json.dumps({"type": "error", "data": {}}))
        await ws.wait_closed()

    async with gladia_server(scenario) as url:
        stream = await connect_gladia(KEY, transport=init_transport(url))
        try:
            await collect(stream.events())
        except SttError as err:
            errors.append(err)
        await stream.close()
    with pytest.raises(SttError) as info:
        await connect_gladia(KEY, transport=status_transport(401))
    errors.append(info.value)
    with pytest.raises(SttError) as info2:
        await connect_gladia(
            KEY, transport=init_transport(f"ws://127.0.0.1:1/?token={TOKEN}")
        )
    errors.append(info2.value)

    assert len(errors) == 3
    for err in errors:
        assert KEY not in str(err) and KEY not in err.debug
        assert TOKEN not in str(err) and TOKEN not in err.debug
    assert KEY not in caplog.text
    assert TOKEN not in caplog.text
    assert "secret words" not in caplog.text


async def test_non_ascii_key_is_bad_key_without_leak() -> None:
    bad = "абв-key"
    for call in (connect_gladia, check_gladia_key):
        with pytest.raises(SttError) as info:
            await call(bad, transport=init_transport("ws://127.0.0.1:1/x"))
        err = info.value
        assert err.kind == "bad_key"
        assert bad not in str(err) and bad not in err.debug
        assert (
            err.__cause__ is None
            and err.__context__ is None
            or (bad not in repr(err.__cause__) and bad not in repr(err.__context__))
        )
