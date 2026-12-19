"""A real EngineServer on a local port with everything outside it faked."""

from __future__ import annotations

import asyncio
import json
import socket
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from websockets.asyncio.client import ClientConnection, connect

from suflyor_engine.adapters.audio.base import AudioChunk, AudioSource
from suflyor_engine.adapters.audio.fake import FakeAudioSource
from suflyor_engine.adapters.llm.fake import FakeLlm
from suflyor_engine.adapters.screen.fake import FakeGrabber
from suflyor_engine.adapters.storage.keys import MemoryKeyStore
from suflyor_engine.adapters.storage.profiles import ProfileStore
from suflyor_engine.adapters.storage.settings import SettingsStore
from suflyor_engine.adapters.stt.fake import FakeSttConnector, FakeSttStream
from suflyor_engine.core.audio_service import AudioService, AudioSink
from suflyor_engine.core.llm_types import ImagePart
from suflyor_engine.core.recorder import WavRecorder
from suflyor_engine.core.stt_types import SttEndpoint, SttUpdate
from suflyor_engine.server.app import EngineServer

TOKEN = "secret"
# what every client gets first, in this order
SNAPSHOT = (
    "engine.ready",
    "audio.state",
    "record.state",
    "stt.state",
    "keys.state",
    "settings.state",
    "models.state",
    "profiles.state",
    "transcript.history",
    "answers.state",
    "answer.history",
)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def chunk() -> AudioChunk:
    return AudioChunk(np.full((1600, 2), 0.1, np.float32), 16000)


@dataclass
class Stt:
    """Fake speech recognition, key store, key checks, language model, screen and a
    folder of profiles behind the server."""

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
    llm: FakeLlm = field(default_factory=FakeLlm)
    grabber: FakeGrabber = field(
        default_factory=lambda: FakeGrabber(ImagePart("image/png", b"PICTURE"))
    )

    @property
    def settings_path(self) -> Path:
        return self.tmp_path / "settings.json"

    @property
    def profiles(self) -> ProfileStore:
        return ProfileStore(self.tmp_path / "profiles")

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


def speakers() -> AudioSource:
    return FakeAudioSource("Fake Speakers", [chunk()] * 200, delay_s=0.02)


def make_server(
    tmp_path: Path,
    stt: Stt,
    *,
    source: Callable[[], AudioSource] = speakers,
    recorder: WavRecorder | None = None,
    **kw: object,
) -> EngineServer:
    def factory(sink: AudioSink) -> AudioService:
        return AudioService(source, sink, recorder or WavRecorder(tmp_path))

    given: dict[str, Any] = {
        "key_store": stt.keys,
        "settings_store": SettingsStore(stt.settings_path),
        "connectors": dict(stt.connectors),
        "checkers": {p: stt.checker(p) for p in ("soniox", "gladia")},
        "llm": stt.llm,
        "grabber": stt.grabber,
        "profiles": stt.profiles,
        **kw,
    }
    return EngineServer(TOKEN, factory, "9.9.9", **given)


class RecordingConnection(ClientConnection):
    """A client that keeps every frame it receives (`frames`)."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.frames: list[str] = []

    async def recv(self, decode: bool | None = None) -> Any:  # pyright: ignore[reportIncompatibleMethodOverride]
        data = await super().recv(decode)
        self.frames.append(data if isinstance(data, str) else data.decode())
        return data


async def open_client(server: EngineServer) -> RecordingConnection:
    ws = await connect(
        f"ws://127.0.0.1:{server.port}/?token={TOKEN}",
        create_connection=RecordingConnection,
    )
    assert isinstance(ws, RecordingConnection)
    return ws


@asynccontextmanager
async def frozen_client(port: int, token: str) -> AsyncIterator[socket.socket]:
    """A window that hangs: it is connected and takes nothing after its first event."""
    loop = asyncio.get_running_loop()
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        sock.setblocking(False)
        await loop.sock_connect(sock, ("127.0.0.1", port))
        request = (
            f"GET /?token={token} HTTP/1.1\r\nHost: 127.0.0.1\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n"
        )
        await loop.sock_sendall(sock, request.encode())
        got = b""
        async with asyncio.timeout(5):
            while b"engine.ready" not in got:
                got += await loop.sock_recv(sock, 64)
        yield sock


async def make_backlog(c: ClientConnection, count: int) -> None:
    """`count` big events for every client, far more than the system buffers hold for
    one that does not read. Returns when `c` has got them."""
    for i in range(count):
        profile = {"id": None, "name": f"P{i}", "note": "n" * 4000, "mode": "all"}
        more = {"names": [], "answer_model": None}
        await c.send(json.dumps({"type": "profiles.save", **profile, **more}))
    last = 0
    while last < count:
        last = len((await next_event(c, "profiles.state"))["items"])


async def next_event(
    c: ClientConnection,
    type_: str,
    timeout: float = 5,  # noqa: ASYNC109 - test helper, the value feeds asyncio.timeout
    **fields: object,
) -> dict:
    """Next event of this type (and with these field values)."""

    async def go() -> dict:
        while True:
            msg = json.loads(await c.recv())
            if msg["type"] == type_ and all(
                k in msg and msg[k] == v for k, v in fields.items()
            ):
                return msg

    return await asyncio.wait_for(go(), timeout)


async def drain(c: ClientConnection, seconds: float = 0.3) -> list[str]:
    """Every raw message that arrives within `seconds`."""
    out: list[str] = []
    try:
        async with asyncio.timeout(seconds):
            while True:
                out.append(str(await c.recv()))
    except TimeoutError:
        pass
    return out


async def snapshot(c: ClientConnection) -> list[dict]:
    return [json.loads(await asyncio.wait_for(c.recv(), 5)) for _ in SNAPSHOT]


async def wait_for(cond, timeout: float = 5) -> None:  # noqa: ASYNC109 - test helper, the value feeds asyncio.timeout
    async with asyncio.timeout(timeout):
        while not cond():  # noqa: ASYNC110 - polls a plain callable, there is no event to await
            await asyncio.sleep(0.01)


async def serving(srv: EngineServer) -> asyncio.Task[None]:
    ready = asyncio.Event()
    # port 0: the system picks one, so that no other test process can take it first
    task = asyncio.create_task(srv.serve(0, on_listening=ready.set))
    await asyncio.wait_for(ready.wait(), 5)
    return task


@asynccontextmanager
async def running(srv: EngineServer) -> AsyncIterator[EngineServer]:
    task = await serving(srv)
    try:
        yield srv
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def listen(c: ClientConnection, stt: Stt) -> FakeSttStream:
    """Press «Слушать» and return the stream that recognizes the speech."""
    await c.send('{"type":"audio.start"}')
    await next_event(c, "stt.state", state="live")
    return stt.open_streams()[-1]


def say(stream: FakeSttStream, text: str) -> None:
    """A finished phrase of the other side."""
    stream.push(SttUpdate(final=text, pending="", lang="en", end_ms=900))
    stream.push(SttEndpoint())


def verdict(kind: str = "question", **over: object) -> dict[str, Any]:
    """What the question detector replies."""
    return {
        "verdict": kind,
        "question": "What is Docker?",
        "lang": "en",
        "reason": None,
        "addressee": None,
        "continues_previous": False,
        **over,
    }
