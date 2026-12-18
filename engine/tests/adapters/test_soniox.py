from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

import httpx
import pytest
from websockets.asyncio.server import ServerConnection, serve
from websockets.http11 import Request, Response

from suflyor_engine.adapters.stt.soniox import (
    SONIOX_API,
    SONIOX_WS_URL,
    check_soniox_key,
    connect_soniox,
)
from suflyor_engine.core.stt_types import SttEndpoint, SttError, SttErrorKind, SttUpdate

KEY = "sk-secret-key-123"
# The test server itself logs request headers at DEBUG; keep that out of the log under test.
TEST_SERVER_LOG = logging.getLogger("test-soniox-server")
TEST_SERVER_LOG.setLevel(logging.WARNING)


@dataclass
class Seen:
    headers: dict[str, str] = field(default_factory=dict)
    config: dict[str, object] = field(default_factory=dict)
    frames: list[str | bytes] = field(default_factory=list)


Scenario = Callable[[ServerConnection, Seen], Awaitable[None]]


@asynccontextmanager
async def soniox_server(scenario: Scenario) -> AsyncIterator[tuple[str, Seen]]:
    seen = Seen()

    async def handler(ws: ServerConnection) -> None:
        assert ws.request is not None
        seen.headers = {k.lower(): v for k, v in ws.request.headers.raw_items()}
        seen.config = json.loads(await ws.recv())
        await scenario(ws, seen)

    async with serve(handler, "127.0.0.1", 0, logger=TEST_SERVER_LOG) as server:
        port = server.sockets[0].getsockname()[1]
        yield f"ws://127.0.0.1:{port}", seen


def tok(
    text: str,
    start: int = 0,
    end: int = 0,
    *,
    final: bool = True,
    lang: str | None = "ru",
) -> dict[str, object]:
    return {
        "text": text,
        "start_ms": start,
        "end_ms": end,
        "is_final": final,
        "language": lang,
    }


async def collect(stream_events: AsyncIterator[object]) -> list[object]:
    return [ev async for ev in stream_events]


async def test_sends_bearer_header_and_config_without_api_key() -> None:
    async def scenario(ws: ServerConnection, seen: Seen) -> None:
        await ws.send(json.dumps({"tokens": [], "finished": True}))

    async with soniox_server(scenario) as (url, seen):
        stream = await connect_soniox(KEY, url=url)
        await collect(stream.events())
        await stream.close()
    assert seen.headers["authorization"] == f"Bearer {KEY}"
    assert "api_key" not in seen.config
    assert seen.config["model"] == "stt-rt-v6"
    assert seen.config["audio_format"] == "pcm_s16le"
    assert seen.config == {
        "model": "stt-rt-v6",
        "audio_format": "pcm_s16le",
        "sample_rate": 16000,
        "num_channels": 1,
        "language_hints": ["ru", "uk", "en"],
        "enable_language_identification": True,
        "enable_endpoint_detection": True,
        "max_endpoint_delay_ms": 1000,
    }
    assert SONIOX_WS_URL == "wss://stt-rt.soniox.com/transcribe-websocket"


async def test_config_carries_the_chosen_language_hints() -> None:
    async def scenario(ws: ServerConnection, seen: Seen) -> None:
        await ws.send(json.dumps({"tokens": [], "finished": True}))

    async with soniox_server(scenario) as (url, seen):
        stream = await connect_soniox(KEY, languages=("uk", "en"), url=url)
        await collect(stream.events())
        await stream.close()
    assert seen.config["language_hints"] == ["uk", "en"]
    assert seen.config["model"] == "stt-rt-v6"  # the rest is unchanged
    async with soniox_server(scenario) as (
        url,
        seen,
    ):  # nothing leaked into the next call
        stream = await connect_soniox(KEY, url=url)
        await collect(stream.events())
        await stream.close()
    assert seen.config["language_hints"] == ["ru", "uk", "en"]


async def test_audio_is_binary_frames() -> None:
    got = asyncio.Event()

    async def scenario(ws: ServerConnection, seen: Seen) -> None:
        seen.frames.append(await ws.recv())
        seen.frames.append(await ws.recv())
        got.set()
        await ws.wait_closed()

    async with soniox_server(scenario) as (url, seen):
        stream = await connect_soniox(KEY, url=url)
        await stream.send(b"\x01\x02")
        await stream.send(b"\x03\x04\x05")
        await asyncio.wait_for(got.wait(), 5)
        await stream.close()
    assert seen.frames == [b"\x01\x02", b"\x03\x04\x05"]


