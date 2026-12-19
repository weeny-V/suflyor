"""Whether the models can be asked right now: the key, the block and the warm-up.

The block. `blocked` is the code of an error that only the user can fix (key, money,
model). `renew` lifts it: a new key, new settings, a new session or, if it was about
money, an answer that worked after all.

The epoch. `epoch` changes whenever what earlier requests and key reads have learned is
out of date. Who sends a request remembers the epoch it was sent in and gives it to
`block_on`: an error from an earlier epoch (the old key, the old model) blocks nothing.

The warm-up. One task, only between `renew(listening=True)` and `suspend` and while not
blocked, keeps the prompt in the provider's cache, so that answers start sooner.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass
from typing import Any

from suflyor_engine.core.answer_errors import ERROR_CODES, log_crash
from suflyor_engine.core.answer_prompt import build_prompt
from suflyor_engine.core.llm_types import (
    DEFAULT_MODELS,
    LlmClient,
    LlmError,
    LlmModel,
)
from suflyor_engine.core.profile import ActiveProfile, Mode
from suflyor_engine.core.question_detector import DetectorInput, detect
from suflyor_engine.core.stt_types import KeyStore

log = logging.getLogger(__name__)

PROVIDER = "anthropic"
WARM_AFTER_S = 240.0  # the provider forgets the cached prompt after 5 minutes
DETECTOR_WARM_UP_TIMEOUT_S = 15.0  # the first use of the reply schema is slow

Spawn = Callable[[Coroutine[Any, Any, None]], asyncio.Task[None]]


@dataclass(frozen=True)
class AnswerConfig:
    answer_model: LlmModel
    detector_model: LlmModel
    active: ActiveProfile | None
    screen_model: LlmModel = DEFAULT_MODELS[0]  # for tasks on the screen

    @property
    def mode(self) -> Mode:
        return self.active.profile.mode if self.active else "all"

    @property
    def names(self) -> tuple[str, ...]:
        return self.active.profile.names if self.active else ()


async def read_key(keys: KeyStore) -> str:
    """The saved key. Raises LlmError if there is none or the store fails."""
    try:  # Credential Manager is blocking I/O
        key = await asyncio.to_thread(keys.get, PROVIDER)
    except Exception as e:
        log_crash("answer key store", e)
        raise LlmError("failed", f"key store: {type(e).__name__}") from None
    if not key:
        raise LlmError("no_key", "no API key saved")
    return key


class ModelAccess:
    def __init__(
        self,
        llm: LlmClient,
        keys: KeyStore,
        config: Callable[[], AnswerConfig],
        clock: Callable[[], float],
        sleep: Callable[[float], Awaitable[None]],
        spawn: Spawn,
        changed: Callable[[], None],
    ) -> None:
        """`changed` is called when `blocked` was set or a renewal has been completed."""
        self.blocked: str | None = None
        self.epoch = 0
        self._llm = llm
        self._keys = keys
        self._config = config
        self._clock = clock
        self._sleep = sleep
        self._spawn = spawn
        self._changed = changed
        self._key: str | None = None  # cached
        self._asked_at = 0.0  # last request to the answer model
        self._warm_up: asyncio.Task[None] | None = None

    # --- key and block ------------------------------------------------

    async def get_key(self) -> str:
        if self._key is not None:
            return self._key
        epoch = self.epoch
        key = await read_key(self._keys)
        if epoch == self.epoch:
            self._key = key
        return key

    def forget_key(self) -> None:
        self._key = None

    def block_on(self, error: LlmError, epoch: int) -> None:
        """Stop asking if this error will repeat until the user does something."""
        if error.blocks_answers and epoch == self.epoch:
            self.blocked = ERROR_CODES[error.kind]
            self._changed()

    async def renew(self, listening: bool, *, just_answered: bool = False) -> None:
        """Forget the block and, while listening, look for a key and warm up (after an
        answer only the detector: the answer itself has warmed its own model up)."""
        self.suspend()
        self.blocked = None
        if not listening:
            return
        epoch = self.epoch
        try:
            await self.get_key()
        except LlmError as e:
            self.block_on(e, epoch)
        if epoch != self.epoch:
            return  # stopped or renewed again meanwhile
        self._changed()
        if self.blocked is None:
            self._warm_up = self._spawn(self._keep_warm(epoch, just_answered))

    def suspend(self) -> None:
        """No warm-up, and errors of the requests under way no longer count."""
        self.epoch += 1
        if self._warm_up is not None:
            self._warm_up.cancel()
            self._warm_up = None

    # --- warm-up ------------------------------------------------------

    def note_request(self) -> None:
        """A request goes to the answer model: its cache is fresh."""
        self._asked_at = self._clock()

    async def _keep_warm(self, epoch: int, just_answered: bool) -> None:
        config = self._config()
        first = [self._warm(self._ask_detector, config, epoch)]
        if not just_answered:
            self.note_request()
            first.append(self._warm(self._ask_model, config, epoch))
        await asyncio.gather(*first)
        while self.blocked is None:
            left = self._asked_at + WARM_AFTER_S - self._clock()
            if left > 0:
                await self._sleep(left)
            else:
                self.note_request()  # even if it fails: the next try is as late
                await self._warm(self._ask_model, config, epoch)

    async def _warm(
        self,
        ask: Callable[[str, AnswerConfig], Awaitable[None]],
        config: AnswerConfig,
        epoch: int,
    ) -> None:
        """A failure is only logged, unless it blocks answers."""
        try:
            key = await self.get_key()
            if self.blocked is None and epoch == self.epoch:
                await ask(key, config)
        except LlmError as e:
            log.warning("answers: warm-up failed: %s", e)
            self.block_on(e, epoch)
        except Exception as e:
            log_crash("answer warm-up", e)

    async def _ask_model(self, key: str, config: AnswerConfig) -> None:
        prompt = build_prompt(config.active, (), ())
        await self._llm.warm_up(key, config.answer_model, prompt)

    async def _ask_detector(self, key: str, config: AnswerConfig) -> None:
        nothing_said = DetectorInput((), (), config.mode, config.names, None)
        await detect(
            self._llm,
            key,
            config.detector_model,
            nothing_said,
            DETECTOR_WARM_UP_TIMEOUT_S,
        )
