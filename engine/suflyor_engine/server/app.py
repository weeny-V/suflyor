"""WebSocket server: token-checked, loopback-only, broadcasts engine events to all clients.

Listening («Слушать») runs audio capture and one TranscriptService per transcript source; the
captured audio feeds every service. Keys and settings commands touch the Credential Manager
and the settings file only through `asyncio.to_thread`. API keys never leave the key store:
events carry only whether a key exists and how a check went.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from http import HTTPStatus
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import numpy as np
from pydantic import BaseModel, RootModel, ValidationError
from websockets.asyncio.server import ServerConnection, serve
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

from suflyor_engine.adapters.storage.settings import (
    STT_LANGUAGES,
    Settings,
    SettingsStore,
)
from suflyor_engine.core.audio_service import AudioService, AudioSink
from suflyor_engine.core.recorder import RecordError
from suflyor_engine.core.stt_types import (
    KeyStore,
    Source,
    SttConnect,
    SttError,
    SttState,
    SttStream,
)
from suflyor_engine.core.transcript import Utterance
from suflyor_engine.core.transcript_service import (
    ERROR_CODES,
    HISTORY_SIZE,
    TranscriptService,
)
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
    KeysCheckCommand,
    KeysCheckedEvent,
    KeysSetCommand,
    KeysStateEvent,
    PingCommand,
    PongEvent,
    RecordSavedEvent,
    RecordStartCommand,
    RecordStateEvent,
    RecordStopCommand,
    SettingsSetCommand,
    SettingsStateEvent,
    SttStateEvent,
    TranscriptFinalEvent,
    TranscriptHistoryEvent,
    TranscriptPartialEvent,
)

log = logging.getLogger(__name__)

TICK_INTERVAL_S = 0.25
HOST = "127.0.0.1"
# the shell kills the engine 2 s after SHUTDOWN: closing STT, audio and the last
# deliveries to clients share this budget, leaving time to close the sockets
SHUTDOWN_FLUSH_S = 0.5
SHUTDOWN_BUDGET_S = 1.9
# on exit the provider gets less time for its last words: with a hung provider the
# streams close in ~1.0 s + close timeout, leaving margin below the 2 s kill
SHUTDOWN_FINISH_S = 1.0
MIN_FLUSH_S = 0.1
CHECK_TIMEOUT_S = 10.0
PROVIDERS = ("soniox", "gladia")
# Stage 3 is landing in steps: until the answer service handles them, these are the
# values settings.state reports and the Claude key is refused rather than stored.
DEFAULT_ANSWER_MODEL = "claude-sonnet-5-5"
DEFAULT_DETECTOR_MODEL = "claude-haiku-5-5"
DEFAULT_OVERLAY_SIZE = "medium"
# every source that gets its own transcript; the microphone ("me") comes in stage 3b
TRANSCRIPT_SOURCES: tuple[Source, ...] = ("them",)
# a stream that ended for one of these comes back when a new key is saved
KEY_PROBLEMS = frozenset({"STT_NO_KEY", "STT_BAD_KEY", "STT_NO_BALANCE"})

KeyCheck = Callable[[str], Awaitable[None]]


def _plain(value: Any) -> Any:
    """JSON-ready data: optional fields that are None are omitted, required
    nullable ones (audio.state `device`, stt.state `provider`, `lang`) stay null."""
    if isinstance(value, RootModel):
        return _plain(value.root)
    if isinstance(value, BaseModel):
        out: dict[str, Any] = {}
        for name, info in type(value).model_fields.items():
            v = getattr(value, name)
            if v is None and not info.is_required():
                continue
            out[name] = _plain(v)
        return out
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


def _dump(event: BaseModel) -> str:
    return json.dumps(_plain(event), ensure_ascii=False)


def _validation_debug(e: ValidationError) -> str:
    """Where and why a command is invalid, without echoing its values (a key, say)."""
    parts = [
        f"{'.'.join(str(x) for x in err['loc']) or 'message'}: {err['msg']}"
        for err in e.errors(include_input=False, include_url=False)
    ]
    return f"invalid message: {'; '.join(parts)}"[:300]


def _error(code: str, debug: str, details: dict | None = None) -> ErrorEvent:
    return ErrorEvent(
        type="error",
        code=ErrorCode(code),  # type: ignore[arg-type]
        details=ErrorDetails.model_validate(details) if details else None,
        debug=debug,
    )


def _final_event(u: Utterance) -> TranscriptFinalEvent:
    return TranscriptFinalEvent.model_validate(
        {
            "type": "transcript.final",
            "source": u.source,
            "id": u.id,
            "text": u.text,
            "lang": u.lang,
            "start_ms": u.start_ms,
            "end_ms": u.end_ms,
        }
    )


class _TranscriptRelay:
    """TranscriptSink of one source: forwards to every client and remembers the
    last stt.state (for new clients) and whether the stream ended over a key."""

    def __init__(self, server: EngineServer, source: Source) -> None:
        self._server = server
        self._source: Source = source
        self.state_event = self._state_event("off", None, None)
        self.key_problem = False

    def _state_event(
        self, state: SttState, provider: str | None, retry_in_s: float | None
    ) -> SttStateEvent:
        return SttStateEvent.model_validate(
            {
                "type": "stt.state",
                "source": self._source,
                "state": state,
                "provider": provider,
                "retry_in_s": retry_in_s,
            }
        )

    def partial(self, source: Source, text: str, lang: str | None) -> None:
        self._server.broadcast(
            TranscriptPartialEvent.model_validate(
                {
                    "type": "transcript.partial",
                    "source": source,
                    "text": text,
                    "lang": lang,
                }
            )
        )

    def final(self, u: Utterance, latency_ms: int) -> None:
        self._server.broadcast(_final_event(u))

    def stt_state(
        self,
        source: Source,
        state: SttState,
        provider: str | None,
        retry_in_s: float | None,
    ) -> None:
        if state in ("connecting", "live"):
            self.key_problem = False
        self.state_event = self._state_event(state, provider, retry_in_s)
        self._server.broadcast(self.state_event)

    def error(self, code: str, details: dict, debug: str) -> None:
        if code in KEY_PROBLEMS:
            self.key_problem = True
        self._server.error(code, details, debug)


# An `SttConnect` that also takes the call languages: `connector(key, languages=...)`.
SttConnector = Callable[..., Awaitable[SttStream]]


class EngineServer(AudioSink):
    def __init__(
        self,
        token: str,
        service_factory: Callable[[AudioSink], AudioService],
        version: str,
        *,
        key_store: KeyStore,
        settings_store: SettingsStore,
        connectors: Mapping[str, SttConnector],
        checkers: Mapping[str, KeyCheck],
        clock: Callable[[], float] = time.monotonic,
        check_timeout_s: float = CHECK_TIMEOUT_S,
    ) -> None:
        self._token = token
        self._version = version
        self._service = service_factory(self)
        self._keys = key_store
        self._settings_store = settings_store
        self._settings = Settings()  # loaded in serve()
        self._connectors = dict(connectors)
        self._checkers = dict(checkers)
        self._clock = clock
        self._check_timeout_s = check_timeout_s
        self._queues: set[asyncio.Queue[str]] = set()
        self._audio_state = AudioStateEvent(
            type="audio.state", running=False, device=None
        )
        self._relays: dict[Source, _TranscriptRelay] = {}
        self._transcripts: dict[Source, TranscriptService] = {}
        for source in TRANSCRIPT_SOURCES:
            relay = _TranscriptRelay(self, source)
            self._relays[source] = relay
            self._transcripts[source] = TranscriptService(
                source,
                self._connect_for,
                key_store,
                lambda: self._settings.stt_provider,
                relay,
                clock,
            )
        self._service.add_pcm_listener(self._on_pcm)
        # «Слушать» is on; changes to it and to the streams are serialized
        self._listening = False
        self._listen_lock = asyncio.Lock()
        self._closing = False  # shutdown() has begun: nothing opens a stream again
        self.port = 0

    # --- AudioSink: every event goes to all clients -------------------

    def level(self, db: float) -> None:
        self.broadcast(
            AudioLevelEvent(type="audio.level", db=max(-120.0, min(0.0, db)))
        )

    def state(self, running: bool, device: str | None) -> None:
        self._audio_state = AudioStateEvent(
            type="audio.state", running=running, device=device
        )
        self.broadcast(self._audio_state)

    def record_state(self, recording: bool, seconds: float) -> None:
        self.broadcast(
            RecordStateEvent(type="record.state", recording=recording, seconds=seconds)
        )

    def record_saved(self, path: Path, seconds: float) -> None:
        self.broadcast(
            RecordSavedEvent(type="record.saved", path=str(path), seconds=seconds)
        )

    def error(self, code: str, details: dict, debug: str) -> None:
        details = {k: v for k, v in details.items() if v is not None}
        self.broadcast(_error(code, debug, details))

    # --- listening: capture + speech recognition ------------------------

    def _connect_for(self, provider: str) -> SttConnect:
        connector = self._connectors[provider]

        async def connect(key: str) -> SttStream:
            # the languages are read at connect time: a restart picks up a new choice
            return await connector(key, languages=tuple(self._settings.stt_languages))

        return connect

    def _on_pcm(self, pcm: np.ndarray, now: float) -> None:
        for transcript in self._transcripts.values():
            transcript.feed(pcm, now)

    async def _start_listening(self) -> None:
        async with self._listen_lock:
            if self._closing:
                return
            self._listening = True
            await self._service.start()
            for transcript in self._transcripts.values():
                await transcript.start()

    async def _stop_listening(self) -> None:
        """Stop the streams (each within 2 s, side by side) and capture; an active
        recording is finished and saved."""
        async with self._listen_lock:
            self._listening = False
            results = await asyncio.gather(
                self._stop_transcripts(), self._service.stop(), return_exceptions=True
            )
        for result in results:
            if isinstance(result, BaseException):
                raise result

    async def _stop_transcripts(self, finish_timeout_s: float | None = None) -> None:
        results = await asyncio.gather(
            *(t.stop(finish_timeout_s) for t in self._transcripts.values()),
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, asyncio.CancelledError):
                raise result
            if isinstance(result, BaseException):
                log.error("could not stop a transcript", exc_info=result)

    async def _restart_transcripts(self) -> None:
        """The provider changed: close each stream and open it with the new one."""

        async def restart(transcript: TranscriptService) -> None:
            await transcript.stop()
            if self._listening:  # shutdown() may have begun meanwhile
                await transcript.start()

        async with self._listen_lock:
            if not self._listening:
                return
            results = await asyncio.gather(
                *(restart(t) for t in self._transcripts.values()),
                return_exceptions=True,
            )
        for result in results:
            if isinstance(result, BaseException):
                raise result

    async def _retry_after_key(self, provider: str) -> None:
        """A new key for the current provider revives streams that a key problem ended."""
        async with self._listen_lock:
            if not self._listening or provider != self._settings.stt_provider:
                return
            for source, transcript in self._transcripts.items():
                relay = self._relays[source]
                if relay.key_problem and transcript.state in ("off", "stopped"):
                    log.info("stt %s: new key saved, restarting the stream", source)
                    await transcript.start()

    async def _stop_after_key_deleted(self, provider: str) -> None:
        """The key of the provider in use is gone: close its streams, say so once."""
        async with self._listen_lock:
            if not self._listening or provider != self._settings.stt_provider:
                return
            for source, transcript in self._transcripts.items():
                if transcript.state in ("off", "stopped"):
                    continue  # already down; its own error was reported
                self._relays[source].error(
                    "STT_NO_KEY", {"provider": provider}, "the API key was deleted"
                )
                await transcript.stop()

    # --- keys and settings ----------------------------------------------

    async def _keys_state(self) -> KeysStateEvent:
        def read() -> dict[str, bool]:
            return {p: bool(self._keys.get(p)) for p in PROVIDERS}

        present = await asyncio.to_thread(read)
        return KeysStateEvent(type="keys.state", anthropic=False, **present)

    def _settings_state(self) -> SettingsStateEvent:
        return SettingsStateEvent.model_validate(
            {
                "type": "settings.state",
                "stt_provider": self._settings.stt_provider,
                "stt_languages": self._settings.stt_languages,
                "answer_model": DEFAULT_ANSWER_MODEL,
                "detector_model": DEFAULT_DETECTOR_MODEL,
                "overlay_size": DEFAULT_OVERLAY_SIZE,
            }
        )

    async def _set_key(
        self, provider: str, key: str, reply: Callable[[BaseModel], None]
    ) -> None:
        key = key.strip()
        try:
            if key:
                await asyncio.to_thread(self._keys.set, provider, key)
            else:
                await asyncio.to_thread(self._keys.delete, provider)
            state = await self._keys_state()
        except Exception as e:  # e.g. no keyring backend: keep serving
            log.exception("cannot save the %s key", provider)
            reply(
                _error(
                    "STT_FAILED",
                    f"cannot save the key: {type(e).__name__}",
                    {"provider": provider},
                )
            )
            return
        log.info("%s key %s", provider, "saved" if key else "deleted")
        self.broadcast(state)
        if key:
            await self._retry_after_key(provider)
        else:
            await self._stop_after_key_deleted(provider)

    async def _check_key(
        self, provider: str, reply: Callable[[BaseModel], None]
    ) -> None:
        def checked(code: str | None) -> None:
            reply(
                KeysCheckedEvent.model_validate(
                    {
                        "type": "keys.checked",
                        "provider": provider,
                        "ok": code is None,
                        "code": code,
                    }
                )
            )

        try:
            key = await asyncio.to_thread(self._keys.get, provider)
        except Exception:
            log.exception("cannot read the %s key", provider)
            checked("STT_FAILED")  # the answer to the check is the only reply
            return
        if not key:
            checked("STT_NO_KEY")
            return
        code: str | None = None
        try:
            async with asyncio.timeout(self._check_timeout_s):
                await self._checkers[provider](key)
        except TimeoutError:
            code = "STT_NETWORK"
        except SttError as e:
            code = ERROR_CODES[e.kind]
        except Exception:
            log.exception("%s key check failed unexpectedly", provider)
            code = "STT_FAILED"
        log.info("%s key check: %s", provider, code or "ok")
        checked(code)

    async def _set_settings(
        self,
        provider: str | None,
        languages: list[str] | None,
        reply: Callable[[BaseModel], None],
    ) -> None:
        if provider is None and languages is None:
            reply(
                _error(
                    "BAD_MESSAGE", "settings.set needs stt_provider or stt_languages"
                )
            )
            return
        if languages is not None:
            if len(set(languages)) != len(languages):
                reply(_error("BAD_MESSAGE", "stt_languages has duplicates"))
                return
            # canonical order, whatever order the client used
            languages = [x for x in STT_LANGUAGES if x in languages]
        new = replace(
            self._settings,
            stt_provider=provider or self._settings.stt_provider,
            stt_languages=languages or self._settings.stt_languages,
        )
        try:
            await asyncio.to_thread(self._settings_store.save, new)
        except Exception as e:
            log.exception("cannot save settings")
            reply(_error("STT_FAILED", f"cannot save settings: {type(e).__name__}"))
            return
        provider_changed = new.stt_provider != self._settings.stt_provider
        languages_changed = new.stt_languages != self._settings.stt_languages
        self._settings = new
        self.broadcast(self._settings_state())
        if provider_changed:
            log.info("stt provider set to %s", new.stt_provider)
        if languages_changed:
            log.info("stt languages set to %s", ",".join(new.stt_languages))
        if provider_changed or languages_changed:
            await self._restart_transcripts()

    # --- serving ------------------------------------------------------

    async def serve(
        self, port: int, on_listening: Callable[[], None] | None = None
    ) -> None:
        self.port = port
        ticker: asyncio.Task[None] | None = None
        try:
            try:
                self._settings = await asyncio.to_thread(self._settings_store.load)
            except Exception:
                log.exception("cannot load settings, using defaults")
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
            try:
                await self._stop_listening()  # a no-op after shutdown()
            except Exception:
                log.exception("could not stop listening")

    async def shutdown(self, flush_s: float = SHUTDOWN_FLUSH_S) -> None:
        """Before closing: close the speech streams, finish an active recording and
        stop capture, then wait (up to flush_s, within the shutdown budget) until
        clients got the resulting transcript/record/state events."""
        started = time.monotonic()  # the shell's deadline runs on real time
        # Not behind _listen_lock: a provider switch may hold it for a while, and the
        # recording must not wait for that. The streams' own locks keep them single,
        # and with _listening off no restart reopens one.
        self._closing = True
        self._listening = False
        results = await asyncio.gather(
            self._stop_transcripts(SHUTDOWN_FINISH_S),
            self._service.stop(),
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, RecordError):
                log.error("could not finish the recording on shutdown", exc_info=result)
            elif isinstance(result, BaseException):
                raise result
        left = SHUTDOWN_BUDGET_S - (time.monotonic() - started)
        flush_s = min(flush_s, max(MIN_FLUSH_S, left))
        queues = list(self._queues)
        if queues:
            try:
                await asyncio.wait_for(
                    asyncio.gather(*(q.join() for q in queues)), flush_s
                )
            except TimeoutError:
                log.warning("some clients did not take the last events in time")

    async def _tick_loop(self) -> None:
        while True:
            await asyncio.sleep(TICK_INTERVAL_S)
            try:
                await self._service.tick()
            except Exception:
                log.exception("tick failed")
            now = self._clock()
            for transcript in self._transcripts.values():
                try:
                    await transcript.tick(now)
                except Exception:
                    log.exception("transcript tick failed")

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

    def broadcast(self, event: BaseModel) -> None:
        data = _dump(event)
        for q in self._queues:
            q.put_nowait(data)

    def _history(self) -> TranscriptHistoryEvent:
        items = sorted(
            (u for t in self._transcripts.values() for u in t.history),
            key=lambda u: (u.start_ms, u.end_ms),
        )[-HISTORY_SIZE:]
        return TranscriptHistoryEvent(
            type="transcript.history", items=[_final_event(u) for u in items]
        )

    async def _handle(self, ws: ServerConnection) -> None:
        queue: asyncio.Queue[str] = asyncio.Queue()
        keys_events: list[BaseModel]
        try:
            keys_events = [await self._keys_state()]
        except Exception as e:  # e.g. no keyring backend: the rest still arrives
            log.exception("cannot read the saved keys")
            # the main window waits for a keys.state: it gets one with no key known
            keys_events = [
                _error("STT_FAILED", f"cannot read the keys: {type(e).__name__}"),
                KeysStateEvent(
                    type="keys.state", anthropic=False, **{p: False for p in PROVIDERS}
                ),
            ]
        # the snapshot is queued in one go, with no await before the queue joins
        # the broadcast: a client never misses an event or sees it out of order
        snapshot: list[BaseModel] = [
            EngineReadyEvent(type="engine.ready", version=self._version),
            self._audio_state,
            RecordStateEvent(
                type="record.state",
                recording=self._service.recording,
                seconds=self._service.record_seconds,
            ),
            *(relay.state_event for relay in self._relays.values()),
            *keys_events,
            self._settings_state(),
            self._history(),
        ]
        for event in snapshot:
            queue.put_nowait(_dump(event))
        self._queues.add(queue)
        sender = asyncio.create_task(self._send_loop(ws, queue))
        checks: set[asyncio.Task[None]] = set()
        try:
            async for raw in ws:
                await self._on_message(raw, queue, checks)
        except ConnectionClosed:
            pass
        finally:
            self._queues.discard(queue)
            for task in (sender, *checks):
                task.cancel()
            await asyncio.gather(sender, *checks, return_exceptions=True)

    @staticmethod
    async def _send_loop(ws: ServerConnection, queue: asyncio.Queue[str]) -> None:
        try:
            while True:
                data = await queue.get()
                try:
                    await ws.send(data)
                finally:
                    queue.task_done()  # shutdown() waits on queue.join()
        except ConnectionClosed:
            pass

    async def _on_message(
        self,
        raw: str | bytes,
        queue: asyncio.Queue[str],
        checks: set[asyncio.Task[None]],
    ) -> None:
        def reply(event: BaseModel) -> None:
            queue.put_nowait(_dump(event))

        try:
            cmd = Command.model_validate_json(raw).root
        except ValidationError as e:
            reply(_error("BAD_MESSAGE", _validation_debug(e)))
            return
        try:
            match cmd:
                case AudioStartCommand():
                    await self._start_listening()
                case AudioStopCommand():
                    await self._stop_listening()
                case KeysSetCommand() | KeysCheckCommand() if (
                    cmd.provider.root not in PROVIDERS
                ):
                    reply(_error("BAD_MESSAGE", f"{cmd.type} is not supported yet"))
                case KeysSetCommand():
                    await self._set_key(cmd.provider.root, cmd.key, reply)
                case KeysCheckCommand():
                    # a check may take seconds: the client's other commands go on
                    task = asyncio.create_task(
                        self._check_key(cmd.provider.root, reply)
                    )
                    checks.add(task)
                    task.add_done_callback(checks.discard)
                case SettingsSetCommand() if (
                    cmd.answer_model is not None
                    or cmd.detector_model is not None
                    or cmd.overlay_size is not None
                ):
                    reply(_error("BAD_MESSAGE", "this setting is not supported yet"))
                case SettingsSetCommand():
                    await self._set_settings(
                        cmd.stt_provider.root if cmd.stt_provider else None,
                        [x.root for x in cmd.stt_languages]
                        if cmd.stt_languages is not None
                        else None,
                        reply,
                    )
                case RecordStartCommand():
                    await self._service.start_recording(cmd.label)
                case RecordStopCommand():
                    self._service.stop_recording()  # broadcasts record.saved
                case PingCommand():
                    reply(PongEvent(type="pong"))
                case _:
                    reply(_error("BAD_MESSAGE", f"{cmd.type} is not supported yet"))
        except RecordError as e:
            reply(_error("RECORD_FAILED", str(e)))
        except Exception:
            log.exception("command %s failed", cmd.type)
            reply(_error("BAD_MESSAGE", f"command {cmd.type} failed"))
