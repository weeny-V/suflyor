"""The answer service behind the WebSocket: its events, the choice of models, the Claude key.

Which models answer. Settings and profiles name them by id; `_models` says what each of
them can do. It starts as DEFAULT_MODELS and is replaced by the list that the user's
key gives access to: on `models.refresh`, after a new key, and once while listening if
a chosen id is not in it (the list is not saved, so after a restart it may be missing).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Coroutine, Mapping
from typing import Any, Literal

from suflyor_engine.adapters.storage.settings import Settings
from suflyor_engine.core.answer_errors import ERROR_CODES, log_crash
from suflyor_engine.core.answer_run import AnswerSource, CardPart, CheckState
from suflyor_engine.core.answer_service import AnswerConfig, AnswerService, AnswerSink
from suflyor_engine.core.llm_types import (
    DEFAULT_MODELS,
    LlmClient,
    LlmError,
    LlmModel,
)
from suflyor_engine.core.model_access import read_key
from suflyor_engine.core.profile import ActiveProfile
from suflyor_engine.core.question_detector import AnswerLangCode, SkipReasonCode
from suflyor_engine.core.screen_types import ScreenGrabber, ScreenRect
from suflyor_engine.core.stt_types import KeyStore
from suflyor_engine.server.events import Send
from suflyor_engine.server.protocol_models import (
    AnswerCheckEvent,
    AnswerDeltaEvent,
    AnswerDoneEvent,
    AnswerFailedEvent,
    AnswerHistoryEvent,
    AnswerSlowEvent,
    AnswersStateEvent,
    AnswerStartedEvent,
    ModelsStateEvent,
    QuestionSkippedEvent,
)

log = logging.getLogger(__name__)

LLM_CLOSE_TIMEOUT_S = 0.3

_DEFAULT = {model.id: model for model in DEFAULT_MODELS}


def _sources(sources: tuple[AnswerSource, ...]) -> list[dict[str, str | None]]:
    return [{"kind": kind, "name": name} for kind, name in sources]


def _state_event(state: str, code: str | None) -> AnswersStateEvent:
    return AnswersStateEvent.model_validate(
        {"type": "answers.state", "state": state, "code": code}
    )


class AnswerRelay(AnswerSink):
    """Tells every client what the answer service reports."""

    def __init__(self, broadcast: Send) -> None:
        self._broadcast = broadcast

    def started(
        self,
        id: int,
        utterance_ids: tuple[int, ...],
        question: str,
        lang: AnswerLangCode,
        forced: bool,
        replaces: int | None,
    ) -> None:
        self._broadcast(
            AnswerStartedEvent.model_validate(
                {
                    "type": "answer.started",
                    "id": id,
                    "kind": "speech",
                    "utterance_ids": list(utterance_ids),
                    "question": question,
                    "lang": lang,
                    "forced": forced,
                    "replaces": replaces,
                }
            )
        )

    def screen_started(self, id: int, replaces: int | None) -> None:
        self._broadcast(
            AnswerStartedEvent.model_validate(
                {
                    "type": "answer.started",
                    "id": id,
                    "kind": "screen",
                    "utterance_ids": [],
                    "question": "",
                    "lang": "other",
                    "forced": False,
                    "replaces": replaces,
                }
            )
        )

    def delta(self, id: int, part: CardPart, text: str) -> None:
        self._broadcast(
            AnswerDeltaEvent.model_validate(
                {"type": "answer.delta", "id": id, "part": part, "text": text}
            )
        )

    def check(self, id: int, state: CheckState, result: str, why: str) -> None:
        self._broadcast(
            AnswerCheckEvent.model_validate(
                {
                    "type": "answer.check",
                    "id": id,
                    "state": state,
                    "result": result,
                    "why": why,
                }
            )
        )

    def slow(self, id: int) -> None:
        self._broadcast(AnswerSlowEvent(type="answer.slow", id=id))

    def done(self, id: int, sources: tuple[AnswerSource, ...]) -> None:
        self._broadcast(
            AnswerDoneEvent.model_validate(
                {"type": "answer.done", "id": id, "sources": _sources(sources)}
            )
        )

    def failed(self, id: int, code: str) -> None:
        self._broadcast(
            AnswerFailedEvent.model_validate(
                {"type": "answer.failed", "id": id, "code": code}
            )
        )

    def skipped(
        self,
        utterance_id: int,
        reason: SkipReasonCode | Literal["check_failed"],
        addressee: str | None,
    ) -> None:
        self._broadcast(
            QuestionSkippedEvent.model_validate(
                {
                    "type": "question.skipped",
                    "utterance_id": utterance_id,
                    "reason": reason,
                    "addressee": addressee,
                }
            )
        )

    def state(
        self, state: Literal["off", "ready", "blocked"], code: str | None
    ) -> None:
        self._broadcast(_state_event(state, code))


class AnswersController:
    """Owns the answer service; `settings` and `active` tell what is chosen now and
    must be quick: they are read for every question."""

    def __init__(
        self,
        llm: LlmClient,
        keys: KeyStore,
        settings: Callable[[], Settings],
        active: Callable[[], ActiveProfile | None],
        broadcast: Send,
        grabber: ScreenGrabber,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._llm = llm
        self._keys = keys
        self._settings = settings
        self._active = active
        self._broadcast = broadcast
        self._models: tuple[LlmModel, ...] = DEFAULT_MODELS
        self._models_fetched = False
        self._models_lock = asyncio.Lock()  # the last to ask has the newest key
        self._background: set[asyncio.Task[None]] = set()
        self._closed = False
        self.service = AnswerService(
            llm, keys, self._config, AnswerRelay(broadcast), clock, grabber=grabber
        )

    def snapshot(self) -> tuple[AnswersStateEvent, AnswerHistoryEvent]:
        items = [
            {
                "id": r.id,
                "kind": r.kind,
                "question": r.question,
                "lang": r.lang,
                "start": r.start,
                "result": r.result,
                "code_text": r.code_text,
                "bullets": r.bullets,
                "body": r.body,
                "check": r.check,
                "fix_result": r.fix_result,
                "fix_why": r.fix_why,
                "sources": _sources(r.sources),
                "state": r.state,
                "code": r.code,
            }
            for r in self.service.history
        ]
        return (
            _state_event(*self.service.state),
            AnswerHistoryEvent.model_validate(
                {"type": "answer.history", "items": items}
            ),
        )

    def models_state(self) -> ModelsStateEvent:
        return ModelsStateEvent.model_validate(
            {
                "type": "models.state",
                "items": [
                    {
                        "id": m.id,
                        "name": m.name,
                        "line": m.line,
                        "can_detect": m.can_detect,
                    }
                    for m in self._models
                ],
            }
        )

    # --- listening ----------------------------------------------------

    async def start(self) -> None:
        await self.service.start()
        self._look_up_models()

    async def config_changed(self) -> None:
        """Other models in the settings or another active profile."""
        await self.service.config_changed()
        self._look_up_models()

    # --- tasks on the screen ------------------------------------------

    def solve_screen(self, rect: ScreenRect) -> None:
        """Works without listening. Then nobody has looked the models up yet: if the
        chosen one is missing, the default one solves this task and the next will have
        the right one."""
        self.service.solve_screen(rect)
        if self._model(self._settings().screen_model) is None:
            self._look_up_models(listening=False)

    # --- key ----------------------------------------------------------

    async def key_changed(self, *, saved: bool) -> None:
        """A new key was saved, or the old one deleted."""
        await self.service.key_changed()
        if saved:
            self._spawn(self._refresh_quietly())

    async def check_key(self) -> str | None:
        """The error code, or None if Claude accepts the key."""
        try:
            await self._llm.check_key(await read_key(self._keys))
        except Exception as e:
            return self._code("key check", e)
        return None

    # --- models -------------------------------------------------------

    def unusable_model(self, changes: Mapping[str, Any]) -> str | None:
        """Which of these new settings names a model that is unknown or cannot do it."""
        for name in changes.keys() & {"answer_model", "detector_model", "screen_model"}:
            model = self._model(changes[name])
            if model is None or (name == "detector_model" and not model.can_detect):
                return name
        return None

    async def refresh_models(self) -> str | None:
        """Ask which models the key gives access to and tell everyone. If that fails,
        the list stays as it was, and the error code is returned."""
        async with self._models_lock:
            try:
                models = await self._llm.list_models(await read_key(self._keys))
                if not models:
                    raise LlmError("failed", "the list of models is empty")
            except Exception as e:
                return self._code("list of models", e)
            before = self._config()
            self._models = tuple(models)
            self._models_fetched = True
            self._broadcast(self.models_state())
            changed = self._config() != before
        if changed:
            await self.service.config_changed()
        return None

    async def _refresh_quietly(self) -> None:
        """Nobody has asked for the list: an error is only logged."""
        await self.refresh_models()

    def _look_up_models(self, *, listening: bool = True) -> None:
        if self._models_fetched or (listening and self.service.state[0] != "ready"):
            return
        if any(self._model(id) is None for id in self._chosen()):
            self._spawn(self._refresh_quietly())

    def _chosen(self) -> list[str]:
        settings, active = self._settings(), self._active()
        ids = [settings.answer_model, settings.detector_model, settings.screen_model]
        if active is not None and active.profile.answer_model is not None:
            ids.append(active.profile.answer_model)
        return ids

    def _model(self, id: str | None) -> LlmModel | None:
        return next((m for m in self._models if m.id == id), None)

    def _config(self) -> AnswerConfig:
        """Asked in the middle of a call: must not raise or read anything from disk."""
        settings, active = self._settings(), self._active()
        answer = self._model(active.profile.answer_model) if active else None
        detector = self._model(settings.detector_model)
        if detector is None or not detector.can_detect:
            detector = _DEFAULT[Settings.detector_model]
        return AnswerConfig(
            answer_model=answer
            or self._model(settings.answer_model)
            or _DEFAULT[Settings.answer_model],
            detector_model=detector,
            active=active,
            screen_model=self._model(settings.screen_model)
            or _DEFAULT[Settings.screen_model],
        )

    # --- start and exit -----------------------------------------------

    def preload(self) -> None:
        """Get the client ready in the background."""
        self._spawn(self._preload())

    async def _preload(self) -> None:
        started = time.monotonic()
        try:
            await self._llm.preload()
        except Exception:  # the first request will try again and report the error
            log.exception("cannot get the model client ready")
            return
        log.info("model client ready in %.1f s", time.monotonic() - started)

    async def aclose(self) -> None:
        """Nothing said from now on is judged, even before this returns. Safe to call
        again."""
        background = list(self._background)
        for task in background:
            task.cancel()
        await self.service.aclose()
        await asyncio.gather(*background, return_exceptions=True)
        if self._closed:
            return
        self._closed = True
        try:
            async with asyncio.timeout(LLM_CLOSE_TIMEOUT_S):
                await self._llm.aclose()
        except Exception as e:
            log_crash("closing the model client", e)

    # --- helpers ------------------------------------------------------

    @staticmethod
    def _code(what: str, e: Exception) -> str:
        if isinstance(e, LlmError):
            log.warning("%s failed: %s", what, e)
            return ERROR_CODES[e.kind]
        log_crash(what, e)
        return "LLM_FAILED"

    def _spawn(self, work: Coroutine[Any, Any, None]) -> None:
        task = asyncio.create_task(work)
        self._background.add(task)
        task.add_done_callback(self._finished)

    def _finished(self, task: asyncio.Task[None]) -> None:
        self._background.discard(task)
        if not task.cancelled() and (e := task.exception()) is not None:
            log_crash("answers background task", e)
