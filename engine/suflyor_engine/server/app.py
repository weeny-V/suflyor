"""WebSocket server: token-checked, loopback-only, broadcasts audio events to all clients."""

from __future__ import annotations

import asyncio
import hmac
import logging
from collections.abc import Callable
from http import HTTPStatus
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from pydantic import BaseModel, ValidationError
from websockets.asyncio.server import ServerConnection, serve
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

from suflyor_engine.core.audio_service import AudioService, AudioSink
from suflyor_engine.core.recorder import RecordError
from suflyor_engine.server.protocol_models import (
    AudioLevelEvent,
    AudioStartCommand,
    AudioStateEvent,
    AudioStopCommand,
    Command,
    EngineReadyEvent,
    ErrorCode,
    ErrorDetails,
    ErrorEvent,
    PingCommand,
    PongEvent,
    RecordSavedEvent,
    RecordStartCommand,
    RecordStateEvent,
    RecordStopCommand,
)

log = logging.getLogger(__name__)

TICK_INTERVAL_S = 0.25
HOST = "127.0.0.1"


def _dump(event: BaseModel) -> str:
    # optional fields are omitted, but audio.state keeps its required `device: null`
    return event.model_dump_json(exclude_none=not isinstance(event, AudioStateEvent))


def _error(code: str, debug: str, details: dict | None = None) -> ErrorEvent:
    return ErrorEvent(
        type="error",
        code=ErrorCode(code),  # type: ignore[arg-type]
        details=ErrorDetails.model_validate(details) if details else None,
        debug=debug,
    )


class EngineServer(AudioSink):
    def __init__(
        self,
        token: str,
        service_factory: Callable[[AudioSink], AudioService],
        version: str,
    ) -> None:
        self._token = token
        self._version = version
        self._service = service_factory(self)
        self._queues: set[asyncio.Queue[str]] = set()
        self._audio_state = AudioStateEvent(
            type="audio.state", running=False, device=None
        )
        self.port = 0

    # --- AudioSink: every event goes to all clients -------------------

    def level(self, db: float) -> None:
        self._broadcast(
            AudioLevelEvent(type="audio.level", db=max(-120.0, min(0.0, db)))
        )

    def state(self, running: bool, device: str | None) -> None:
        self._audio_state = AudioStateEvent(
            type="audio.state", running=running, device=device
        )
        self._broadcast(self._audio_state)

    def record_state(self, recording: bool, seconds: float) -> None:
        self._broadcast(
            RecordStateEvent(type="record.state", recording=recording, seconds=seconds)
        )

    def record_saved(self, path: Path, seconds: float) -> None:
        self._broadcast(
            RecordSavedEvent(type="record.saved", path=str(path), seconds=seconds)
        )

    def error(self, code: str, details: dict, debug: str) -> None:
        details = {k: v for k, v in details.items() if v is not None}
        self._broadcast(_error(code, debug, details))

    # --- serving ------------------------------------------------------

    async def serve(
        self, port: int, on_listening: Callable[[], None] | None = None
    ) -> None:
        self.port = port
        ticker: asyncio.Task[None] | None = None
        try:
            async with serve(
                self._handle, HOST, port, process_request=self._check_token
            ) as server:
                if port == 0:
                    self.port = server.sockets[0].getsockname()[1]
                ticker = asyncio.create_task(self._tick_loop())
                log.info("engine listening on %s:%d", HOST, self.port)
                if on_listening:
                    on_listening()
                await asyncio.Event().wait()
        finally:
            if ticker:
                ticker.cancel()
                await asyncio.gather(ticker, return_exceptions=True)
            await self._service.stop()

    async def _tick_loop(self) -> None:
        while True:
            await asyncio.sleep(TICK_INTERVAL_S)
            try:
                await self._service.tick()
            except Exception:
                log.exception("tick failed")

    def _check_token(
        self, connection: ServerConnection, request: Request
    ) -> Response | None:
        query = parse_qs(urlsplit(request.path).query)
        given = query.get("token", [""])[0]
        if hmac.compare_digest(given.encode(), self._token.encode()):
            return None
        log.warning("rejected connection with bad token")
        return Response(
            HTTPStatus.UNAUTHORIZED.value, "Unauthorized", Headers(), b"unauthorized\n"
        )

    # --- per-client ---------------------------------------------------

    def _broadcast(self, event: BaseModel) -> None:
        data = _dump(event)
        for q in self._queues:
            q.put_nowait(data)

    async def _handle(self, ws: ServerConnection) -> None:
        queue: asyncio.Queue[str] = asyncio.Queue()
        queue.put_nowait(
            EngineReadyEvent(
                type="engine.ready", version=self._version
            ).model_dump_json()
        )
        queue.put_nowait(_dump(self._audio_state))
        queue.put_nowait(
            _dump(
                RecordStateEvent(
                    type="record.state",
                    recording=self._service.recording,
                    seconds=self._service.record_seconds,
                )
            )
        )
        self._queues.add(queue)
        sender = asyncio.create_task(self._send_loop(ws, queue))
        try:
            async for raw in ws:
                await self._on_message(raw, queue)
        except ConnectionClosed:
            pass
        finally:
            self._queues.discard(queue)
            sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)

    @staticmethod
    async def _send_loop(ws: ServerConnection, queue: asyncio.Queue[str]) -> None:
        try:
            while True:
                await ws.send(await queue.get())
        except ConnectionClosed:
            pass

    async def _on_message(self, raw: str | bytes, queue: asyncio.Queue[str]) -> None:
        def reply(event: BaseModel) -> None:
            queue.put_nowait(_dump(event))

        try:
            cmd = Command.model_validate_json(raw).root
        except ValidationError as e:
            reply(_error("BAD_MESSAGE", f"invalid message: {str(e)[:300]}"))
            return
        try:
            match cmd:
                case AudioStartCommand():
                    await self._service.start()
                case AudioStopCommand():
                    await self._service.stop()
                case RecordStartCommand():
                    await self._service.start_recording(cmd.label)
                case RecordStopCommand():
                    self._service.stop_recording()  # broadcasts record.saved
                case PingCommand():
                    reply(PongEvent(type="pong"))
        except RecordError as e:
            reply(_error("RECORD_FAILED", str(e)))
        except Exception:
            log.exception("command %s failed", cmd.type)
            reply(_error("BAD_MESSAGE", f"command {cmd.type} failed"))
