"""One task on the screen: the picture, the quick look, then the solution or the check.

The card is shown at once and filled in this order, one step after another:

    picture -> quick look -> solution (thorough) -> done
               quick answer -> check (thorough) -> done

The quick look replies in one of three ways, told apart by its first character:
- "=": a quick answer, shown as it comes. It is checked afterwards, and the check either
  confirms it or brings a correction, which stands next to it on the card. A check that
  fails takes nothing away: the card is done all the same;
- "?": a pass, nothing of it is shown. The solution follows;
- anything else: the start, how to begin talking about the task. The solution is told
  what the user has on the card.

The look is a help, not a condition: if it fails, says nothing or is cut by its limit
(at most 8 s, except for a quick answer that has begun), the solution is asked for all
the same.

The phase is that of every card (`CardRun`): writing -> done | failed, any -> cancelled.
It ends as failed
- without a picture (SCREEN_FAILED), before anything is sent;
- after an error of the quick look that only the user can fix (key, money, model): the
  solution would fail in the same way;
- after an error in the middle of a quick answer, or of the solution. What has come
  until then stays on the card;
- on a block that arrived before the quick look or the solution was sent.

A solved task is what the next questions asked aloud may be about: `asked_about`.

The picture lives only as long as `solve` runs. It, the texts and the names of files are
never logged.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable, Sequence
from contextlib import aclosing
from typing import Literal

from suflyor_engine.core.answer_errors import ERROR_CODES, drop_frames, log_crash
from suflyor_engine.core.answer_format import AnswerOrigin
from suflyor_engine.core.answer_prompt import solved_task
from suflyor_engine.core.answer_run import (
    AnswerRecord,
    AnswerSink,
    CardPart,
    CardRun,
    CheckState,
    known,
    ms,
    tell,
)
from suflyor_engine.core.llm_types import (
    ImagePart,
    LlmClient,
    LlmError,
    LlmModel,
    LlmUsage,
)
from suflyor_engine.core.profile import ActiveProfile
from suflyor_engine.core.screen_format import ScreenParser, ScreenPart
from suflyor_engine.core.screen_prompt import (
    build_check_prompt,
    build_solve_prompt,
    build_start_prompt,
)
from suflyor_engine.core.screen_types import ScreenError, ScreenGrabber, ScreenRect
from suflyor_engine.core.transcript import Utterance

log = logging.getLogger(__name__)

START_LIMIT_S = 8.0  # from the picture to the last word of the start
CHECK_LIMIT_S = 60.0  # from the quick answer to the verdict, with the repeat
# A solution or a check that fails later than this after its request is not asked for
# again: that would double the wait and the price.
REPEAT_WITHIN_S = 15.0
ASKED_ABOUT_S = 600.0  # how long after its end questions may be about the task

# What the quick look turned out to be; "none": nothing has come of it.
_LookKind = Literal["none", "quick", "pass", "start"]
_LOOKS: dict[str, _LookKind] = {"=": "quick", "?": "pass"}  # by the first character

# How two ways to write one answer may differ. Every other character counts: "-5" is not
# "5", "2.5" is not "25", "x > 3" is not "x < 3".
_PUNCTUATION = re.compile(
    r"""[\s*_`"'«»“”„’()\[\]:;—–]|(?<!\d)[.,]|[.,](?!\d)|(?<!\S)[-−](?!\S)"""
)


def _same_answer(a: str, b: str) -> bool:
    return _PUNCTUATION.sub("", a.casefold()) == _PUNCTUATION.sub("", b.casefold())


class ScreenRun(CardRun):
    def __init__(
        self,
        id: int,
        rect: ScreenRect,
        model: LlmModel,
        active: ActiveProfile | None,
        sink: AnswerSink,
        clock: Callable[[], float],
        sleep: Callable[[float], Awaitable[None]],
    ) -> None:
        super().__init__(id, model, active, sink, clock, sleep)
        self._rect = rect
        self._active = active
        self.answered = False  # the whole of a quick answer is on the card
        self._look: _LookKind = "none"
        self._start = ""
        self._start_spaces = ""  # held until more of the start follows
        # of the solution or of the quick answer, only what has come
        self._parts: dict[ScreenPart, str] = {}
        self._check: CheckState | None = None  # as last told
        self._fix = ("", "")  # the right result and why, when corrected
        self._sent_at = 0.0  # the solution or the check
        self._solved_at: float | None = None
        # only for the log
        self._image_bytes: int | None = None
        self._grabbed_at: float | None = None
        self._started_at: float | None = None
        self._first_at: float | None = None
        self._checked_at: float | None = None
        self._look_usage: LlmUsage | None = None
        self._usage: LlmUsage | None = None  # of the solution or of the check

    def record(self) -> AnswerRecord:
        assert self.phase != "cancelled"
        return AnswerRecord(
            id=self.id,
            question="",
            lang="other",
            bullets=self._parts.get("bullets", ""),
            body=self._parts.get("body", ""),
            sources=self._sources,
            state=self.phase,
            code=self._code,
            kind="screen",
            start=self._start,
            result=self._parts.get("result", ""),
            code_text=self._parts.get("code", ""),
            check=self._check,
            fix_result=self._fix[0],
            fix_why=self._fix[1],
        )

    def show(self, replaces: int | None) -> None:
        self.shown = True
        self.shown_at = self._clock()
        tell(self._sink.screen_started, self.id, replaces)

    def asked_about(self) -> str | None:
        """The task for the prompt of a question asked aloud; None if it is not solved
        or too old. Without the start; the spoken part only says the same again, so it
        counts when there are neither steps nor code. Of a corrected answer only what is
        right."""
        if self._solved_at is None or self._clock() - self._solved_at >= ASKED_ABOUT_S:
            return None
        if self._check == "corrected":
            result, why = self._fix
            return solved_task(result, "", "", why)
        return solved_task(
            *(
                self._parts.get(part, "")
                for part in ("result", "bullets", "code", "body")
            )
        )

    # --- the work -----------------------------------------------------

    async def solve(
        self,
        llm: LlmClient,
        grabber: ScreenGrabber,
        get_key: Callable[[], Awaitable[str]],
        context: Sequence[Utterance],
        new_block: Callable[[], str | None],
    ) -> LlmError | None:
        """Returns the error of the request that ended the card. `new_block` tells the
        code of a block that arrived after the launch: then nothing more is sent."""
        image = await self._take_picture(grabber)
        if image is None:
            return None

        async def allowed_key() -> str | None:
            """None: a block has ended the card."""
            key = await get_key()
            if (code := new_block()) is None:
                return key
            self._end("failed", code)
            return None

        async def look() -> None:
            if (key := await allowed_key()) is not None:
                await self._read_look(llm, key, image, context)

        async def solution() -> None:
            if (key := await allowed_key()) is not None:
                await self._read_solution(llm, key, image, context)
                self._end_solved()

        def limited_look() -> Awaitable[None]:
            # a quick answer is let finish: there is nothing better to wait for
            return self._limited(
                "screen start", START_LIMIT_S, look(), lambda: self._look == "quick"
            )

        error = await self._ask("screen start", limited_look, lambda: False)
        if self._parts:  # it was a quick answer
            if error is None and self.phase == "writing":
                self.answered = True
                error = await self._check_answer(
                    llm, get_key, image, context, new_block
                )
                self._end_solved()
                return error
        elif error is None or not error.blocks_answers:
            error = await self._ask("screen solution", solution, self._may_repeat)
        if error is not None:
            self._end("failed", ERROR_CODES[error.kind])
        return error

    def _end_solved(self) -> None:
        self._end("done")
        if self.phase == "done":
            self._solved_at = self._clock()

    async def _take_picture(self, grabber: ScreenGrabber) -> ImagePart | None:
        try:
            image = await grabber.grab(self._rect)
        except ScreenError as e:  # its text is a fixed code
            log.warning("screen id=%d no picture: %s", self.id, e)
            drop_frames(e)  # it may have failed with the picture in its hands
        except Exception as e:  # a bug must not leave a card that never ends
            log_crash("screen picture", e)
            drop_frames(e)
        else:
            self._grabbed_at = self._clock()
            self._image_bytes = len(image.data)
            return image
        self._end("failed", "SCREEN_FAILED")
        return None

    async def _limited[T](
        self,
        what: str,
        seconds: float,
        work: Awaitable[T],
        spared: Callable[[], bool] = lambda: False,
    ) -> T | None:
        """Cut the work when its time is up, unless it is `spared` then; what has come
        stays."""
        try:
            async with asyncio.timeout(None) as limit:

                async def expire(limit: asyncio.Timeout) -> None:
                    await self._sleep(seconds)
                    if not spared():
                        limit.reschedule(asyncio.get_running_loop().time())

                timer = asyncio.create_task(expire(limit))
                try:
                    return await work
                finally:
                    timer.cancel()
                    del limit, timer  # both lead to this task: it would hold itself
        except TimeoutError:
            log.warning("%s id=%d was cut by its limit", what, self.id)
        return None

    async def _read_look(
        self, llm: LlmClient, key: str, image: ImagePart, context: Sequence[Utterance]
    ) -> None:
        prompt = build_start_prompt(image, context)
        parser = ScreenParser()
        try:
            async with aclosing(llm.answer(key, self._model, prompt)) as reply:
                async for item in reply:
                    if isinstance(item, LlmUsage):
                        self._look_usage = item
                        continue
                    text = item
                    if self._look == "none":
                        if not (text := text.lstrip()):
                            continue
                        self._look = _LOOKS.get(text[0], "start")
                        if self._look == "pass":
                            text = text[1:]
                    if self._look == "quick":
                        self._parse(parser, text)
                    elif self._look == "start":
                        self._add_start(text)
                    elif text.strip():
                        break  # it goes on after the "?": nobody needs to wait for that
        finally:
            if self._look == "quick":
                self._finish(parser)
                if not self._parts:
                    self._look = "none"

    async def _read_solution(
        self, llm: LlmClient, key: str, image: ImagePart, context: Sequence[Utterance]
    ) -> None:
        prompt = build_solve_prompt(self._active, image, context, self._start)
        parser = ScreenParser()
        self._sent_at = self._clock()
        try:
            async with aclosing(
                llm.answer(key, self._model, prompt, thorough=True)
            ) as reply:
                async for item in reply:
                    if isinstance(item, LlmUsage):
                        self._usage = item
                    else:
                        self._parse(parser, item)
        finally:  # of a solution that was cut, also what the parser has held back
            origins = self._finish(parser)
        if not self._parts:
            raise LlmError("failed", "the solution has no text")
        self._sources = self._named(origins)

    def _may_repeat(self) -> bool:
        return not self._parts and self._sent_lately()

    def _sent_lately(self) -> bool:
        return self._clock() - self._sent_at < REPEAT_WITHIN_S

    # --- the check of a quick answer ----------------------------------

    async def _check_answer(
        self,
        llm: LlmClient,
        get_key: Callable[[], Awaitable[str]],
        image: ImagePart,
        context: Sequence[Utterance],
        new_block: Callable[[], str | None],
    ) -> LlmError | None:
        """Ask for the verdict and show it. Returns the error it has failed with: the
        card does not show it, but the next request may have to know."""
        self._tell_check("checking")
        quick = "\n".join(self._parts.values())
        prompt = build_check_prompt(self._active, image, context, quick)
        has_text = False
        verdict = ""  # only a whole one counts

        async def request() -> None:
            nonlocal has_text, verdict
            key = await get_key()
            if (code := new_block()) is not None:
                log.warning("screen id=%d: no check: %s", self.id, code)
                return
            self._sent_at = self._clock()
            reply = ""
            async with aclosing(
                llm.answer(key, self._model, prompt, thorough=True)
            ) as items:
                async for item in items:
                    if isinstance(item, LlmUsage):
                        self._usage = item
                        continue
                    reply += item
                    has_text = has_text or bool(item.strip())
            verdict = reply.strip()

        error = await self._limited(
            "screen check",
            CHECK_LIMIT_S,
            self._ask(
                "screen check",
                request,
                lambda: not has_text and self._sent_lately(),
            ),
        )
        self._read_verdict(verdict)
        return error

    def _read_verdict(self, reply: str) -> None:
        """ "" if there is none."""
        if reply.startswith("+"):
            self._tell_check("confirmed")
            return
        if reply.startswith("="):
            parser = ScreenParser()
            pieces = parser.feed(reply) + parser.finish()[0]
            result, why = (
                "".join(text for part, text in pieces if part == wanted)
                for wanted in ("result", "body")
            )
            if result and _same_answer(result, self._parts.get("result", "")):
                self._tell_check("confirmed")
                return
            if result:
                self._tell_check("corrected", result, why)
                return
        if reply:
            log.warning("screen id=%d: the verdict has no form", self.id)
        self._tell_check("failed")

    def _tell_check(self, state: CheckState, result: str = "", why: str = "") -> None:
        if self.phase != "writing":
            return  # cancelled, but the request did not stop
        self._check = state
        self._fix = (result, why)
        if state != "checking":
            self._checked_at = self._clock()
        tell(self._sink.check, self.id, state, result, why)

    # --- text ---------------------------------------------------------

    def _add_start(self, text: str) -> None:
        text = self._start_spaces + text if self._start else text.lstrip()
        shown = text.rstrip()
        self._start_spaces = text[len(shown) :]
        if shown and self._show_text("start", shown):
            self._start += shown
            if self._started_at is None:
                self._started_at = self._clock()

    def _parse(self, parser: ScreenParser, text: str) -> None:
        for part, piece in parser.feed(text):
            self._add(part, piece)

    def _finish(self, parser: ScreenParser) -> Sequence[AnswerOrigin]:
        pieces, origins = parser.finish()
        for part, text in pieces:
            self._add(part, text)
        return origins

    def _add(self, part: ScreenPart, text: str) -> None:
        if self._show_text(part, text):
            self._parts[part] = self._parts.get(part, "") + text
            if self._first_at is None:
                self._first_at = self._clock()

    def _show_text(self, part: CardPart, text: str) -> bool:
        if self.phase != "writing":
            return False  # cancelled, but the request did not stop
        tell(self._sink.delta, self.id, part, text)
        return True

    # --- log ----------------------------------------------------------

    def _log(self, outcome: str) -> None:
        """One line per task. `kind` is what the quick look was. Every time counts from
        the moment the card appeared: grab_ms to the picture, start_ms and first_ms to
        the first words of the start and of the answer (quick or thorough), check_ms to
        the verdict, total_ms to the end. `bytes` is the size of the picture as it was
        sent. Tokens: of the quick look + of the solution or the check."""

        def both(field: str) -> str:
            return "+".join(
                str(known(usage and getattr(usage, field)))
                for usage in (self._look_usage, self._usage)
            )

        log.info(
            "screen id=%d rect=%dx%d bytes=%s kind=%s check=%s grab_ms=%s start_ms=%s "
            "first_ms=%s check_ms=%s total_ms=%s model=%s in=%s cached=%s wrote=%s "
            "out=%s outcome=%s",
            self.id,
            self._rect.width,
            self._rect.height,
            known(self._image_bytes),
            self._look,
            "-" if self._checked_at is None else self._check,
            ms(self.shown_at, self._grabbed_at),
            ms(self.shown_at, self._started_at),
            ms(self.shown_at, self._first_at),
            ms(self.shown_at, self._checked_at),
            ms(self.shown_at, self._clock()),
            self._model.id,
            both("input"),
            both("cache_read"),
            both("cache_write"),
            both("output"),
            self._outcome(outcome),
        )
