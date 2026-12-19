"""One answer from the request to the last word: reading the reply, retry, timing, log.

A run is created hidden: its text is kept and nobody is told. `show` turns it into a
card: the kept text goes to the sink, the rest follows as it arrives. Its state is
`shown` plus `phase`:

    writing -> done | failed
    any of them -> cancelled

After `cancel` whatever the request still delivers is dropped. The service owns the
task that runs `write`; the run only cancels it.
"""

from __future__ import annotations

import asyncio
import logging
import traceback
from collections.abc import Awaitable, Callable, Sequence
from contextlib import aclosing
from dataclasses import dataclass
from typing import Literal, Protocol

from suflyor_engine.core.answer_format import AnswerOrigin, AnswerParser, AnswerPart
from suflyor_engine.core.answer_prompt import build_prompt
from suflyor_engine.core.llm_types import (
    LlmClient,
    LlmError,
    LlmErrorKind,
    LlmModel,
    LlmUsage,
    Prompt,
)
from suflyor_engine.core.profile import ActiveProfile
from suflyor_engine.core.question_detector import AnswerLangCode, SkipReasonCode
from suflyor_engine.core.transcript import Utterance

log = logging.getLogger(__name__)

RETRY_PAUSE_S = 0.5

ERROR_CODES: dict[LlmErrorKind, str] = {
    "no_key": "LLM_NO_KEY",
    "bad_key": "LLM_BAD_KEY",
    "no_balance": "LLM_NO_BALANCE",
    "rate_limit": "LLM_RATE_LIMIT",
    "network": "LLM_NETWORK",
    "overloaded": "LLM_OVERLOADED",
    "refused": "LLM_REFUSED",
    "bad_model": "LLM_BAD_MODEL",
    "rejected": "LLM_REJECTED",
    "failed": "LLM_FAILED",
}

# ("file", its name), ("general", None) or ("template", None)
AnswerSource = tuple[str, str | None]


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
    code: str | None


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
    def delta(self, id: int, part: AnswerPart, text: str) -> None: ...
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


def log_crash(what: str, e: BaseException) -> None:
    """Log an unexpected exception. Its message may quote speech, an answer or the
    profile, so only its type and place are logged (that is why not log.exception)."""
    where = "".join(traceback.format_tb(e.__traceback__))
    log.error("%s: unexpected %s at\n%s", what, type(e).__name__, where)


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


class AnswerRun:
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
        self.id = id
        self.question = question
        self.waiting = waiting
        self.phase: Literal["writing", "done", "failed", "cancelled"] = "writing"
        self.shown = False
        self.shown_at = 0.0  # this, title and lang are set by show()
        self.title = ""
        self.lang: AnswerLangCode = "other"
        self.task: asyncio.Task[None] | None = None  # runs write()
        self._model = model
        self._documents = (
            tuple(d.name for d in active.usable_documents) if active else ()
        )
        self._sink = sink
        self._clock = clock
        self._sleep = sleep
        self._bullets = ""
        self._body = ""
        self._sources: tuple[AnswerSource, ...] = ()
        self._code: str | None = None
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
        """Only for a card: shown and not cancelled."""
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

    def cancel(self) -> None:
        """Drop the request and everything it may still deliver."""
        before, self.phase = self.phase, "cancelled"
        if before == "cancelled" or (before != "writing" and self.shown):
            return  # already logged
        self._log("cancelled")
        if before == "writing" and self.task is not None:
            self.task.cancel()

    # --- the request --------------------------------------------------

    async def write(
        self,
        llm: LlmClient,
        get_key: Callable[[], Awaitable[str]],
        active: ActiveProfile | None,
        context: Sequence[Utterance],
    ) -> LlmError | None:
        """Get the answer, with one retry if it fails before the first words.
        Returns the error it ended with."""
        retried = False
        while self.phase == "writing":
            try:
                prompt = build_prompt(active, context, self.question)
                await self._read(llm, await get_key(), prompt)
                self._end("done")
                return None
            except LlmError as e:
                error = e
            except Exception as e:  # a bug must not leave a card that never ends
                log_crash("answer", e)
                error = LlmError("failed", type(e).__name__)
            log.warning("answer id=%d error: %s", self.id, error)
            if retried or not error.retryable or self.has_words:
                self._end("failed", ERROR_CODES[error.kind])
                return error
            retried = True
            await self._sleep(RETRY_PAUSE_S)
        return None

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

    def _named(self, origins: Sequence[AnswerOrigin]) -> tuple[AnswerSource, ...]:
        """Document numbers (from 1) become file names; numbers of none are dropped."""
        sources: list[AnswerSource] = []
        for kind, n in origins:
            if n is None:
                sources.append((kind, None))
            elif 1 <= n <= len(self._documents):
                sources.append((kind, self._documents[n - 1]))
        return tuple(sources)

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

    # --- log ----------------------------------------------------------

    def _log(self, outcome: str) -> None:
        """One line per answer. stt_ms, shown_ms and total_ms (the whole answer is on
        screen) count from the moment the user began to wait, detect_ms from the final
        text of the phrase, first_ms from the launch of the answer."""

        def ms(start: float, end: float | None) -> int | str:
            return "-" if end is None else round((end - start) * 1000)

        def known(value: int | None) -> int | str:
            return "-" if value is None else value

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
            outcome,
        )
