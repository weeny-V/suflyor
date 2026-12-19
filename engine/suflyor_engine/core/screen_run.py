"""One task on the screen: the picture, how to start talking about it, the solution.

The card is shown at once and filled in this order, one step after another:

    picture -> start (quick, at most 8 s) -> solution (thorough) -> done

The start is a help, not a condition: if it fails, says nothing or is cut by its limit,
the solution is asked for all the same and is told what the user has on the card.

The phase is that of every card (`CardRun`): writing -> done | failed, any -> cancelled.
It ends as failed
- without a picture (SCREEN_FAILED), before anything is sent;
- after an error of the start that only the user can fix (key, money, model): the
  solution would fail in the same way;
- on a block that arrived before a request was sent;
- after an error of the solution. What has come until then stays on the card.

A solved task is what the next questions asked aloud may be about: `asked_about`.

The picture lives only as long as `solve` runs. It, the texts and the names of files are
never logged.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from contextlib import aclosing

from suflyor_engine.core.answer_errors import ERROR_CODES, drop_frames, log_crash
from suflyor_engine.core.answer_prompt import solved_task
from suflyor_engine.core.answer_run import (
    AnswerRecord,
    AnswerSink,
    CardPart,
    CardRun,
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
from suflyor_engine.core.screen_prompt import build_solve_prompt, build_start_prompt
from suflyor_engine.core.screen_types import ScreenError, ScreenGrabber, ScreenRect
from suflyor_engine.core.transcript import Utterance

log = logging.getLogger(__name__)

START_LIMIT_S = 8.0  # from the picture to the last word of the start
# A solution that fails later than this after its request is not asked for again: that
# would double the wait and the price.
REPEAT_WITHIN_S = 15.0
ASKED_ABOUT_S = 600.0  # how long after its end questions may be about the task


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
        self._start = ""
        self._start_spaces = ""  # held until more of the start follows
        self._parts: dict[ScreenPart, str] = {}  # of the solution, only what has come
        self._solution_sent_at = 0.0
        self._solved_at: float | None = None
        # only for the log
        self._image_bytes: int | None = None
        self._grabbed_at: float | None = None
        self._started_at: float | None = None
        self._first_at: float | None = None
        self._start_usage: LlmUsage | None = None
        self._usage: LlmUsage | None = None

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
        )

    def show(self, replaces: int | None) -> None:
        self.shown = True
        self.shown_at = self._clock()
        tell(self._sink.screen_started, self.id, replaces)

    def asked_about(self) -> str | None:
        """The task for the prompt of a question asked aloud; None if it is not solved
        or too old. Without the start; the spoken part only says the same again, so it
        counts when there are neither steps nor code."""
        if self._solved_at is None or self._clock() - self._solved_at >= ASKED_ABOUT_S:
            return None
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

        async def start() -> None:
            if (key := await allowed_key()) is not None:
                await self._read_start(llm, key, image, context)

        async def solution() -> None:
            if (key := await allowed_key()) is not None:
                await self._read_solution(llm, key, image, context)
                self._end("done")
                if self.phase == "done":
                    self._solved_at = self._clock()

        error = await self._ask(
            "screen start", lambda: self._limited(start()), lambda: False
        )
        if error is None or not error.blocks_answers:
            error = await self._ask("screen solution", solution, self._may_repeat)
        if error is not None:
            self._end("failed", ERROR_CODES[error.kind])
        return error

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

    async def _limited(self, start: Awaitable[None]) -> None:
        """Cut the start when its time is up; what has come stays."""
        try:
            async with asyncio.timeout(None) as limit:

                async def expire(limit: asyncio.Timeout) -> None:
                    await self._sleep(START_LIMIT_S)
                    limit.reschedule(asyncio.get_running_loop().time())

                timer = asyncio.create_task(expire(limit))
                try:
                    await start
                finally:
                    timer.cancel()
                    del limit, timer  # both lead to this task: it would hold itself
        except TimeoutError:
            log.warning("screen id=%d: the start was cut by its limit", self.id)

    async def _read_start(
        self, llm: LlmClient, key: str, image: ImagePart, context: Sequence[Utterance]
    ) -> None:
        prompt = build_start_prompt(image, context)
        async with aclosing(llm.answer(key, self._model, prompt)) as reply:
            async for item in reply:
                if isinstance(item, LlmUsage):
                    self._start_usage = item
                else:
                    self._add_start(item)

    async def _read_solution(
        self, llm: LlmClient, key: str, image: ImagePart, context: Sequence[Utterance]
    ) -> None:
        prompt = build_solve_prompt(self._active, image, context, self._start)
        parser = ScreenParser()
        self._solution_sent_at = self._clock()
        try:
            async with aclosing(
                llm.answer(key, self._model, prompt, thorough=True)
            ) as reply:
                async for item in reply:
                    if isinstance(item, LlmUsage):
                        self._usage = item
                        continue
                    for part, text in parser.feed(item):
                        self._add(part, text)
        finally:  # of a solution that was cut, also what the parser has held back
            pieces, origins = parser.finish()
            for part, text in pieces:
                self._add(part, text)
        if not self._parts:
            raise LlmError("failed", "the solution has no text")
        self._sources = self._named(origins)

    def _may_repeat(self) -> bool:
        waited = self._clock() - self._solution_sent_at
        return not self._parts and waited < REPEAT_WITHIN_S

    # --- text ---------------------------------------------------------

    def _add_start(self, text: str) -> None:
        text = self._start_spaces + text if self._start else text.lstrip()
        shown = text.rstrip()
        self._start_spaces = text[len(shown) :]
        if shown and self._show_text("start", shown):
            self._start += shown
            if self._started_at is None:
                self._started_at = self._clock()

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
        """One line per task. Every time counts from the moment the card appeared:
        grab_ms to the picture, start_ms and first_ms to the first words of the start
        and of the solution, total_ms to the end. `bytes` is the size of the picture as
        it was sent. Tokens: of the start + of the solution."""

        def both(field: str) -> str:
            return "+".join(
                str(known(usage and getattr(usage, field)))
                for usage in (self._start_usage, self._usage)
            )

        log.info(
            "screen id=%d rect=%dx%d bytes=%s grab_ms=%s start_ms=%s first_ms=%s "
            "total_ms=%s model=%s in=%s cached=%s wrote=%s out=%s outcome=%s",
            self.id,
            self._rect.width,
            self._rect.height,
            known(self._image_bytes),
            ms(self.shown_at, self._grabbed_at),
            ms(self.shown_at, self._started_at),
            ms(self.shown_at, self._first_at),
            ms(self.shown_at, self._clock()),
            self._model.id,
            both("input"),
            both("cache_read"),
            both("cache_write"),
            both("output"),
            self._outcome(outcome),
        )
