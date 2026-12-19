"""Scripted language model for tests (core, server and later tasks)."""

from __future__ import annotations

import asyncio
from collections.abc import (
    AsyncGenerator,
    Awaitable,
    Callable,
    Iterable,
    Iterator,
    Sequence,
)
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Literal

from suflyor_engine.core.llm_types import (
    DEFAULT_MODELS,
    LlmError,
    LlmModel,
    LlmUsage,
    Prompt,
)

# A number is a pause in seconds, an Event is waited for, an exception is raised.
Pause = float | asyncio.Event
AnswerStep = str | LlmUsage | Pause | Exception
VerdictStep = dict[str, Any] | Pause | Exception

USAGE = LlmUsage(input=100, cache_read=1000, cache_write=0, output=50)


@dataclass
class LlmCall:
    """One request. `cancelled` - the reader closed it or was cancelled."""

    method: Literal["answer", "classify", "warm_up", "list_models", "check_key"]
    key: str
    model: LlmModel | None = None
    prompt: Prompt | None = None
    system: str = ""
    user: str = ""
    schema: dict[str, Any] | None = None
    timeout_s: float | None = None
    thorough: bool = False
    state: Literal["running", "done", "failed", "cancelled"] = "running"


class FakeLlm:
    """An `LlmClient` that plays scripts and records every request in `calls`.

    Each answer takes the next script from `answers`, each classify the next one from
    `verdicts` (a script or just its result); when they run out, the defaults are used.
    An answer script without an LlmUsage gets `USAGE` at the end. `errors` makes the
    other methods fail: {"warm_up": LlmError(...)}. `preloads` counts `preload`.
    `sleep` replaces the real pauses and also measures the time limit of classify.
    """

    def __init__(
        self,
        answers: Iterable[Sequence[AnswerStep]] = (),
        verdicts: Iterable[VerdictStep | Sequence[VerdictStep]] = (),
        *,
        models: Sequence[LlmModel] = DEFAULT_MODELS,
        default_answer: Sequence[AnswerStep] = ("answer",),
        default_verdict: dict[str, Any] | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.answers = [list(script) for script in answers]
        self.verdicts = list(verdicts)
        self.models = list(models)
        self.default_answer = list(default_answer)
        self.default_verdict = default_verdict if default_verdict is not None else {}
        self.errors: dict[str, Exception] = {}
        self.calls: list[LlmCall] = []
        self.preloads = 0
        self.closed = False
        self._sleep = sleep

    def calls_to(self, method: str) -> list[LlmCall]:
        return [call for call in self.calls if call.method == method]

    # --- LlmClient ----------------------------------------------------

    async def preload(self) -> None:
        self.preloads += 1
        if "preload" in self.errors:
            raise self.errors["preload"]

    async def answer(
        self, key: str, model: LlmModel, prompt: Prompt, thorough: bool = False
    ) -> AsyncGenerator[str | LlmUsage, None]:
        with self._recorded(LlmCall("answer", key, model, prompt, thorough=thorough)):
            script = self.answers.pop(0) if self.answers else self.default_answer
            if not any(isinstance(step, LlmUsage) for step in script):
                script = [*script, USAGE]
            for step in script:
                if isinstance(step, str | LlmUsage):
                    yield step
                else:
                    await self._pause_or_raise(step)

    async def classify(
        self,
        key: str,
        model: LlmModel,
        system: str,
        user: str,
        schema: dict[str, Any],
        timeout_s: float = 2.5,
    ) -> dict[str, Any]:
        call = LlmCall("classify", key, model, None, system, user, schema, timeout_s)
        left = timeout_s
        with self._recorded(call):
            script = self.verdicts.pop(0) if self.verdicts else self.default_verdict
            for step in script if isinstance(script, Sequence) else [script]:
                if isinstance(step, dict):
                    return step
                if isinstance(step, asyncio.Event):
                    await self._wait_or_time_out(step, left)
                elif isinstance(step, Exception):
                    raise step
                elif step > left:
                    await self._sleep(left)
                    raise LlmError("network", "classify: timeout")
                else:
                    await self._sleep(step)
                    left -= step
            raise AssertionError("a verdict script must end with a dict or an error")

    async def warm_up(self, key: str, model: LlmModel, prompt: Prompt) -> LlmUsage:
        with self._recorded(LlmCall("warm_up", key, model, prompt)):
            return USAGE

    async def list_models(self, key: str) -> list[LlmModel]:
        with self._recorded(LlmCall("list_models", key)):
            return list(self.models)

    async def check_key(self, key: str) -> None:
        with self._recorded(LlmCall("check_key", key)):
            return

    async def aclose(self) -> None:
        self.closed = True

    # --- internals ----------------------------------------------------

    @contextmanager
    def _recorded(self, call: LlmCall) -> Iterator[None]:
        if not call.key:
            raise LlmError("no_key", "empty key")
        self.calls.append(call)
        try:
            if call.method in self.errors:
                raise self.errors[call.method]
            yield
        except Exception:
            call.state = "failed"
            raise
        except BaseException:  # GeneratorExit or CancelledError
            call.state = "cancelled"
            raise
        call.state = "done"

    async def _pause_or_raise(self, step: Pause | Exception) -> None:
        if isinstance(step, Exception):
            raise step
        if isinstance(step, asyncio.Event):
            await step.wait()
        else:
            await self._sleep(step)

    async def _wait_or_time_out(self, event: asyncio.Event, limit: float) -> None:
        if event.is_set():
            return
        waiting = asyncio.ensure_future(event.wait())
        timer = asyncio.ensure_future(self._sleep(limit))
        try:
            await asyncio.wait({waiting, timer}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            waiting.cancel()
            timer.cancel()
        if not event.is_set():
            raise LlmError("network", "classify: timeout")
