"""One answer from the request to the last word: reading the reply, retry, timing, log.

`CardRun` is the part shared with a task on the screen (`screen_run.py`). An `AnswerRun`
is created hidden: its text is kept and nobody is told. `show` turns it into a card: the
kept text goes to the sink, the rest follows as it arrives. Its state is `shown` plus
`phase`:

    writing -> done | failed
    any of them -> cancelled

After `cancel` whatever the request still delivers is dropped. The service owns the
task that writes the card; the run only cancels it.
"""

from __future__ import annotations

import asyncio
import logging
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Sequence
from contextlib import aclosing
from dataclasses import dataclass
from typing import Literal, Protocol

from suflyor_engine.core.answer_errors import ERROR_CODES, drop_frames, log_crash
from suflyor_engine.core.answer_format import AnswerOrigin, AnswerParser, AnswerPart
from suflyor_engine.core.answer_prompt import build_prompt
from suflyor_engine.core.llm_types import (
    LlmClient,
    LlmError,
    LlmModel,
    LlmUsage,
    Prompt,
)
from suflyor_engine.core.profile import ActiveProfile
from suflyor_engine.core.question_detector import AnswerLangCode, SkipReasonCode
from suflyor_engine.core.screen_format import ScreenPart
from suflyor_engine.core.transcript import Utterance

log = logging.getLogger(__name__)

RETRY_PAUSE_S = 0.5

# ("file", its name), ("general", None) or ("template", None)
AnswerSource = tuple[str, str | None]
# "start" is what to say until a task on the screen is solved
CardPart = AnswerPart | ScreenPart | Literal["start"]
# of an answer given at a glance: it is looked at again
CheckState = Literal["checking", "confirmed", "corrected", "failed"]


@dataclass(frozen=True)
class AnswerRecord:
    """A card as it is now, for a client that connects later."""

    id: int
    question: str
    lang: str
    bullets: str
    body: str
    sources: tuple[AnswerSource, ...]
    state: Literal["writing", "done", "failed"]
    code: str | None  # of the error
    kind: Literal["speech", "screen"] = "speech"
    # only of a task on the screen
    start: str = ""
    result: str = ""
    code_text: str = ""
    check: CheckState | None = None
    fix_result: str = ""  # only when corrected, like fix_why
    fix_why: str = ""


class AnswerSink(Protocol):
    """Called from the event loop. An exception is logged and otherwise ignored."""

    def started(
        self,
        id: int,
        utterance_ids: tuple[int, ...],
        question: str,
        lang: AnswerLangCode,
        forced: bool,
        replaces: int | None,
    ) -> None: ...
    def screen_started(self, id: int, replaces: int | None) -> None:
        """The card of a task on the screen; its events are the same as of the others."""
        ...

    def delta(self, id: int, part: CardPart, text: str) -> None: ...
    def check(self, id: int, state: CheckState, result: str, why: str) -> None:
        """About a quick answer, before `done`: "checking", then one of the others.
        `result` and `why` are the right answer when it is corrected, else ""."""
        ...

    def slow(self, id: int) -> None: ...
    def done(self, id: int, sources: tuple[AnswerSource, ...]) -> None: ...
    def failed(self, id: int, code: str) -> None: ...
    def skipped(
        self,
        utterance_id: int,
        reason: SkipReasonCode | Literal["check_failed"],
        addressee: str | None,
    ) -> None: ...
    def state(
        self, state: Literal["off", "ready", "blocked"], code: str | None
    ) -> None: ...


def tell[**P](event: Callable[P, None], *args: P.args, **kwargs: P.kwargs) -> None:
    """Call the sink. Its failure must not stop the answers."""
    try:
        event(*args, **kwargs)
    except Exception as e:
        log_crash("answer sink", e)


@dataclass(frozen=True)
class WaitingSince:
    """When the user began to wait, on the service's clock: the end of the phrase, or
    the key press if they asked for an answer to an old one. `stt_ms` is how long
    recognition took (None after a key press)."""

    at: float
    stt_ms: int | None = None


