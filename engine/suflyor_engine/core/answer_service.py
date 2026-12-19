"""Decides which phrases of the call get an answer, and when it is shown or dropped.

Phrases. `_conversation` is what was said since `start` (the context). Phrases of the
other side that no verdict has closed yet are `_open`: they are judged together.
`_closed` are those closed last, also together: `answer_last` takes them when nothing
is open.

The candidate. `_candidate` is the question being checked, made of all open phrases.
There is one at most, and a new phrase replaces it. It owns two tasks:
- the check: the detector's verdict and, after "incomplete", the wait for silence;
- a hidden `AnswerRun` writing the answer meanwhile (none for a very short phrase).
It ends as a card (`_confirm`), as `skipped` (`_skip`) or is dropped without a word
(`_drop_candidate`: a new phrase, stop, start, block, exit).

Cards. `_cards` are the shown runs, the newest last. A card is written to its end
whatever is said next; only a card that replaces it, `start` and `aclose` cancel it.

Tasks on the screen. `solve_screen` puts a `ScreenRun` among the cards; at most one of
them is still without an answer: a new one replaces it, the others stay. A quick answer
that is being checked is an answer already: its check goes on next to the new task, so
several may run at once. These cards have nothing to do with phrases: no question
continues such a card, and `answer_last` does not see it. But every answer is told about
the newest task that has an answer, while it is fresh (`_task_asked_about`).
A picture goes with the conversation; while off, only if that is fresh (`_talk`).

Modes. off <-> listening, then closed. Phrases are judged only while listening;
`answer_last` and `solve_screen` work while off as well.

The block (`ModelAccess.blocked`: no key, no money...). While it is set there is no
candidate and no request, except one answer per `answer_last` and one task per
`solve_screen`. An unavailable model is a block only for what uses it: the model of the
screen does not block the answers, nor theirs the screen.

Late results. A dropped candidate or run is cancelled at once, but a request that does
not stop may still deliver something: the check compares itself with `_candidate`, and
a cancelled run ignores its text. Everything that changes the state does so without
awaiting; only reading the key waits, and `ModelAccess` checks afterwards that nothing
has changed. All tasks are in `_tasks`; `aclose` waits for them for a limited time.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass
from typing import Any, Literal

from suflyor_engine.core.answer_errors import ERROR_CODES, log_crash
from suflyor_engine.core.answer_run import (
    AnswerRecord,
    AnswerRun,
    AnswerSink,
    CardRun,
    WaitingSince,
    tell,
)
from suflyor_engine.core.llm_types import LlmClient, LlmError
from suflyor_engine.core.model_access import AnswerConfig, ModelAccess
from suflyor_engine.core.profile import ActiveProfile
from suflyor_engine.core.question_detector import (
    AnswerLangCode,
    DetectorInput,
    SkipReasonCode,
    Verdict,
    detect,
    looks_like_question,
    unchecked_question,
    worth_speculating,
)
from suflyor_engine.core.screen_run import ScreenRun
from suflyor_engine.core.screen_types import ScreenGrabber, ScreenRect
from suflyor_engine.core.stt_types import KeyStore, Source
from suflyor_engine.core.transcript import Utterance

__all__ = [
    "ERROR_CODES",
    "AnswerConfig",
    "AnswerRecord",
    "AnswerService",
    "AnswerSink",
]

log = logging.getLogger(__name__)

HISTORY_SIZE = 20
CONVERSATION_SIZE = 50  # the prompt takes the last 12 of them
DETECTOR_CONTEXT = 6  # phrases before the judged ones
CONTINUES_WITHIN_S = 30.0  # how old a card may be to be replaced by a follow-up
INCOMPLETE_WAIT_S = 1.5  # silence after the beginning of a question
SLOW_AFTER_S = 5.0  # from the end of the phrase without a word of the answer
TALK_FRESH_S = 600.0  # how old talk may be to go with a picture taken while off
CLOSE_TIMEOUT_S = 0.8

State = tuple[Literal["off", "ready", "blocked"], str | None]


@dataclass(eq=False)
class _Candidate:
    question: tuple[Utterance, ...]
    heard_at: float  # when the last phrase arrived
    waiting: WaitingSince
    previous: AnswerRun | None  # the card this may continue
    run: AnswerRun | None = None
    check: asyncio.Task[None] | None = None
    incomplete: Verdict | None = None  # set during the wait for silence
    detect_ms: int | None = None

    @property
    def text(self) -> str:
        return " ".join(u.text for u in self.question)


class AnswerService:
    def __init__(
        self,
        llm: LlmClient,
        keys: KeyStore,
        config: Callable[[], AnswerConfig],
        sink: AnswerSink,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        *,
        grabber: ScreenGrabber,
    ) -> None:
        self._llm = llm
        self._grabber = grabber
        self._config = config
        self._sink = sink
        self._clock = clock
        self._sleep = sleep
        self._mode: Literal["off", "listening", "closed"] = "off"
        self._state: State = ("off", None)  # as last told to the sink
        self._access = ModelAccess(
            llm, keys, config, clock, sleep, self._spawn, self._access_changed
        )
        self._conversation: deque[Utterance] = deque(maxlen=CONVERSATION_SIZE)
        self._last_said_at = 0.0  # last final of either side
        self._open: list[Utterance] = []
        self._closed: tuple[Utterance, ...] = ()
        self._them_spoke_at = 0.0  # last partial or final of the other side
        self._candidate: _Candidate | None = None
        self._cards: list[CardRun] = []
        # the newest finished task; it may have left the cards already
        self._solved: ScreenRun | None = None
        self._next_id = 1  # never starts over: the UI knows old cards by their ids
        self._tasks: set[asyncio.Task[None]] = set()

    @property
    def history(self) -> list[AnswerRecord]:
        return [run.record() for run in self._cards]

    @property
    def state(self) -> State:
        return self._state

    # --- commands -----------------------------------------------------

    async def start(self) -> None:
        """A clean sheet: nothing said or answered before is kept."""
        if self._mode == "closed":
            return
        self._cancel_answers()
        self._conversation.clear()
        self._open.clear()
        self._closed = ()
        self._mode = "listening"
        await self._renew_access()

    async def stop(self) -> None:
        """No more new questions; the cards are written to the end."""
        if self._mode == "closed":
            return
        self._mode = "off"
        self._access.suspend()
        self._drop_candidate()
        self._publish_state()

    async def aclose(self) -> None:
        self._mode = "closed"
        self._access.suspend()
        self._cancel_answers()
        left = set(self._tasks)
        for task in left:
            task.cancel()
        if not left:
            return
        timer = asyncio.ensure_future(self._sleep(CLOSE_TIMEOUT_S))
        try:
            while left and not timer.done():
                await asyncio.wait({*left, timer}, return_when=asyncio.FIRST_COMPLETED)
                left = {task for task in left if not task.done()}
        finally:
            timer.cancel()
        await asyncio.wait({timer})
        if left:
            log.warning("answers: %d tasks did not stop in time", len(left))

    async def config_changed(self) -> None:
        """Other models or another profile: they apply from the next question on."""
        await self._renew_access()

    async def key_changed(self) -> None:
        self._access.forget_key()
        await self._renew_access()

    def partial(self, source: Source) -> None:
        if source == "them":
            self._them_spoke_at = self._clock()

    def final(self, u: Utterance, latency_ms: int) -> None:
        """A finished phrase; `latency_ms` has passed since its end."""
        if self._mode == "closed":
            return
        self._conversation.append(u)
        self._last_said_at = self._clock()
        if u.source != "them":
            return
        self._them_spoke_at = self._clock()
        if self._access.blocked is not None:
            self._open = [u]  # no verdict will come to close the earlier ones
            return
        self._open.append(u)
        if self._mode == "listening":
            self._drop_candidate()
            self._judge_open(latency_ms)

    def answer_last(self) -> bool:
        """Answer what was said last (all phrases judged together) without asking the
        detector. False: nothing has been said."""
        question = tuple(self._open) or self._closed
        if self._mode == "closed" or not question:
            return False
        cand = self._candidate
        if cand is not None:
            if cand.check is not None:
                cand.check.cancel()
            verdict = cand.incomplete or unchecked_question(cand.question)
            self._confirm(cand, verdict, forced=True)
            return True
        card = self._last_answer()
        if card is not None and question[-1] not in card.question:
            card = None
        if card is not None and card.phase == "writing":
            return True
        if card is not None:
            question = card.question
        verdict = unchecked_question(question)
        self._close_open()
        self._show(
            self._launch(question, WaitingSince(self._clock())),
            card.title if card else verdict.question,
            card.lang if card else verdict.lang,
            forced=True,
            replaces=card,
        )
        return True

    def solve_screen(self, rect: ScreenRect) -> None:
        """Take a picture of the screen and solve the task in it, in a card of its own."""
        if self._mode == "closed":
            return
        config = self._config()
        run = ScreenRun(
            self._next_id,
            rect,
            config.screen_model,
            config.active,
            self._sink,
            self._clock,
            self._sleep,
        )
        self._next_id += 1
        unfinished = next(
            (
                card
                for card in self._cards
                if isinstance(card, ScreenRun)
                and card.phase == "writing"
                and not card.answered
            ),
            None,
        )
        self._put(run, unfinished)
        run.show(unfinished.id if unfinished else None)
        run.task = self._spawn(
            self._solve(
                run,
                self._talk(),
                self._access.epoch,
                self._access.blocked,
            )
        )

    def _talk(self) -> list[Utterance]:
        """The conversation for a task on the screen. `stop` keeps it for as long as the
        app runs, and a call of the morning says nothing about a task of the evening:
        it would only decide the language."""
        age = self._clock() - self._last_said_at
        if self._mode != "listening" and age > TALK_FRESH_S:
            return []
        return list(self._conversation)

    # --- the candidate ------------------------------------------------

    def _judge_open(self, latency_ms: int) -> None:
        now = self._clock()
        last = self._last_answer()
        if last is not None and now - last.shown_at > CONTINUES_WITHIN_S:
            last = None
        cand = _Candidate(
            question=tuple(self._open),
            heard_at=now,
            waiting=WaitingSince(now - latency_ms / 1000, latency_ms),
            previous=last,
        )
        self._candidate = cand
        if worth_speculating(cand.text):
            cand.run = self._launch(cand.question, cand.waiting)
        cand.check = self._spawn(self._check(cand))

    async def _check(self, cand: _Candidate) -> None:
        epoch = self._access.epoch
        config = self._config()
        verdict = error = None
        try:
            verdict = await self._ask_detector(cand, config)
        except LlmError as e:
            error = e
        except Exception as e:  # a bug must not leave the phrase without an outcome
            log_crash("question check", e)
            error = LlmError("failed", type(e).__name__)
        if self._candidate is not cand:
            return
        cand.detect_ms = round((self._clock() - cand.heard_at) * 1000)
        if verdict is None:
            assert error is not None
            outcome = f"error:{error.kind}"
            log.warning("question check failed: %s", error)
        elif verdict.kind == "skip":
            outcome = f"skip:{verdict.reason}"
        else:
            outcome = verdict.kind
        log.info(
            "check utt=%s detect_ms=%d outcome=%s model=%s",
            "+".join(str(u.id) for u in cand.question),
            cand.detect_ms,
            outcome,
            config.detector_model.id,
        )
        if verdict is None:
            assert error is not None
            self._check_failed(cand, error, epoch)
            return
        if verdict.kind == "skip":
            self._skip(cand, verdict.reason or "not_question", verdict.addressee)
            return
        if verdict.kind == "incomplete":
            cand.incomplete = verdict
            while (left := self._them_spoke_at + INCOMPLETE_WAIT_S - self._clock()) > 0:
                await self._sleep(left)
            if self._candidate is not cand:
                return
        self._confirm(cand, verdict)

    async def _ask_detector(self, cand: _Candidate, config: AnswerConfig) -> Verdict:
        recent = [u for u in self._conversation if u not in cand.question]
        inp = DetectorInput(
            recent=tuple(recent[-DETECTOR_CONTEXT:]),
            open=cand.question,
            mode=config.mode,
            names=config.names,
            previous_question=cand.previous.title if cand.previous else None,
        )
        key = await self._access.get_key()
        return await detect(self._llm, key, config.detector_model, inp)

    def _check_failed(self, cand: _Candidate, error: LlmError, epoch: int) -> None:
        """Without a verdict a question mark decides. If the error blocks answers, this
        answer is going to fail as well, unless it already has words."""
        blocks = error.blocks_answers and epoch == self._access.epoch
        has_words = cand.run is not None and cand.run.has_words
        if looks_like_question(cand.text) and (has_words or not blocks):
            self._confirm(cand, unchecked_question(cand.question))
        elif not blocks:
            self._skip(cand, "check_failed", None)
        self._access.block_on(error, epoch)

    def _confirm(
        self, cand: _Candidate, verdict: Verdict, *, forced: bool = False
    ) -> None:
        """The candidate becomes a card."""
        self._candidate = None
        self._close_open()
        run = cand.run
        replaced = cand.previous if verdict.continues_previous else None
        if replaced is not None:  # one answer to both, so it has to be written anew
            if run is not None:
                run.cancel()
            run = self._launch((*replaced.question, *cand.question), cand.waiting)
        elif run is None:
            run = self._launch(cand.question, cand.waiting)
        self._show(
            run,
            verdict.question,
            verdict.lang,
            forced=forced,
            replaces=replaced,
            detect_ms=cand.detect_ms,
        )

    def _skip(
        self,
        cand: _Candidate,
        reason: SkipReasonCode | Literal["check_failed"],
        addressee: str | None,
    ) -> None:
        self._drop_candidate()
        self._close_open()
        tell(self._sink.skipped, cand.question[-1].id, reason, addressee)

    def _drop_candidate(self) -> None:
        """The phrases stay open: whoever closes them does it separately."""
        cand, self._candidate = self._candidate, None
        if cand is None:
            return
        if cand.run is not None:
            cand.run.cancel()
        if cand.check is not None and cand.check is not asyncio.current_task():
            cand.check.cancel()

    def _close_open(self) -> None:
        if self._open:
            self._closed = tuple(self._open)
            self._open.clear()

    # --- answers ------------------------------------------------------

    def _last_answer(self) -> AnswerRun | None:
        """The last card that answers what was said."""
        return next(
            (c for c in reversed(self._cards) if isinstance(c, AnswerRun)), None
        )

    def _launch(
        self, question: tuple[Utterance, ...], waiting: WaitingSince
    ) -> AnswerRun:
        """Start writing an answer, hidden for now."""
        config = self._config()
        run = AnswerRun(
            self._next_id,
            question,
            waiting,
            config.answer_model,
            config.active,
            self._sink,
            self._clock,
            self._sleep,
        )
        self._next_id += 1
        self._access.note_request()
        context = self._said_before(question)
        screen = self._task_asked_about()
        epoch, block = self._access.epoch, self._access.blocked
        run.task = self._spawn(
            self._write(run, config.active, context, screen, epoch, block)
        )
        return run

    def _task_asked_about(self) -> str | None:
        """A task counts from its answer on, also while that is still being checked."""
        tasks = [c for c in self._cards if isinstance(c, ScreenRun) and c.answered]
        if self._solved is not None:
            tasks.append(self._solved)
        return max(tasks, key=lambda task: task.id).asked_about() if tasks else None

    def _said_before(self, question: tuple[Utterance, ...]) -> list[Utterance]:
        """The conversation up to the end of the question, without the question itself.
        What was said later is no context for it: an answer may be asked for again long
        after the question."""
        said = list(self._conversation)
        while said and said[-1] != question[-1]:
            said.pop()
        return [u for u in said if u not in question]

    async def _write(
        self,
        run: AnswerRun,
        active: ActiveProfile | None,
        context: list[Utterance],
        screen: str | None,
        epoch: int,
        block: str | None,
    ) -> None:
        """`block` is the one in force at the launch."""

        def new_block() -> str | None:
            now = self._access.blocked
            return now if now != block else None

        error = await run.write(
            self._llm, self._access.get_key, active, context, screen, new_block
        )
        if error is not None:
            self._access.block_on(error, epoch)
        elif self._shows_new_balance(run, epoch, block):
            await self._renew_access(just_answered=True)

    async def _solve(
        self, run: ScreenRun, context: list[Utterance], epoch: int, block: str | None
    ) -> None:
        """The same as `_write` for a task on the screen, which has its own model."""
        of_a_model = ERROR_CODES["bad_model"]

        def new_block() -> str | None:
            now = self._access.blocked
            return now if now not in (block, of_a_model) else None

        error = await run.solve(
            self._llm, self._grabber, self._access.get_key, context, new_block
        )
        # the check of an older task may end after a newer one is solved
        if run.phase == "done" and (self._solved is None or run.id > self._solved.id):
            self._solved = run
        if error is not None:
            if error.kind != "bad_model":
                self._access.block_on(error, epoch)
        elif self._shows_new_balance(run, epoch, block):
            await self._renew_access()

    def _shows_new_balance(self, run: CardRun, epoch: int, block: str | None) -> bool:
        """If the block at the launch was about money and the request has worked, the
        balance has been topped up. Other blocks stay: an answer does not show that the
        detector's model is fine."""
        shows = (
            run.phase == "done"
            and epoch == self._access.epoch
            and block == self._access.blocked == ERROR_CODES["no_balance"]
        )
        if shows:
            log.info("answers unblocked: the balance was topped up")
        return shows

    def _put(self, run: CardRun, replaced: CardRun | None) -> None:
        """Into the list of cards, instead of `replaced`."""
        if replaced is not None:
            replaced.cancel()
            if replaced in self._cards:  # tasks on the screen may have pushed it out
                self._cards.remove(replaced)
        self._cards.append(run)
        for old in self._cards[:-HISTORY_SIZE]:
            old.cancel()
        del self._cards[:-HISTORY_SIZE]

    def _show(
        self,
        run: AnswerRun,
        title: str,
        lang: AnswerLangCode,
        *,
        forced: bool,
        replaces: AnswerRun | None,
        detect_ms: int | None = None,
    ) -> None:
        self._put(run, replaces)
        run.show(
            title,
            lang,
            forced=forced,
            replaces=replaces.id if replaces else None,
            detect_ms=detect_ms,
        )
        if run.phase == "writing" and not run.has_words:
            self._spawn(self._watch_slow(run))

    async def _watch_slow(self, run: AnswerRun) -> None:
        due = run.waiting.at + SLOW_AFTER_S
        if run.shown_at >= due:  # never in the same instant as the card itself
            due = run.shown_at + SLOW_AFTER_S
        await self._sleep(due - self._clock())
        run.report_slow()

    def _cancel_answers(self) -> None:
        self._drop_candidate()
        for run in self._cards:
            run.cancel()
        self._cards.clear()
        self._solved = None

    # --- state --------------------------------------------------------

    async def _renew_access(self, *, just_answered: bool = False) -> None:
        if self._access.blocked is not None:
            self._close_open()  # too old to be judged together with the next phrase
        await self._access.renew(
            listening=self._mode == "listening", just_answered=just_answered
        )

    def _access_changed(self) -> None:
        if self._access.blocked is not None:
            self._drop_candidate()
        self._publish_state()

    def _publish_state(self) -> None:
        state: State = ("ready", None)
        if self._mode != "listening":
            state = ("off", None)
        elif self._access.blocked is not None:
            state = ("blocked", self._access.blocked)
        if state != self._state:
            self._state = state
            tell(self._sink.state, *state)

    # --- tasks --------------------------------------------------------

    def _spawn(self, work: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._finished)
        return task

    def _finished(self, task: asyncio.Task[None]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and (e := task.exception()) is not None:
            log_crash("answer task", e)