async def test_maps_tokens_to_updates_and_endpoint() -> None:
    async def scenario(ws: ServerConnection, seen: Seen) -> None:
        await ws.send(json.dumps({"tokens": [], "total_audio_proc_ms": 10}))
        await ws.send(
            json.dumps(
                {
                    "tokens": [
                        tok("При", 100, 200),
                        tok("вет", 200, 300),
                        tok(" wor", 300, 400, final=False, lang="en"),
                        tok("ld", 400, 450, final=False, lang="en"),
                    ]
                }
            )
        )
        await ws.send(
            json.dumps({"tokens": [tok(" world", 300, 500, lang="en"), tok("<end>")]})
        )
        await ws.send(
            json.dumps({"tokens": [tok("only pending", 700, 900, final=False)]})
        )
        await ws.send(json.dumps({"tokens": [], "finished": True}))

    async with soniox_server(scenario) as (url, _):
        stream = await connect_soniox(KEY, url=url)
        events = await collect(stream.events())
        await stream.close()
    assert events == [
        SttUpdate(
            final="Привет", pending=" world", lang="en", end_ms=300, start_ms=100
        ),
        SttUpdate(final=" world", pending="", lang="en", end_ms=500, start_ms=300),
        SttEndpoint(),
        SttUpdate(
            final="", pending="only pending", lang="ru", end_ms=None, start_ms=700
        ),
    ]


async def test_finish_sends_empty_text_frame_and_waits_finished() -> None:
    async def scenario(ws: ServerConnection, seen: Seen) -> None:
        seen.frames.append(await ws.recv())
        await ws.send(json.dumps({"tokens": [tok("bye", 0, 10)]}))
        await ws.send(json.dumps({"tokens": [], "finished": True}))
        await ws.wait_closed()

    async with soniox_server(scenario) as (url, seen):
        stream = await connect_soniox(KEY, url=url)
        events: list[object] = []

        async def drain() -> None:
            events.extend(await collect(stream.events()))

        task = asyncio.create_task(drain())
        await stream.finish()
        await asyncio.wait_for(task, 5)
        await stream.close()
    assert seen.frames == [""]
    assert events == [
        SttUpdate(final="bye", pending="", lang="ru", end_ms=10, start_ms=0)
    ]


@pytest.mark.parametrize(
    ("error_type", "kind"),
    [
        ("unauthenticated", "bad_key"),
        ("permission_denied", "bad_key"),
        ("organization_balance_exhausted", "no_balance"),
        ("project_monthly_budget_exhausted", "no_balance"),
        ("organization_monthly_budget_exhausted", "no_balance"),
        ("limit_exceeded", "rate_limit"),
        ("max_concurrent_connections_reached", "rate_limit"),
        ("request_timeout", "network"),
        ("max_duration_reached", "network"),
        ("service_unavailable", "network"),
        ("something_new", "failed"),
    ],
)
async def test_error_types_map_to_kinds(error_type: str, kind: SttErrorKind) -> None:
    async def scenario(ws: ServerConnection, seen: Seen) -> None:
        await ws.send(
            json.dumps(
                {"error_code": 400, "error_type": error_type, "error_message": "x"}
            )
        )
        await ws.wait_closed()

    async with soniox_server(scenario) as (url, _):
        stream = await connect_soniox(KEY, url=url)
        with pytest.raises(SttError) as info:
            await collect(stream.events())
        await stream.close()
    assert info.value.kind == kind
    assert KEY not in str(info.value)


@pytest.mark.parametrize(
    ("error_code", "kind"),
    [
        (401, "bad_key"),
        (403, "bad_key"),
        (402, "no_balance"),
        (429, "rate_limit"),
        (503, "network"),
        (400, "failed"),
        ("401", "bad_key"),
        (None, "failed"),
    ],
)
async def test_unknown_error_type_falls_back_to_error_code(
    error_code: object, kind: SttErrorKind
) -> None:
    async def scenario(ws: ServerConnection, seen: Seen) -> None:
        await ws.send(
            json.dumps(
                {
                    "error_code": error_code,
                    "error_type": "brand_new_type",
                    "error_message": "x",
                }
            )
        )
        await ws.wait_closed()

    async with soniox_server(scenario) as (url, _):
        stream = await connect_soniox(KEY, url=url)
        with pytest.raises(SttError) as info:
            await collect(stream.events())
        await stream.close()
    assert info.value.kind == kind


async def test_known_error_type_wins_over_error_code() -> None:
    async def scenario(ws: ServerConnection, seen: Seen) -> None:
        await ws.send(json.dumps({"error_code": 401, "error_type": "limit_exceeded"}))
        await ws.wait_closed()

    async with soniox_server(scenario) as (url, _):
        stream = await connect_soniox(KEY, url=url)
        with pytest.raises(SttError) as info:
            await collect(stream.events())
        await stream.close()
    assert info.value.kind == "rate_limit"


async def test_abnormal_close_is_network() -> None:
    async def scenario(ws: ServerConnection, seen: Seen) -> None:
        await ws.close(code=1011)

    async with soniox_server(scenario) as (url, _):
        stream = await connect_soniox(KEY, url=url)
        with pytest.raises(SttError) as info:
            await collect(stream.events())
        await stream.close()
    assert info.value.kind == "network"


async def test_handshake_rejected_401_is_bad_key() -> None:
    def process_request(
        connection: ServerConnection, request: Request
    ) -> Response | None:
        return connection.respond(401, "nope\n")

    async def handler(ws: ServerConnection) -> None:
        return None

    async with serve(
        handler, "127.0.0.1", 0, process_request=process_request
    ) as server:
        port = server.sockets[0].getsockname()[1]
        with pytest.raises(SttError) as info:
            await connect_soniox(KEY, url=f"ws://127.0.0.1:{port}")
    assert info.value.kind == "bad_key"
    assert KEY not in str(info.value) and KEY not in info.value.debug