class CardRun(ABC):
    """What every card has in common: its phase, the repeat of a failed request, the
    end and the cancelling."""

    def __init__(
        self,
        id: int,
        model: LlmModel,
        active: ActiveProfile | None,
        sink: AnswerSink,
        clock: Callable[[], float],
        sleep: Callable[[float], Awaitable[None]],
    ) -> None:
        self.id = id
        self.phase: Literal["writing", "done", "failed", "cancelled"] = "writing"
        self.shown = False
        self.shown_at = 0.0  # set when it is shown
        self.task: asyncio.Task[None] | None = None  # writes the card
        self._model = model
        self._documents = (
            tuple(d.name for d in active.usable_documents) if active else ()
        )
        self._sink = sink
        self._clock = clock
        self._sleep = sleep
        self._sources: tuple[AnswerSource, ...] = ()
        self._code: str | None = None

    @abstractmethod
    def record(self) -> AnswerRecord:
        """Only for a card: shown and not cancelled."""

    @abstractmethod
    def _log(self, outcome: str) -> None:
        """The one line about this run, when it is over."""

    def cancel(self) -> None:
        """Drop the request and everything it may still deliver."""
        before, self.phase = self.phase, "cancelled"
        if before == "cancelled" or (before != "writing" and self.shown):
            return  # already logged
        self._log("failed" if before == "failed" else "cancelled")
        if before == "writing" and self.task is not None:
            self.task.cancel()
            self.task = None  # it holds this run and, in a traceback, what was sent

    async def _ask(
        self,
        what: str,
        request: Callable[[], Awaitable[None]],
        may_repeat: Callable[[], bool],
    ) -> LlmError | None:
        """Make a request; if it fails and may be repeated, once more. Returns the
        error it ended with. Nothing is sent once the run is over."""
        repeated = False
        while self.phase == "writing":
            try:
                await request()
                return None
            except LlmError as e:
                error = e
            except Exception as e:  # a bug must not leave a card that never ends
                log_crash(what, e)
                error = LlmError("failed", type(e).__name__)
                drop_frames(e)
            drop_frames(error)
            log.warning("%s id=%d error: %s", what, self.id, error)
            if repeated or not error.retryable or not may_repeat():
                return error
            repeated = True
            await self._sleep(RETRY_PAUSE_S)
        return None

    def _named(self, origins: Sequence[AnswerOrigin]) -> tuple[AnswerSource, ...]:
        """Document numbers (from 1) become file names; numbers of none are dropped."""
        sources: list[AnswerSource] = []
        for kind, n in origins:
            if n is None:
                sources.append((kind, None))
            elif 1 <= n <= len(self._documents):
                sources.append((kind, self._documents[n - 1]))
        return tuple(sources)

    def _end(self, phase: Literal["done", "failed"], code: str | None = None) -> None:
        if self.phase != "writing":
            return
        self.phase = phase
        self._code = code
        if self.shown:
            self._report_end()

    def _report_end(self) -> None:
        if self._code is None:
            tell(self._sink.done, self.id, self._sources)
        else:
            tell(self._sink.failed, self.id, self._code)
        self._log("failed" if self._code else "done")

    def _outcome(self, outcome: str) -> str:
        """For the log: with the code of a failure."""
        return f"{outcome} code={self._code}" if self._code else outcome


def ms(start: float, end: float | None) -> int | str:
    """For the log."""
    return "-" if end is None else round((end - start) * 1000)


def known(value: int | None) -> int | str:
    """For the log."""
    return "-" if value is None else value


