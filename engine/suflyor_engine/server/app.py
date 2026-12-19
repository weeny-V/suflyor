"""WebSocket server: token-checked, loopback-only, broadcasts engine events to all clients.

Listening («Слушать») runs audio capture and one TranscriptService per transcript source; the
captured audio feeds every service. What it recognizes also goes to the answer service
(`server/answers.py`); profiles are in `server/profiles.py`. Keys and settings commands touch
the Credential Manager and the settings file only through `asyncio.to_thread`. API keys never
leave the key store: events carry only whether a key exists and how a check went.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import time
from collections.abc import Awaitable, Callable, Coroutine, Mapping
from dataclasses import replace
from http import HTTPStatus
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import numpy as np
from pydantic import BaseModel, ValidationError
from websockets.asyncio.server import ServerConnection, serve
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

from suflyor_engine.adapters.storage.profiles import ProfileStore
from suflyor_engine.adapters.storage.settings import (
    STT_LANGUAGES,
    Settings,
    SettingsNotSaved,
    SettingsStore,
)
from suflyor_engine.core.answer_errors import log_crash
from suflyor_engine.core.audio_service import AudioService, AudioSink
from suflyor_engine.core.llm_types import LlmClient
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
from suflyor_engine.server.answers import AnswersController
from suflyor_engine.server.client import SEND_TIMEOUT_S, Client, flush
from suflyor_engine.server.events import (
    Send,
    dump,
    final_event,
    make_error,
    validation_debug,
)
from suflyor_engine.server.profiles import ProfilesController
from suflyor_engine.server.protocol_models import (
    AnswerLastCommand,
    AudioLevelEvent,
    AudioStartCommand,
    AudioStateEvent,
    AudioStopCommand,
    Command,
    EngineReadyEvent,
    KeysCheckCommand,
    KeysCheckedEvent,
    KeysSetCommand,
    KeysStateEvent,
    ModelsRefreshCommand,
    PingCommand,
    PongEvent,
    RecordSavedEvent,
    RecordStartCommand,
    RecordStateEvent,
    RecordStopCommand,
    SessionStartedEvent,
    SettingsSetCommand,
    SettingsStateEvent,
    SttStateEvent,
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
CLIENT_CLOSE_TIMEOUT_S = 0.1  # for a client to answer the closing of its connection
CHECK_TIMEOUT_S = 10.0
# a file of a profile comes as one message: 20 MB in base64
MAX_MESSAGE_BYTES = 30 * 1024 * 1024
CLAUDE = "anthropic"
PROVIDERS = ("soniox", "gladia", CLAUDE)
# every source that gets its own transcript; the microphone ("me") comes in stage 3b
TRANSCRIPT_SOURCES: tuple[Source, ...] = ("them",)
# a stream that ended for one of these comes back when a new key is saved
KEY_PROBLEMS = frozenset({"STT_NO_KEY", "STT_BAD_KEY", "STT_NO_BALANCE"})

KeyCheck = Callable[[str], Awaitable[None]]


class _UnusableModel(Exception):
    """Its message is the name of the setting."""


class _TranscriptRelay:
    """TranscriptSink of one source: forwards to every client and to the answer
    service, remembers the last stt.state (for new clients) and whether the stream
    ended over a key."""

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
        self._server.answers.service.partial(source)

    def final(self, u: Utterance, latency_ms: int) -> None:
        self._server.broadcast(final_event(u))
        try:
            self._server.answers.service.final(u, latency_ms)
        except Exception as e:  # a bug there must not stop the recognition
            log_crash("answer service", e)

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
        llm: LlmClient,
        profiles: ProfileStore,
        clock: Callable[[], float] = time.monotonic,
        check_timeout_s: float = CHECK_TIMEOUT_S,
        send_timeout_s: float = SEND_TIMEOUT_S,
    ) -> None:
        self._token = token
        self._version = version
        self._service = service_factory(self)
        self._keys = key_store
        self._settings_store = settings_store
        self._settings = Settings()  # loaded in serve()
        self._settings_lock = asyncio.Lock()
        self._keys_lock = asyncio.Lock()
        self._connectors = dict(connectors)
        self._checkers = dict(checkers)
        self._clock = clock
        self._check_timeout_s = check_timeout_s
        self._send_timeout_s = send_timeout_s
        self._clients: set[Client] = set()
        self._audio_state = AudioStateEvent(
            type="audio.state", running=False, device=None
        )
        self._profiles = ProfilesController(
            profiles,
            self.broadcast,
            save_selection=lambda id: self._change_settings(active_profile=id),
            active_changed=lambda: self.answers.config_changed(),
        )
        self.answers = AnswersController(
            llm,
            key_store,
            lambda: self._settings,
            lambda: self._profiles.active,
            self.broadcast,
            clock,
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
        self.broadcast(make_error(code, debug, details))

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
            if not self._listening:
                # a clean sheet, here and at the clients: no await in between
                for transcript in self._transcripts.values():
                    transcript.clear_history()
                self.broadcast(SessionStartedEvent(type="session.started"))
                self._listening = True
                await self.answers.start()
                if self._closing:
                    return
            await self._service.start()
            for transcript in self._transcripts.values():
                await transcript.start()

    async def _stop_listening(self) -> None:
        """Stop the streams (each within 2 s, side by side) and capture; an active
        recording is finished and saved."""
        async with self._listen_lock:
            self._listening = False
            # first: the last words of the streams must not be answered
            await self.answers.service.stop()
            results = await asyncio.gather(
                self._stop_transcripts(), self._service.stop(), return_exceptions=True
            )
        for result in results:
            if isinstance(result, BaseException):
                raise result

    async def _stop_idle_capture(self) -> None:
        """Capture runs for listening or a recording, and stops when neither needs it.
        Called on every tick, not by `record.stop`: a recording also ends by itself when
        it cannot be written, and one that is started anew at once loses no sound."""

        def idle() -> bool:
            service = self._service
            return service.capturing and not service.recording and not self._listening

        if self._listen_lock.locked() or not idle():
            return  # being turned on or off just now: the next tick will see
        async with self._listen_lock:
            if idle():
                await self._service.stop()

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
            running: list[Source] = [
                source
                for source, transcript in self._transcripts.items()
                if transcript.state not in ("off", "stopped")
            ]  # the others are already down, and their own errors were reported
            # another client may have saved a new key while this waited for the lock
            if not running or await asyncio.to_thread(self._keys.get, provider):
                return
            for source in running:
                self._relays[source].key_problem = True
            self.error("STT_NO_KEY", {"provider": provider}, "the API key was deleted")
            await self._stop_transcripts()

    # --- keys and settings ----------------------------------------------

    async def _keys_state(self) -> KeysStateEvent:
        def read() -> dict[str, bool]:
            return {p: bool(self._keys.get(p)) for p in PROVIDERS}

        present = await asyncio.to_thread(read)
        return KeysStateEvent(type="keys.state", **present)

    def _settings_state(self) -> SettingsStateEvent:
        return SettingsStateEvent.model_validate(
            {
                "type": "settings.state",
                "stt_provider": self._settings.stt_provider,
                "stt_languages": self._settings.stt_languages,
                "answer_model": self._settings.answer_model,
                "detector_model": self._settings.detector_model,
                "overlay_size": self._settings.overlay_size,
            }
        )

    async def _set_key(self, provider: str, key: str, reply: Send) -> None:
        key = key.strip()
        try:
            async with self._keys_lock:  # the last event tells the final state
                if key:
                    await asyncio.to_thread(self._keys.set, provider, key)
                else:
                    await asyncio.to_thread(self._keys.delete, provider)
                self.broadcast(await self._keys_state())
        except Exception as e:  # e.g. no keyring backend: keep serving
            log.exception("cannot save the %s key", provider)
            reply(
                make_error(
                    "KEY_SAVE_FAILED",
                    f"cannot save the key: {type(e).__name__}",
                    {"provider": provider},
                )
            )
            return
        log.info("%s key %s", provider, "saved" if key else "deleted")
        if provider == CLAUDE:
            await self.answers.key_changed(saved=bool(key))
        elif key:
            await self._retry_after_key(provider)
        else:
            await self._stop_after_key_deleted(provider)

    async def _check_key(self, provider: str, reply: Send) -> None:
        if provider == CLAUDE:
            code = await self.answers.check_key()
        else:
            code = await self._check_stt_key(provider)
        log.info("%s key check: %s", provider, code or "ok")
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

    async def _check_stt_key(self, provider: str) -> str | None:
        """The error code, or None if the provider accepts the key."""
        try:
            key = await asyncio.to_thread(self._keys.get, provider)
        except Exception:
            log.exception("cannot read the %s key", provider)
            return "STT_FAILED"
        if not key:
            return "STT_NO_KEY"
        try:
            async with asyncio.timeout(self._check_timeout_s):
                await self._checkers[provider](key)
        except TimeoutError:
            return "STT_NETWORK"
        except SttError as e:
            return ERROR_CODES[e.kind]
        except Exception:
            log.exception("%s key check failed unexpectedly", provider)
            return "STT_FAILED"
        return None

    async def _refresh_models(self, reply: Send) -> None:
        if (code := await self.answers.refresh_models()) is not None:
            reply(make_error(code, "cannot list the models", {"provider": CLAUDE}))

    async def _change_settings(self, **wanted: Any) -> dict[str, Any]:
        """Save and apply. Returns what is different now. Raises SettingsNotSaved, and
        _UnusableModel."""
        async with self._settings_lock:  # compare with what a change before this leaves
            new = replace(self._settings, **wanted)
            changes = {
                k: v for k, v in wanted.items() if v != getattr(self._settings, k)
            }
            if (name := self.answers.unusable_model(changes)) is not None:
                raise _UnusableModel(name)
            try:
                await asyncio.to_thread(self._settings_store.save, new)
            except OSError as e:  # its text has the path, and that the user's name
                log.error("cannot save settings: %s: %s", type(e).__name__, e.strerror)
                raise SettingsNotSaved(type(e).__name__) from None
            except Exception as e:
                log.exception("cannot save settings")
                raise SettingsNotSaved(type(e).__name__) from None
            self._settings = new
            return changes

    async def _set_settings(self, cmd: SettingsSetCommand, reply: Send) -> None:
        wanted = cmd.model_dump(exclude={"type"}, exclude_none=True)
        languages = wanted.get("stt_languages", [])
        if not wanted or len(set(languages)) != len(languages):
            reply(make_error("BAD_MESSAGE", "no setting or a language given twice"))
            return
        if languages:  # canonical order, whatever order the client used
            wanted["stt_languages"] = [x for x in STT_LANGUAGES if x in languages]
        try:
            changes = await self._change_settings(**wanted)
        except _UnusableModel as e:
            reply(make_error("BAD_MESSAGE", f"{e}: no such model for this"))
            return
        except SettingsNotSaved as e:
            reply(make_error("SETTINGS_SAVE_FAILED", f"cannot save settings: {e}"))
            return
        self.broadcast(self._settings_state())
        if changes:
            log.info("settings changed: %s", changes)
        if changes.keys() & {"answer_model", "detector_model"}:
            await self.answers.config_changed()
        if changes.keys() & {"stt_provider", "stt_languages"}:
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
            await self._profiles.load(self._settings.active_profile)
            async with serve(
                self._handle,
                HOST,
                port,
                process_request=self._check_token,
                max_size=MAX_MESSAGE_BYTES,
                close_timeout=CLIENT_CLOSE_TIMEOUT_S,
                compression=None,  # on one machine it only costs time, above all files
            ) as server:
                if port == 0:
                    self.port = server.sockets[0].getsockname()[1]
                ticker = asyncio.create_task(self._tick_loop())
                log.info("engine listening on %s:%d", HOST, self.port)
                if on_listening:
                    on_listening()
                self.answers.preload()  # takes seconds: not before the clients
                await asyncio.Event().wait()
        finally:
            if ticker:
                ticker.cancel()
                await asyncio.gather(ticker, return_exceptions=True)
            try:
                await self._stop_listening()  # a no-op after shutdown()
            except Exception:
                log.exception("could not stop listening")
            await asyncio.gather(self.answers.aclose(), self._profiles.aclose())

    async def shutdown(self, flush_s: float = SHUTDOWN_FLUSH_S) -> None:
        """Before closing: drop the answers, close the speech streams, finish changes of
        profiles and an active recording and stop capture, then wait (up to flush_s,
        within the shutdown budget) until clients got the resulting events."""
        started = time.monotonic()  # the shell's deadline runs on real time
        # Not behind _listen_lock: a provider switch may hold it for a while, and the
        # recording must not wait for that. The streams' own locks keep them single,
        # and with _listening off no restart reopens one.
        self._closing = True
        self._listening = False
        results = await asyncio.gather(
            self.answers.aclose(),  # first: the last words must not be answered
            self._stop_transcripts(SHUTDOWN_FINISH_S),
            self._service.stop(),
            self._profiles.aclose(),
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, RecordError):
                log.error("could not finish the recording on shutdown", exc_info=result)
            elif isinstance(result, BaseException):
                raise result
        left = SHUTDOWN_BUDGET_S - (time.monotonic() - started)
        await flush(self._clients, min(flush_s, max(MIN_FLUSH_S, left)))

    async def _tick_loop(self) -> None:
        while True:
            await asyncio.sleep(TICK_INTERVAL_S)
            try:
                await self._service.tick()
                await self._stop_idle_capture()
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
        data = dump(event)
        for client in self._clients:
            client.put(data)

    def _history(self) -> TranscriptHistoryEvent:
        items = sorted(
            (u for t in self._transcripts.values() for u in t.history),
            key=lambda u: (u.start_ms, u.end_ms),
        )[-HISTORY_SIZE:]
        return TranscriptHistoryEvent(
            type="transcript.history", items=[final_event(u) for u in items]
        )

    async def _handle(self, ws: ServerConnection) -> None:
        client = Client(ws, self._send_timeout_s)
        keys_events: list[BaseModel]
        try:
            async with self._keys_lock:  # a change is in here or comes after
                keys_events = [await self._keys_state()]
        except Exception as e:  # e.g. no keyring backend: the rest still arrives
            log.exception("cannot read the saved keys")
            # the main window waits for a keys.state: it gets one with no key known
            keys_events = [
                make_error("STT_FAILED", f"cannot read the keys: {type(e).__name__}"),
                KeysStateEvent(type="keys.state", **{p: False for p in PROVIDERS}),
            ]
        # the snapshot is queued in one go, with no await before the client joins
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
            self.answers.models_state(),
            self._profiles.state(),
            self._history(),
            *self.answers.snapshot(),
        ]
        for event in snapshot:
            client.put(dump(event))
        self._clients.add(client)
        sender = asyncio.create_task(client.send_loop())
        # at once, even if a command of this client is still under way
        sender.add_done_callback(lambda _: self._clients.discard(client))
        requests: set[asyncio.Task[None]] = set()
        try:
            async for raw in ws:
                await self._on_message(raw, client, requests)
        except ConnectionClosed:
            pass
        finally:
            self._clients.discard(client)
            for task in (sender, *requests):
                task.cancel()
            await asyncio.gather(sender, *requests, return_exceptions=True)

    async def _on_message(
        self,
        raw: str | bytes,
        client: Client,
        requests: set[asyncio.Task[None]],
    ) -> None:
        def reply(event: BaseModel) -> None:
            client.put(dump(event))

        def request(work: Coroutine[Any, Any, None]) -> None:
            """It may take seconds: the client's other commands go on."""
            task = asyncio.create_task(work)
            requests.add(task)
            task.add_done_callback(requests.discard)

        try:
            cmd = Command.model_validate_json(raw).root
        except ValidationError as e:
            reply(make_error("BAD_MESSAGE", validation_debug(e)))
            return
        try:
            match cmd:
                case AudioStartCommand():
                    await self._start_listening()
                case AudioStopCommand():
                    await self._stop_listening()
                case KeysSetCommand():
                    await self._set_key(cmd.provider.root, cmd.key, reply)
                case KeysCheckCommand():
                    request(self._check_key(cmd.provider.root, reply))
                case ModelsRefreshCommand():
                    request(self._refresh_models(reply))
                case SettingsSetCommand():
                    await self._set_settings(cmd, reply)
                case AnswerLastCommand():
                    if not self.answers.service.answer_last():
                        reply(make_error("NOTHING_TO_ANSWER", "nothing has been said"))
                case RecordStartCommand():
                    await self._service.start_recording(cmd.label)
                case RecordStopCommand():
                    self._service.stop_recording()  # broadcasts record.saved
                case PingCommand():
                    reply(PongEvent(type="pong"))
                case _:  # every command on profiles
                    self._profiles.submit(cmd, reply)
        except RecordError as e:
            reply(make_error("RECORD_FAILED", str(e)))
        except Exception:
            log.exception("command %s failed", cmd.type)
            reply(make_error("BAD_MESSAGE", f"command {cmd.type} failed"))