async def test_server_handshake_fault_is_network_not_bad_key() -> None:
    """A broken handshake answer (proxy, server bug) is no verdict on the key."""

    async def handle(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        await reader.readuntil(b"\r\n\r\n")
        writer.write(
            b"HTTP/1.1 101 Switching Protocols\r\n"
            b"Upgrade: websocket\r\nConnection: Upgrade\r\n"
            b"Sec-WebSocket-Accept: not-the-right-value\r\n\r\n"
        )
        await writer.drain()
        await reader.read()  # until the client gives up and closes
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    async with server:
        port = server.sockets[0].getsockname()[1]
        with pytest.raises(SttError) as info:
            await connect_soniox(KEY, url=f"ws://127.0.0.1:{port}")
    assert info.value.kind == "network"
    assert KEY not in str(info.value) and KEY not in info.value.debug


async def test_connection_refused_is_network() -> None:
    with pytest.raises(SttError) as info:
        await connect_soniox(KEY, url="ws://127.0.0.1:1")
    assert info.value.kind == "network"
    assert KEY not in str(info.value) and KEY not in info.value.debug


async def test_close_is_idempotent_and_ends_events() -> None:
    async def scenario(ws: ServerConnection, seen: Seen) -> None:
        await ws.wait_closed()

    async with soniox_server(scenario) as (url, _):
        stream = await connect_soniox(KEY, url=url)
        task = asyncio.create_task(collect(stream.events()))
        await asyncio.sleep(0.05)
        await stream.close()
        await stream.close()
        assert await asyncio.wait_for(task, 5) == []


def _mock(status: int, seen: list[httpx.Request] | None = None) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return httpx.Response(status, json={"models": []})

    return httpx.MockTransport(handler)


async def test_check_key_ok_sends_bearer_to_models() -> None:
    seen: list[httpx.Request] = []
    await check_soniox_key(KEY, transport=_mock(200, seen))
    assert str(seen[0].url) == f"{SONIOX_API}/models"
    assert seen[0].headers["authorization"] == f"Bearer {KEY}"


async def test_check_key_401_is_bad_key() -> None:
    with pytest.raises(SttError) as info:
        await check_soniox_key(KEY, transport=_mock(401))
    assert info.value.kind == "bad_key"


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (401, "bad_key"),
        (403, "bad_key"),
        (402, "no_balance"),
        (429, "rate_limit"),
        (500, "network"),
        (503, "network"),
        (404, "failed"),
    ],
)
async def test_check_key_status_mapping(status: int, kind: SttErrorKind) -> None:
    with pytest.raises(SttError) as info:
        await check_soniox_key(KEY, transport=_mock(status))
    assert info.value.kind == kind


async def test_check_key_transport_errors_are_network() -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(
            f"cannot reach with {request.headers['authorization']}"
        )

    with pytest.raises(SttError) as info:
        await check_soniox_key(KEY, transport=httpx.MockTransport(boom))
    assert info.value.kind == "network"
    assert KEY not in str(info.value) and KEY not in info.value.debug

    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("t", request=request)

    with pytest.raises(SttError) as info2:
        await check_soniox_key(KEY, transport=httpx.MockTransport(slow))
    assert info2.value.kind == "network"


async def test_key_not_in_logs(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    errors: list[SttError] = []

    async def scenario(ws: ServerConnection, seen: Seen) -> None:
        await ws.send(json.dumps({"tokens": [tok("secret words", 0, 5)]}))
        await ws.send(json.dumps({"error_code": 401, "error_type": "unauthenticated"}))
        await ws.wait_closed()

    async with soniox_server(scenario) as (url, _):
        stream = await connect_soniox(KEY, url=url)
        try:
            await collect(stream.events())
        except SttError as err:
            errors.append(err)
        await stream.close()
    with pytest.raises(SttError) as info:
        await check_soniox_key(KEY, transport=_mock(401))
    errors.append(info.value)
    with pytest.raises(SttError) as info2:
        await connect_soniox(KEY, url="ws://127.0.0.1:1")
    errors.append(info2.value)

    assert len(errors) == 3
    for err in errors:
        assert KEY not in str(err) and KEY not in err.debug
    assert KEY not in caplog.text
    assert "secret words" not in caplog.text


async def test_non_ascii_key_is_bad_key_without_leak() -> None:
    bad = "абв-key"
    errors: list[SttError] = []

    async def scenario(ws: ServerConnection, seen: Seen) -> None:
        await ws.wait_closed()

    async with soniox_server(scenario) as (url, _):
        with pytest.raises(SttError) as info:
            await connect_soniox(bad, url=url)
    errors.append(info.value)
    with pytest.raises(SttError) as info2:
        await check_soniox_key(bad, transport=_mock(200))
    errors.append(info2.value)
    for err in errors:
        assert err.kind == "bad_key"
        assert bad not in str(err) and bad not in err.debug
        assert err.__cause__ is None and err.__context__ is None