class AnswerRun(CardRun):
    """The answer to what was said."""

    def __init__(
        self,
        id: int,
        question: tuple[Utterance, ...],
        waiting: WaitingSince,
        model: LlmModel,
        active: ActiveProfile | None,
        sink: AnswerSink,
        clock: Callable[[], float],
        sleep: Callable[[float], Awaitable[None]],
    ) -> None:
        super().__init__(id, model, active, sink, clock, sleep)
        self.question = question
        self.waiting = waiting
        self.title = ""  # this and lang are set by show()
        self.lang: AnswerLangCode = "other"
        self._bullets = ""
        self._body = ""
        # only for the log
        self._launched_at = clock()
        self._detect_ms: int | None = None
        self._first_words_at: float | None = None
        self._first_shown_at: float | None = None
        self._usage: LlmUsage | None = None

    @property
    def has_words(self) -> bool:
        return bool(self._bullets or self._body)

    def record(self) -> AnswerRecord:
        assert self.phase != "cancelled"
        return AnswerRecord(
            self.id,
            self.title,
            self.lang,
            self._bullets,
            self._body,
            self._sources,
            self.phase,
            self._code,
        )

    # --- what the service does with a run -----------------------------

    def show(
        self,
        title: str,
        lang: AnswerLangCode,
        *,
        forced: bool,
        replaces: int | None,
        detect_ms: int | None,
    ) -> None:
        self.shown = True
        self.shown_at = self._clock()
        self.title = title
        self.lang = lang
        self._detect_ms = detect_ms
        ids = tuple(u.id for u in self.question)
        tell(self._sink.started, self.id, ids, title, lang, forced, replaces)
        if self._bullets:
            self._show_text("bullets", self._bullets)
        if self._body:
            self._show_text("body", self._body)
        if self.phase != "writing":
            self._report_end()

    def report_slow(self) -> None:
        if self.phase == "writing" and not self.has_words:
            tell(self._sink.slow, self.id)

    # --- the request --------------------------------------------------

    async def write(
        self,
        llm: LlmClient,
        get_key: Callable[[], Awaitable[str]],
        active: ActiveProfile | None,
        context: Sequence[Utterance],
        screen: str | None,
        new_block: Callable[[], str | None],
    ) -> LlmError | None:
        """Get the answer, with one retry if it fails before the first words.
        Returns the error it ended with. `screen` is the task solved on the screen that
        the question may be about. `new_block` tells the code of a block that
        arrived after the launch: then nothing more is sent."""

        async def request() -> None:
            prompt = build_prompt(active, context, self.question, screen)
            key = await get_key()
            if (code := new_block()) is not None:
                self._end("failed", code)
                return
            await self._read(llm, key, prompt)
            self._end("done")

        error = await self._ask("answer", request, lambda: not self.has_words)
        if error is not None:
            self._end("failed", ERROR_CODES[error.kind])
        return error

    async def _read(self, llm: LlmClient, key: str, prompt: Prompt) -> None:
        parser = AnswerParser()
        async with aclosing(llm.answer(key, self._model, prompt)) as reply:
            async for item in reply:
                if isinstance(item, LlmUsage):
                    self._usage = item
                    continue
                for part, text in parser.feed(item):
                    self._add(part, text)
        pieces, origins = parser.finish()
        for part, text in pieces:
            self._add(part, text)
        if not self.has_words:
            raise LlmError("failed", "the answer has no text")
        self._sources = self._named(origins)

    def _add(self, part: AnswerPart, text: str) -> None:
        if self.phase != "writing":
            return  # cancelled, but the request did not stop
        if self._first_words_at is None:
            self._first_words_at = self._clock()
        if part == "bullets":
            self._bullets += text
        else:
            self._body += text
        if self.shown:
            self._show_text(part, text)

    def _show_text(self, part: AnswerPart, text: str) -> None:
        if self._first_shown_at is None:
            self._first_shown_at = self._clock()
        tell(self._sink.delta, self.id, part, text)

    # --- log ----------------------------------------------------------

    def _log(self, outcome: str) -> None:
        """One line per answer. stt_ms, shown_ms and total_ms (the whole answer is on
        screen) count from the moment the user began to wait, detect_ms from the final
        text of the phrase, first_ms from the launch of the answer. A failed one has
        its code at the end."""

        usage = self._usage
        log.info(
            "answer id=%d utt=%s stt_ms=%s detect_ms=%s first_ms=%s shown_ms=%s "
            "total_ms=%s model=%s in=%s cached=%s wrote=%s out=%s outcome=%s",
            self.id,
            "+".join(str(u.id) for u in self.question),
            known(self.waiting.stt_ms),
            known(self._detect_ms),
            ms(self._launched_at, self._first_words_at),
            ms(self.waiting.at, self._first_shown_at),
            ms(self.waiting.at, self._clock()),
            self._model.id,
            known(usage and usage.input),
            known(usage and usage.cache_read),
            known(usage and usage.cache_write),
            known(usage and usage.output),
            self._outcome(outcome),
        )
