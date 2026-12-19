import asyncio
import gc
import logging
import random
import re
import threading
from collections.abc import AsyncIterator, Callable, Iterable, Sequence
from contextlib import aclosing
from dataclasses import dataclass, field, replace
from typing import Any

import pytest

from suflyor_engine.adapters.llm.fake import AnswerStep, FakeLlm, LlmCall, VerdictStep
from suflyor_engine.adapters.storage.keys import MemoryKeyStore
from suflyor_engine.core.answer_service import (
    CLOSE_TIMEOUT_S,
    CONTINUES_WITHIN_S,
    CONVERSATION_SIZE,
    ERROR_CODES,
    HISTORY_SIZE,
    AnswerConfig,
    AnswerService,
)
from suflyor_engine.core.llm_types import DEFAULT_MODELS, LlmError, TextPart
from suflyor_engine.core.model_access import ModelAccess
from suflyor_engine.core.profile import ActiveProfile, Document, Profile, ProfileFile
from suflyor_engine.core.transcript import Utterance

SONNET, OPUS, HAIKU = DEFAULT_MODELS
KEY = "sk-ant-test"
QUESTION = "расскажите о вашем последнем проекте"
QUESTION_2 = "А сколько человек было в команде?"
STATEMENT = "мы вам потом перезвоним"
HALF_1 = "Расскажите, пожалуйста, как вы"
HALF_2 = "решали конфликт в команде?"
SHORT = "Почему так"  # too short to start an answer before the verdict
ANSWER = "- **пункт**\n---\nтело ответа\n@@ general"


class Clock:
    """Time moves only in `advance`; sleepers wake in the order they are due."""

    def __init__(self) -> None:
        self.t = 0.0
        self._sleepers: list[tuple[float, asyncio.Future[None]]] = []

    def __call__(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        if seconds <= 0:
            await asyncio.sleep(0)
            return
        wake = asyncio.get_running_loop().create_future()
        self._sleepers.append((self.t + seconds, wake))
        await wake

    async def advance(self, seconds: float) -> None:
        end = self.t + seconds
        await settle()
        while True:
            self._sleepers = [s for s in self._sleepers if not s[1].done()]
            due = min((at for at, _ in self._sleepers), default=end + 1)
            if due > end:
                break
            self.t = max(self.t, due)
            for at, wake in self._sleepers:
                if at <= due and not wake.done():
                    wake.set_result(None)
            await settle()
        self.t = end
        await settle()


async def settle(turns: int = 30) -> None:
    for _ in range(turns):
        await asyncio.sleep(0)


async def until(done: Callable[[], bool]) -> None:
    """For work in a thread (reading the key), which `settle` does not wait for."""
    async with asyncio.timeout(5):
        while not done():  # noqa: ASYNC110  (nothing tells us that a thread is done)
            await asyncio.sleep(0)
    await settle()


@dataclass
class Sink:
    events: list[tuple[Any, ...]] = field(default_factory=list)
    broken: bool = False

    def _add(self, name: str, *args: Any) -> None:
        self.events.append((name, *args))
        if self.broken:
            raise RuntimeError(f"cannot send {args}")

    def started(self, id, utterance_ids, question, lang, forced, replaces) -> None:
        self._add("started", id, utterance_ids, question, lang, forced, replaces)

    def delta(self, id, part, text) -> None:
        self._add("delta", id, part, text)

    def slow(self, id) -> None:
        self._add("slow", id)

    def done(self, id, sources) -> None:
        self._add("done", id, sources)

    def failed(self, id, code) -> None:
        self._add("failed", id, code)

    def skipped(self, utterance_id, reason, addressee) -> None:
        self._add("skipped", utterance_id, reason, addressee)

    def state(self, state, code) -> None:
        self._add("state", state, code)

    def of(self, name: str) -> list[tuple[Any, ...]]:
        return [e[1:] for e in self.events if e[0] == name]

    def text(self, id: int, part: str) -> str:
        return "".join(t for i, p, t in self.of("delta") if (i, p) == (id, part))

    @property
    def about_answers(self) -> list[tuple[Any, ...]]:
        return [e for e in self.events if e[0] != "state"]


def verdict(
    kind: str = "question",
    question: str = "Вопрос?",
    *,
    continues: bool = False,
    reason: str = "none",
    addressee: str = "",
) -> dict[str, Any]:
    return {
        "verdict": kind,
        "continues_previous": continues,
        "reason": reason,
        "addressee": addressee,
        "question": question,
        "lang": "ru",
    }


SKIP = verdict("skip", "", reason="not_question")


class Rig:
    def __init__(self, llm: FakeLlm, clock: Clock, key: str | None) -> None:
        self.llm = llm
        self.clock = clock
        self.keys = MemoryKeyStore()
        if key:
            self.keys.set("anthropic", key)
        self.sink = Sink()
        self.config = AnswerConfig(SONNET, HAIKU, None)
        self.svc = AnswerService(
            llm, self.keys, lambda: self.config, self.sink, clock, clock.sleep
        )
        self._ids = {"them": 0, "me": 0}

    def expect_warm_up(self) -> None:
        """The detector's warm-up takes a verdict from the script as well."""
        self.llm.verdicts.insert(0, SKIP)

    async def start(self) -> None:
        if self.keys.get("anthropic"):
            self.expect_warm_up()
        await self.svc.start()
        await settle()

    def say_now(
        self, text: str = QUESTION, source: Any = "them", latency_ms: int = 0
    ) -> Utterance:
        self._ids[source] += 1
        end = round(self.clock.t * 1000)
        u = Utterance(source, self._ids[source], text, "ru", end, end)
        self.svc.final(u, latency_ms)
        return u

    async def say(
        self, text: str = QUESTION, source: Any = "them", latency_ms: int = 0
    ) -> Utterance:
        u = self.say_now(text, source, latency_ms)
        await settle()
        return u

    @property
    def answers(self):
        return self.llm.calls_to("answer")

    @property
    def checks(self):
        """Detector requests without the warm-up ones."""
        return [c for c in self.llm.calls_to("classify") if c.timeout_s != 15]

    def volatile(self, n: int = -1) -> str:
        prompt = self.answers[n].prompt
        assert prompt is not None
        return prompt.volatile

    def asked(self, n: int = -1) -> list[str]:
        return lines_of("question", self.volatile(n))


def lines_of(tag: str, text: str) -> list[str]:
    found = re.search(rf"<{tag}>\n(.*?)\n</{tag}>", text, re.DOTALL)
    return found[1].split("\n") if found else []


MakeRig = Callable[..., Rig]


@pytest.fixture
async def make() -> AsyncIterator[MakeRig]:
    """Builds rigs; afterwards closes them and checks that nothing was left behind."""
    rigs: list[Rig] = []
    problems: list[dict[str, Any]] = []
    loop = asyncio.get_running_loop()
    loop.set_exception_handler(lambda _loop, context: problems.append(context))
    before = asyncio.all_tasks()

    def build(
        answers: Iterable[Sequence[AnswerStep]] = (),
        verdicts: Iterable[VerdictStep | Sequence[VerdictStep]] = (),
        *,
        key: str | None = KEY,
        llm: Callable[..., FakeLlm] = FakeLlm,
    ) -> Rig:
        clock = Clock()
        fake = llm(
            answers,
            verdicts,
            default_answer=(ANSWER,),
            default_verdict=verdict(),
            sleep=clock.sleep,
        )
        rig = Rig(fake, clock, key)
        rigs.append(rig)
        return rig

    yield build

    for rig in rigs:
        await rig.svc.aclose()
    await settle()
    assert asyncio.all_tasks() - before - {asyncio.current_task()} == set()
    assert [c for r in rigs for c in r.llm.calls if c.state == "running"] == []
    gc.collect()
    await settle()
    loop.set_exception_handler(None)
    assert problems == []


def profile(
    *names: str, problems: Sequence[str | None] = (), **changes: Any
) -> ActiveProfile:
    files = tuple(
        ProfileFile(n, n, 1, 0, p)
        for n, p in zip(names, problems or [None] * len(names), strict=True)
    )
    base = Profile("p", "Профиль", "", "all", (), None, files)
    documents = tuple(Document(n, (TextPart(f"text of {n}"),)) for n in names)
    return ActiveProfile(replace(base, **changes), documents)


# --- one phrase -------------------------------------------------------------


async def test_detector_and_answer_start_together(make: MakeRig) -> None:
    rig = make([[asyncio.Event()]], [[asyncio.Event(), verdict()]])
    await rig.start()
    rig.say_now()
    assert len(rig.llm.calls) == 2  # only the warm-up: final() itself sends nothing
    await settle()
    assert sorted(c.method for c in rig.llm.calls[2:]) == ["answer", "classify"]
    assert rig.answers[0].model == SONNET
    assert rig.checks[0].model == HAIKU
    assert {c.key for c in rig.llm.calls} == {KEY}


async def test_nothing_shown_before_verdict(make: MakeRig) -> None:
    rig = make(verdicts=[[0.5, verdict(question="О проекте?")]])
    await rig.start()
    u = await rig.say()
    assert rig.answers[0].state == "done"
    assert rig.sink.about_answers == []
    assert rig.svc.history == []
    await rig.clock.advance(0.5)
    [(id, *started)] = rig.sink.of("started")
    assert started == [(u.id,), "О проекте?", "ru", False, None]
    assert rig.sink.text(id, "bullets") == "**пункт**"
    assert rig.sink.text(id, "body") == "тело ответа"
    assert rig.sink.of("done") == [(id, (("general", None),))]
    assert rig.sink.about_answers[0][0] == "started"
    assert rig.sink.about_answers[-1][0] == "done"


@pytest.mark.parametrize("verdict_at", [0.25, 0.75, 1.5])
async def test_verdict_before_between_and_after_the_chunks(
    make: MakeRig, verdict_at: float
) -> None:
    rig = make([[0.5, "- раз\n", 0.5, "---\nтело"]], [[verdict_at, verdict()]])
    await rig.start()
    await rig.say()
    await rig.clock.advance(4)
    [(id, *_)] = rig.sink.of("started")
    assert rig.sink.text(id, "bullets") == "раз"
    assert rig.sink.text(id, "body") == "тело"
    assert len(rig.sink.of("done")) == 1
    assert len(rig.answers) == 1


async def test_text_after_the_verdict_is_shown_as_it_arrives(make: MakeRig) -> None:
    rig = make([["- раз\n", 1.0, "- два"]])
    await rig.start()
    await rig.say()
    [(id, *_)] = rig.sink.of("started")
    assert rig.sink.text(id, "bullets") == "раз"
    assert rig.svc.history[0].state == "writing"
    await rig.clock.advance(1)
    assert rig.sink.text(id, "bullets") == "раз\nдва"
    assert rig.svc.history[0].state == "done"


async def test_skip_cancels_answer_stream(make: MakeRig) -> None:
    rig = make(
        [["- раз\n", asyncio.Event()]],
        [[0.5, verdict("skip", reason="other_person", addressee="Иван")]],
    )
    await rig.start()
    u = await rig.say()
    assert rig.answers[0].state == "running"
    await rig.clock.advance(0.5)
    assert rig.answers[0].state == "cancelled"
    assert rig.sink.about_answers == [("skipped", u.id, "other_person", "Иван")]


async def test_skip_of_a_finished_answer_shows_nothing(make: MakeRig) -> None:
    rig = make(verdicts=[[0.5, SKIP]])
    await rig.start()
    u = await rig.say()
    await rig.clock.advance(10)
    assert rig.sink.about_answers == [("skipped", u.id, "not_question", None)]
    assert rig.svc.history == []


async def test_short_phrase_does_not_start_answer_early(make: MakeRig) -> None:
    rig = make(verdicts=[[0.5, verdict()], SKIP])
    await rig.start()
    await rig.say(SHORT)
    assert rig.answers == []
    await rig.clock.advance(0.5)
    assert len(rig.answers) == 1
    assert len(rig.sink.of("done")) == 1
    await rig.say("Угу.")
    assert len(rig.answers) == 1


# --- several phrases --------------------------------------------------------


async def test_question_in_two_utterances_gives_one_card(make: MakeRig) -> None:
    rig = make(
        [[asyncio.Event()]], [[asyncio.Event()], verdict(question="Весь вопрос?")]
    )
    await rig.start()
    first = await rig.say(HALF_1)
    second = await rig.say(HALF_2)
    assert rig.answers[0].state == rig.checks[0].state == "cancelled"
    assert rig.asked() == [HALF_1, HALF_2]
    assert "conversation" not in rig.volatile()
    assert lines_of("new", rig.checks[1].user) == [f"them: {HALF_1}", f"them: {HALF_2}"]
    [(_, ids, question, *_)] = rig.sink.of("started")
    assert (ids, question) == ((first.id, second.id), "Весь вопрос?")
    assert rig.sink.of("skipped") == []


@pytest.mark.parametrize("chunks", [[1.0, ANSWER], ["- раз\n", 1.0], [ANSWER]])
async def test_phrase_before_the_verdict_restarts_at_any_moment(
    make: MakeRig, chunks: list[AnswerStep]
) -> None:
    """The first answer has no words yet, some of them, or is complete."""
    rig = make([chunks, ["- весь\n"]], [[2.0, verdict()], verdict()])
    await rig.start()
    await rig.say(HALF_1)
    await rig.clock.advance(0.5)
    await rig.say(HALF_2)
    await rig.clock.advance(5)
    assert len(rig.sink.of("started")) == 1
    assert [r.bullets for r in rig.svc.history] == ["весь"]


@pytest.mark.parametrize(
    "chunks", [[1.0, "- раз\n"], ["- раз", 1.0, "\n"], ["- раз\n"]]
)
async def test_confirmed_answer_survives_next_phrase(
    make: MakeRig, chunks: list[AnswerStep]
) -> None:
    rig = make([chunks, ["- другой\n"]], [verdict(), verdict(question="Другой?")])
    await rig.start()
    await rig.say()
    await rig.clock.advance(0.5)
    u = await rig.say(QUESTION_2)
    await rig.clock.advance(5)
    assert [r.bullets for r in rig.svc.history] == ["раз", "другой"]
    assert [r.state for r in rig.svc.history] == ["done", "done"]
    (_, *started) = rig.sink.of("started")[1]
    assert started == [(u.id,), "Другой?", "ru", False, None]
    assert rig.asked() == [QUESTION_2]
    assert lines_of("conversation", rig.volatile()) == [f"them: {QUESTION}"]


async def test_continuation_replaces_card(make: MakeRig) -> None:
    rig = make(
        [["- старый\n", asyncio.Event()], ["- лишний\n"], ["- новый\n"]],
        [verdict(question="Проект?"), verdict(question="На Python?", continues=True)],
    )
    await rig.start()
    first = await rig.say()
    [(old, *_)] = rig.sink.of("started")
    await rig.clock.advance(2)
    second = await rig.say("А именно на Python?")
    assert "<previous_question>Проект?</previous_question>" in rig.checks[1].user
    assert rig.answers[0].state == "cancelled"
    (new, *started) = rig.sink.of("started")[1]
    assert started == [(first.id, second.id), "На Python?", "ru", False, old]
    assert rig.asked() == [first.text, second.text]
    assert [(r.id, r.bullets) for r in rig.svc.history] == [(new, "новый")]
    await rig.clock.advance(20)
    assert [e[0] for e in rig.sink.of("done")] == [new]


async def test_two_continuations_in_a_row(make: MakeRig) -> None:
    more = verdict(question="Ещё?", continues=True)
    rig = make(verdicts=[verdict(), more, more])
    await rig.start()
    said = []
    for text in (QUESTION, "А именно на Python?", "И сколько это заняло?"):
        said.append((await rig.say(text)).id)
        await rig.clock.advance(20)
    cards = rig.sink.of("started")
    assert [ids for _, ids, *_ in cards] == [tuple(said[:n]) for n in (1, 2, 3)]
    assert [replaces for *_, replaces in cards] == [None, cards[0][0], cards[1][0]]
    assert [r.id for r in rig.svc.history] == [cards[2][0]]


async def test_old_card_is_not_continued(make: MakeRig) -> None:
    rig = make(verdicts=[verdict(), verdict(continues=True)])
    await rig.start()
    await rig.say()
    await rig.clock.advance(CONTINUES_WITHIN_S + 1)
    u = await rig.say("А именно на Python?")
    assert "previous_question" not in rig.checks[1].user
    assert len(rig.svc.history) == 2
    (_, ids, *_, replaces) = rig.sink.of("started")[1]
    assert (ids, replaces) == ((u.id,), None)


async def test_me_is_context_only(make: MakeRig) -> None:
    rig = make()
    await rig.start()
    await rig.say("Я работал в банке, верно?", "me")
    assert rig.answers == rig.checks == []
    assert rig.svc.answer_last() is False
    await rig.say()
    assert lines_of("conversation", rig.volatile()) == ["me: Я работал в банке, верно?"]
    assert lines_of("recent", rig.checks[0].user) == ["me: Я работал в банке, верно?"]


async def test_me_between_two_halves_of_a_question(make: MakeRig) -> None:
    rig = make(verdicts=[[asyncio.Event()], verdict()])
    await rig.start()
    await rig.say(HALF_1)
    await rig.say("Да, слушаю вас внимательно", "me")
    assert len(rig.checks) == 1  # what the user says restarts nothing
    assert rig.checks[0].state == "running"
    await rig.say(HALF_2)
    assert rig.asked() == [HALF_1, HALF_2]
    assert lines_of("conversation", rig.volatile()) == [
        "me: Да, слушаю вас внимательно"
    ]
    assert len(rig.sink.of("started")) == 1


# --- the beginning of a question --------------------------------------------


async def test_incomplete_waits_then_answers(make: MakeRig) -> None:
    rig = make(verdicts=[[0.5, verdict("incomplete", "Как вы?")]])
    await rig.start()
    await rig.say(HALF_1)
    await rig.clock.advance(1.25)
    assert rig.sink.about_answers == []
    await rig.clock.advance(0.5)
    assert rig.sink.of("started")[0][2:5] == ("Как вы?", "ru", False)
    assert len(rig.sink.of("done")) == 1


async def test_partial_extends_incomplete_wait(make: MakeRig) -> None:
    rig = make(verdicts=[verdict("incomplete"), verdict(question="Весь?")])
    await rig.start()
    first = await rig.say(HALF_1)
    for _ in range(4):
        await rig.clock.advance(1)
        rig.svc.partial("them")
    assert rig.sink.about_answers == []
    second = await rig.say(HALF_2)
    [(_, ids, question, *_)] = rig.sink.of("started")
    assert (ids, question) == ((first.id, second.id), "Весь?")


async def test_own_speech_does_not_extend_incomplete_wait(make: MakeRig) -> None:
    rig = make(verdicts=[verdict("incomplete")])
    await rig.start()
    await rig.say(HALF_1)
    await rig.clock.advance(1)
    rig.svc.partial("me")
    await rig.say("Да-да", "me")
    await rig.clock.advance(0.5)
    assert len(rig.sink.of("started")) == 1


async def test_stop_drops_the_beginning_of_a_question(make: MakeRig) -> None:
    rig = make(verdicts=[verdict("incomplete")])
    await rig.start()
    await rig.say(HALF_1)
    await rig.svc.stop()
    await rig.clock.advance(10)
    assert rig.sink.about_answers == []


# --- the detector did not answer --------------------------------------------


async def test_detector_timeout_uses_question_mark(make: MakeRig) -> None:
    rig = make(verdicts=[[asyncio.Event()], [asyncio.Event()]])
    await rig.start()
    u = await rig.say("О чём был  ваш последний проект?")
    await rig.clock.advance(2.25)
    assert rig.sink.about_answers == []
    await rig.clock.advance(0.25)
    (_, *started) = rig.sink.of("started")[0]
    assert started == [(u.id,), "О чём был ваш последний проект?", "ru", False, None]
    u = await rig.say(STATEMENT)
    await rig.clock.advance(2.5)
    assert rig.sink.of("skipped") == [(u.id, "check_failed", None)]
    assert len(rig.svc.history) == 1


async def test_unexpected_detector_crash_is_a_failed_check(make: MakeRig) -> None:
    rig = make(verdicts=[RuntimeError("boom")])
    await rig.start()
    u = await rig.say(STATEMENT)
    assert rig.sink.of("skipped") == [(u.id, "check_failed", None)]


# --- answer_last ------------------------------------------------------------


async def test_answer_last_confirms_pending(make: MakeRig) -> None:
    rig = make([["- раз\n", 1.0, "- два"]], [[2.0, SKIP]])
    await rig.start()
    u = await rig.say()
    assert rig.svc.answer_last() is True
    await settle()
    assert rig.checks[0].state == "cancelled"
    [(id, *started)] = rig.sink.of("started")
    assert started == [(u.id,), QUESTION, "ru", True, None]
    await rig.clock.advance(5)
    assert len(rig.answers) == 1
    assert rig.sink.text(id, "bullets") == "раз\nдва"
    assert rig.sink.of("skipped") == []


async def test_answer_last_starts_the_answer_of_a_short_phrase(make: MakeRig) -> None:
    rig = make(verdicts=[[2.0, SKIP]])
    await rig.start()
    await rig.say(SHORT)
    assert rig.svc.answer_last() is True
    await settle()
    assert len(rig.answers) == 1
    assert len(rig.sink.of("done")) == 1


async def test_answer_last_during_incomplete_wait(make: MakeRig) -> None:
    rig = make(verdicts=[verdict("incomplete", "Как вы?")])
    await rig.start()
    await rig.say(HALF_1)
    await rig.clock.advance(0.5)
    assert rig.svc.answer_last() is True
    await rig.clock.advance(5)
    [(_, _, *started)] = rig.sink.of("started")
    assert started == ["Как вы?", "ru", True, None]


async def test_answer_last_during_retry_pause(make: MakeRig) -> None:
    rig = make([[LlmError("overloaded")], ["- раз"]], [[2.0, SKIP]])
    await rig.start()
    await rig.say()
    assert rig.svc.answer_last() is True
    await settle()
    assert len(rig.answers) == 1
    assert [e[0] for e in rig.sink.about_answers] == ["started"]
    await rig.clock.advance(0.5)
    assert len(rig.answers) == 2
    assert [r.bullets for r in rig.svc.history] == ["раз"]


async def test_answer_last_after_skip(make: MakeRig) -> None:
    rig = make(verdicts=[SKIP])
    await rig.start()
    u = await rig.say()
    await rig.clock.advance(20)
    assert rig.svc.answer_last() is True
    await settle()
    [(_, *started)] = rig.sink.of("started")
    assert started == [(u.id,), QUESTION, "ru", True, None]
    assert rig.sink.of("slow") == []  # waiting is counted from the key press
    assert len(rig.sink.of("done")) == 1
    assert len(rig.checks) == 1


async def test_answer_last_takes_only_what_was_said_before_the_question(
    make: MakeRig,
) -> None:
    rig = make()
    await rig.start()
    await rig.say("Добрый день", "me")
    u = await rig.say()
    assert len(rig.sink.of("done")) == 1
    await rig.say("Я сделал сервис доставки", "me")
    assert rig.svc.answer_last() is True
    await settle()
    assert rig.sink.of("started")[1][1] == (u.id,)
    assert rig.asked() == [QUESTION]
    assert lines_of("conversation", rig.volatile()) == ["me: Добрый день"]


async def test_answer_last_to_a_question_the_conversation_has_outgrown(
    make: MakeRig,
) -> None:
    rig = make()
    await rig.start()
    await rig.say()
    for n in range(CONVERSATION_SIZE):
        await rig.say(f"фраза {n}", "me")
    assert rig.svc.answer_last() is True
    await settle()
    assert rig.asked() == [QUESTION]
    assert lines_of("conversation", rig.volatile()) == []


@pytest.mark.parametrize("reply", [SKIP, LlmError("failed")])
async def test_answer_last_answers_all_that_was_skipped_together(
    make: MakeRig, reply: VerdictStep
) -> None:
    rig = make(verdicts=[[asyncio.Event()], reply])
    await rig.start()
    u1 = await rig.say(HALF_1)
    u2 = await rig.say("решали конфликт")
    assert len(rig.sink.of("skipped")) == 1
    assert rig.svc.answer_last() is True
    await settle()
    [(_, ids, title, *_)] = rig.sink.of("started")
    assert ids == (u1.id, u2.id)
    assert title == f"{HALF_1} решали конфликт"
    assert rig.asked() == [u1.text, u2.text]


async def test_answer_last_forgets_the_older_skipped_group(make: MakeRig) -> None:
    rig = make(verdicts=[[asyncio.Event()], SKIP, SKIP])
    await rig.start()
    await rig.say(HALF_1)
    await rig.say(HALF_2)
    u = await rig.say(STATEMENT)
    assert rig.svc.answer_last() is True
    await settle()
    assert rig.sink.of("started")[0][1] == (u.id,)


async def test_answer_last_after_stop(make: MakeRig) -> None:
    rig = make(verdicts=[[2.0, SKIP]])
    await rig.start()
    u1 = await rig.say(HALF_1)
    await rig.svc.stop()
    u2 = await rig.say(HALF_2)  # the last words arrive after the stop
    sent = len(rig.llm.calls)
    await rig.clock.advance(5)
    assert len(rig.llm.calls) == sent
    assert rig.sink.about_answers == []
    assert rig.svc.answer_last() is True
    await settle()
    assert rig.sink.of("started")[0][1] == (u1.id, u2.id)
    assert len(rig.sink.of("done")) == 1
    assert rig.svc.state == ("off", None)


async def test_answer_last_without_speech_returns_false(make: MakeRig) -> None:
    rig = make()
    assert rig.svc.answer_last() is False
    await rig.start()
    assert rig.svc.answer_last() is False
    await settle()
    assert rig.answers == []


async def test_answer_last_twice_does_not_duplicate(make: MakeRig) -> None:
    rig = make([["- лишний"], ["- раз\n", 1.0]], [SKIP])
    await rig.start()
    await rig.say()
    assert rig.svc.answer_last() is True
    assert rig.svc.answer_last() is True
    await settle()
    assert rig.svc.answer_last() is True
    await rig.clock.advance(2)
    assert len(rig.answers) == 2  # the speculative one and the asked one
    assert len(rig.sink.of("started")) == 1


async def test_answer_last_again_replaces_the_whole_card(make: MakeRig) -> None:
    rig = make(
        [[asyncio.Event()], [LlmError("rate_limit")], ["- раз"]],
        [[asyncio.Event()], verdict(question="Весь?")],
    )
    await rig.start()
    u1 = await rig.say(HALF_1)
    u2 = await rig.say(HALF_2)
    [(old, *_)] = rig.sink.of("started")
    assert rig.sink.of("failed") == [(old, "LLM_RATE_LIMIT")]
    await rig.clock.advance(60)
    assert rig.svc.answer_last() is True
    await settle()
    (new, *started) = rig.sink.of("started")[1]
    assert started == [(u1.id, u2.id), "Весь?", "ru", True, old]
    assert rig.asked() == [HALF_1, HALF_2]
    assert [(r.id, r.state) for r in rig.svc.history] == [(new, "done")]


# --- failures ---------------------------------------------------------------


async def test_retry_once_before_first_words(make: MakeRig) -> None:
    network, overloaded = LlmError("network"), LlmError("overloaded")
    rig = make([[network], ["- раз"], [network], [overloaded]])
    await rig.start()
    await rig.say()
    await rig.clock.advance(0.25)
    assert len(rig.answers) == 1
    await rig.clock.advance(0.25)
    assert len(rig.answers) == 2
    assert rig.svc.history[0].state == "done"
    await rig.say(QUESTION_2)
    await rig.clock.advance(5)
    assert len(rig.answers) == 4
    assert rig.sink.of("failed") == [(rig.svc.history[1].id, "LLM_OVERLOADED")]
    assert rig.svc.history[1].code == "LLM_OVERLOADED"


async def test_no_retry_after_first_words(make: MakeRig) -> None:
    rig = make([["- раз\n", LlmError("network")]])
    await rig.start()
    await rig.say()
    await rig.clock.advance(5)
    assert len(rig.answers) == 1
    [r] = rig.svc.history
    assert (r.bullets, r.state, r.code) == ("раз", "failed", "LLM_NETWORK")
    assert rig.sink.of("failed") == [(r.id, "LLM_NETWORK")]


@pytest.mark.parametrize("kind", ["refused", "rate_limit", "rejected", "failed"])
async def test_other_errors_are_not_retried(make: MakeRig, kind: Any) -> None:
    rig = make([[LlmError(kind)]])
    await rig.start()
    await rig.say()
    await rig.clock.advance(5)
    assert len(rig.answers) == 1
    assert rig.sink.of("failed")[0][1] == ERROR_CODES[kind]
    assert rig.svc.state == ("ready", None)


@pytest.mark.parametrize("reply", [[], ["\n \n"], ["@@ general"]])
async def test_answer_without_text_is_a_failure(
    make: MakeRig, reply: list[AnswerStep]
) -> None:
    rig = make([reply])
    await rig.start()
    await rig.say()
    await rig.clock.advance(5)
    assert len(rig.answers) == 1
    assert [e[1] for e in rig.sink.of("failed")] == ["LLM_FAILED"]
    assert rig.sink.of("done") == []


async def test_crash_of_the_client_fails_the_card(make: MakeRig) -> None:
    rig = make([[RuntimeError("boom")]])
    await rig.start()
    await rig.say()
    assert [e[1] for e in rig.sink.of("failed")] == ["LLM_FAILED"]


async def test_failure_before_the_verdict_is_shown_after_it(make: MakeRig) -> None:
    rig = make([[LlmError("refused")]], [[0.5, verdict()]])
    await rig.start()
    await rig.say()
    assert rig.sink.about_answers == []
    await rig.clock.advance(0.5)
    assert [e[0] for e in rig.sink.about_answers] == ["started", "failed"]


async def test_skip_during_retry_pause(make: MakeRig) -> None:
    rig = make([[LlmError("network")]], [[0.25, SKIP]])
    await rig.start()
    await rig.say()
    await rig.clock.advance(5)
    assert len(rig.answers) == 1
    assert [e[0] for e in rig.sink.about_answers] == ["skipped"]


# --- blocked ----------------------------------------------------------------


@pytest.mark.parametrize("first_to_fail", ["answer", "detector"])
async def test_no_requests_after_no_balance(make: MakeRig, first_to_fail: str) -> None:
    no_balance = LlmError("no_balance")
    late = 0.5 if first_to_fail == "detector" else 0.0
    rig = make([[late, no_balance]], [[0.25, no_balance]])
    await rig.start()
    assert rig.svc.state == ("ready", None)
    await rig.say(QUESTION_2)
    await rig.clock.advance(1)
    sent = len(rig.llm.calls)
    for _ in range(3):
        await rig.say(QUESTION_2)
        await rig.clock.advance(300)
    assert len(rig.llm.calls) == sent
    assert rig.sink.events == [
        ("state", "ready", None),
        ("state", "blocked", "LLM_NO_BALANCE"),
    ]


async def test_money_runs_out_for_a_shown_answer(make: MakeRig) -> None:
    rig = make([[0.5, LlmError("no_balance")]])
    await rig.start()
    await rig.say()
    await rig.clock.advance(1)
    assert [e[1] for e in rig.sink.of("failed")] == ["LLM_NO_BALANCE"]
    assert rig.svc.state == ("blocked", "LLM_NO_BALANCE")
    assert len(rig.sink.of("state")) == 2


async def test_blocked_detector_does_not_drop_an_answer_with_words(
    make: MakeRig,
) -> None:
    rig = make([["- раз\n", 1.0, "- два"]], [[0.5, LlmError("bad_model")]])
    await rig.start()
    await rig.say(QUESTION_2)
    await rig.clock.advance(2)
    assert rig.svc.state == ("blocked", "LLM_BAD_MODEL")
    assert [(r.bullets, r.state) for r in rig.svc.history] == [("раз\nдва", "done")]


async def test_key_changed_unblocks(make: MakeRig) -> None:
    rig = make([[asyncio.Event()]], [LlmError("bad_key")])
    await rig.start()
    await rig.say(STATEMENT)
    assert rig.svc.state == ("blocked", "LLM_BAD_KEY")
    rig.keys.set("anthropic", "sk-ant-new")
    rig.expect_warm_up()
    await rig.svc.key_changed()
    await settle()
    assert rig.svc.state == ("ready", None)
    u = await rig.say()
    assert {c.key for c in rig.llm.calls[-2:]} == {"sk-ant-new"}
    assert rig.sink.of("started")[0][1] == (u.id,)  # not together with the old phrase


async def test_config_changed_unblocks(make: MakeRig) -> None:
    rig = make([[LlmError("bad_model")]])
    await rig.start()
    await rig.say()
    assert rig.svc.state == ("blocked", "LLM_BAD_MODEL")
    rig.config = replace(rig.config, answer_model=OPUS)
    rig.expect_warm_up()
    await rig.svc.config_changed()
    assert rig.svc.state == ("ready", None)


async def test_error_of_the_old_key_does_not_block_the_new_one(make: MakeRig) -> None:
    rig = make([[1.0, LlmError("bad_key")]])
    await rig.start()
    await rig.say()
    rig.expect_warm_up()
    await rig.svc.key_changed()
    await rig.clock.advance(1)
    assert [e[1] for e in rig.sink.of("failed")] == ["LLM_BAD_KEY"]
    assert rig.svc.state == ("ready", None)


async def test_key_changed_while_the_old_one_is_being_read(make: MakeRig) -> None:
    rig = make()
    read, old_key_read = rig.keys.get, threading.Event()

    def slow(provider: str) -> str | None:
        old_key_read.wait(5)
        return "sk-ant-old"

    rig.keys.get = slow  # type: ignore[method-assign]
    starting = asyncio.create_task(rig.svc.start())
    await asyncio.sleep(0)
    rig.keys.get = read  # type: ignore[method-assign]
    rig.expect_warm_up()
    await rig.svc.key_changed()
    old_key_read.set()
    await starting
    await rig.say()
    assert {c.key for c in rig.llm.calls} == {KEY}


async def test_start_without_a_key(make: MakeRig) -> None:
    rig = make(key=None)
    await rig.start()
    await rig.say()
    assert rig.llm.calls == []
    assert rig.sink.events == [("state", "blocked", "LLM_NO_KEY")]
    rig.keys.set("anthropic", KEY)
    rig.expect_warm_up()
    await rig.svc.key_changed()
    await settle()
    assert rig.svc.state == ("ready", None)
    assert len(rig.llm.calls_to("warm_up")) == 1


async def test_answer_last_while_blocked_tries_once(make: MakeRig) -> None:
    rig = make([[LlmError("no_balance")]] * 2, [LlmError("no_balance")])
    await rig.start()
    await rig.say(STATEMENT)
    u = await rig.say(QUESTION_2)
    assert rig.svc.answer_last() is True
    await rig.clock.advance(5)
    assert len(rig.answers) == 2
    assert [e[1] for e in rig.sink.of("failed")] == ["LLM_NO_BALANCE"]
    assert rig.sink.of("started")[0][1] == (u.id,)
    assert rig.sink.of("state") == [("ready", None), ("blocked", "LLM_NO_BALANCE")]


async def test_answer_last_that_works_lifts_the_block(make: MakeRig) -> None:
    rig = make([[asyncio.Event()]], [LlmError("no_balance")])
    await rig.start()
    await rig.say()
    assert rig.svc.state[0] == "blocked"
    rig.expect_warm_up()
    assert rig.svc.answer_last() is True
    await settle()
    assert rig.svc.state == ("ready", None)
    assert len(rig.llm.calls_to("warm_up")) == 1  # the answer itself was the warm-up
    await rig.say(QUESTION_2)
    assert len(rig.svc.history) == 2
    await rig.clock.advance(241)
    assert len(rig.llm.calls_to("warm_up")) == 2


async def test_answer_begun_before_the_money_ran_out_lifts_nothing(
    make: MakeRig,
) -> None:
    rig = make(
        [["- раз\n", 1.0, "- два"], [asyncio.Event()]],
        [verdict(), LlmError("no_balance")],
    )
    await rig.start()
    await rig.say()
    await rig.say(STATEMENT)
    await rig.clock.advance(2)
    assert rig.svc.history[0].state == "done"
    assert rig.svc.state == ("blocked", "LLM_NO_BALANCE")


async def test_good_answers_do_not_lift_the_block_of_a_bad_detector_model(
    make: MakeRig,
) -> None:
    rig = make([[asyncio.Event()]], [LlmError("bad_model")])
    await rig.start()
    await rig.say(STATEMENT)
    assert rig.svc.state == ("blocked", "LLM_BAD_MODEL")
    states, sent = rig.sink.of("state"), len(rig.llm.calls)
    for _ in range(3):
        assert rig.svc.answer_last() is True
        await rig.clock.advance(1)
        assert rig.svc.history[-1].state == "done"
    assert rig.sink.of("state") == states
    assert [c.method for c in rig.llm.calls[sent:]] == ["answer"] * 3


async def test_no_retry_if_a_block_arrived_during_the_pause(make: MakeRig) -> None:
    rig = make(
        [[LlmError("network")], [asyncio.Event()]], [verdict(), LlmError("bad_key")]
    )
    await rig.start()
    await rig.say()
    await rig.clock.advance(0.25)
    await rig.say(STATEMENT)
    assert rig.svc.state == ("blocked", "LLM_BAD_KEY")
    sent = len(rig.llm.calls)
    await rig.clock.advance(5)
    assert len(rig.llm.calls) == sent
    [record] = rig.svc.history
    assert rig.sink.of("failed") == [(record.id, "LLM_BAD_KEY")]


async def test_answer_asked_for_while_blocked_is_retried(make: MakeRig) -> None:
    rig = make(
        [[asyncio.Event()], [LlmError("network")], ["- раз"]], [LlmError("bad_model")]
    )
    await rig.start()
    await rig.say(STATEMENT)
    assert rig.svc.answer_last() is True
    await rig.clock.advance(1)
    assert [(r.bullets, r.state) for r in rig.svc.history] == [("раз", "done")]


def model_access(rig: Rig) -> ModelAccess:
    """On its own, to block it at a moment that the service cannot be stopped at."""
    return ModelAccess(
        rig.llm,
        rig.keys,
        lambda: rig.config,
        rig.clock,
        rig.clock.sleep,
        asyncio.create_task,
        lambda: None,
    )


async def test_block_before_the_warm_up_began_stops_it(make: MakeRig) -> None:
    rig = make()
    access = model_access(rig)
    await access.renew(listening=True)
    access.block_on(LlmError("no_balance"), access.epoch)
    await settle()
    assert rig.llm.calls == []


async def test_answer_last_without_a_key_says_why(make: MakeRig) -> None:
    rig = make(key=None)
    await rig.start()
    await rig.say()
    assert rig.svc.answer_last() is True
    await until(lambda: bool(rig.sink.of("failed")))
    assert rig.sink.of("failed")[0][1] == "LLM_NO_KEY"


async def test_key_store_failure_is_reported_and_not_remembered(make: MakeRig) -> None:
    rig = make()
    read = rig.keys.get

    def broken(provider: str) -> str | None:
        raise OSError("credential manager")

    rig.keys.get = broken  # type: ignore[method-assign]
    await rig.svc.start()
    assert rig.svc.state == ("ready", None)
    rig.say_now(QUESTION_2)
    await until(lambda: bool(rig.sink.of("failed")))
    assert rig.sink.of("failed")[0][1] == "LLM_FAILED"
    rig.keys.get = read  # type: ignore[method-assign]
    rig.say_now(QUESTION)
    await until(lambda: bool(rig.sink.of("done")))


# --- sessions ---------------------------------------------------------------


class StubbornLlm(FakeLlm):
    """Does not stop when cancelled; delivers its reply once `release` is set."""

    stubborn = False

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.release = asyncio.Event()

    async def _hold(self) -> None:
        while self.stubborn and not self.release.is_set():
            try:
                await self.release.wait()
            except asyncio.CancelledError:
                pass

    async def answer(self, key, model, prompt, thorough=False):
        await self._hold()
        async with aclosing(super().answer(key, model, prompt, thorough)) as reply:
            async for item in reply:
                yield item

    async def classify(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        await self._hold()
        return await super().classify(*args, **kwargs)


async def test_restart_drops_late_answer(make: MakeRig) -> None:
    rig = make([["- старый\n", 1.0, "- хвост"]])
    await rig.start()
    await rig.say()
    assert len(rig.sink.of("started")) == 1
    await rig.svc.stop()
    await rig.start()
    seen = len(rig.sink.events)
    await rig.clock.advance(10)
    assert rig.sink.events[seen:] == []
    assert rig.svc.history == []
    assert rig.answers[0].state == "cancelled"


async def test_late_result_of_a_cancelled_task_is_dropped(make: MakeRig) -> None:
    rig = make(llm=StubbornLlm)
    llm = rig.llm
    assert isinstance(llm, StubbornLlm)
    await rig.start()
    await rig.say()
    first = rig.sink.of("started")[0][0]
    llm.stubborn = True
    await rig.say(QUESTION_2)  # its check and answer are still under way
    await rig.svc.stop()
    await rig.start()
    seen = len(rig.sink.events)
    llm.release.set()
    await settle()
    assert len(rig.answers) == 2  # the late answer did come
    assert rig.sink.events[seen:] == []
    assert rig.svc.history == []
    await rig.say("Какая у вас была роль?")
    assert rig.sink.of("started")[-1][0] > first
    assert len(rig.svc.history) == 1


async def test_late_text_of_a_shown_answer_is_dropped(make: MakeRig) -> None:
    rig = make(llm=StubbornLlm)
    llm = rig.llm
    assert isinstance(llm, StubbornLlm)
    await rig.start()
    rig.say_now()
    assert rig.svc.answer_last() is True  # shown before the request is sent
    llm.stubborn = True
    await settle()
    await rig.svc.stop()
    await rig.start()
    seen = len(rig.sink.events)
    llm.release.set()
    await settle()
    assert len(rig.answers) == 1
    assert rig.sink.events[seen:] == []


async def test_stop_and_start_at_the_same_time(make: MakeRig) -> None:
    rig = make([["- старый\n", asyncio.Event()]], [verdict(), SKIP])
    await rig.start()
    await rig.say()
    await asyncio.gather(rig.svc.stop(), rig.svc.start(), rig.svc.stop())
    await settle()
    assert rig.svc.state == ("off", None)
    await asyncio.gather(rig.svc.start(), rig.svc.stop(), rig.svc.start())
    await settle()
    assert rig.svc.state == ("ready", None)
    assert rig.svc.history == []
    assert [c.state for c in rig.answers] == ["cancelled"]
    assert len(rig.llm.calls_to("warm_up")) == 2
    await rig.say()
    assert len(rig.svc.history) == 1


async def test_stop_while_start_reads_the_key(make: MakeRig) -> None:
    rig = make()
    starting = asyncio.create_task(rig.svc.start())
    await asyncio.sleep(0)
    await rig.svc.stop()
    await starting
    await settle()
    assert rig.svc.state == ("off", None)
    assert rig.llm.calls == []


async def test_start_clears_context(make: MakeRig) -> None:
    rig = make(verdicts=[verdict()])
    await rig.start()
    await rig.say("Старый разговор про банк?")
    old = rig.svc.history[0].id
    await rig.svc.stop()
    await rig.start()
    assert rig.svc.history == []
    assert rig.svc.answer_last() is False
    rig.llm.verdicts.append(verdict(continues=True))
    u = await rig.say()
    assert "conversation" not in rig.volatile()
    assert "recent" not in rig.checks[-1].user
    assert "previous_question" not in rig.checks[-1].user
    assert rig.svc.history[0].id > old
    assert rig.sink.of("started")[1][1] == (u.id,)


async def test_stop_keeps_confirmed_answer(make: MakeRig) -> None:
    rig = make(
        [["- раз\n", 1.0, "- два"], [asyncio.Event()]], [verdict(), [asyncio.Event()]]
    )
    await rig.start()
    await rig.say()
    await rig.say(QUESTION_2)
    await rig.svc.stop()
    await settle()
    assert rig.svc.state == ("off", None)
    assert rig.answers[1].state == rig.checks[1].state == "cancelled"
    await rig.clock.advance(1)
    assert [(r.bullets, r.state) for r in rig.svc.history] == [("раз\nдва", "done")]
    await rig.clock.advance(1000)
    assert len(rig.llm.calls_to("warm_up")) == 1


async def test_history_keeps_the_last_cards(make: MakeRig) -> None:
    rig = make()
    await rig.start()
    for _ in range(HISTORY_SIZE + 3):
        await rig.say()
    assert len(rig.svc.history) == HISTORY_SIZE
    assert rig.svc.history[-1].id == rig.sink.of("started")[-1][0]


# --- warm-up and settings ---------------------------------------------------


async def test_warm_up_on_start_and_after_idle(make: MakeRig) -> None:
    rig = make(verdicts=[SKIP])
    await rig.start()
    assert [c.model for c in rig.llm.calls_to("warm_up")] == [SONNET]
    [check] = rig.llm.calls_to("classify")
    assert (check.model, check.timeout_s) == (HAIKU, 15)
    await rig.clock.advance(100)
    await rig.say()  # goes to the answer model, so the cache is fresh again
    await rig.clock.advance(239)
    assert len(rig.llm.calls_to("warm_up")) == 1
    await rig.clock.advance(2)
    assert len(rig.llm.calls_to("warm_up")) == 2
    await rig.clock.advance(241)
    assert len(rig.llm.calls_to("warm_up")) == 3
    assert len(rig.llm.calls_to("classify")) == 2


async def test_warm_up_failure_is_only_logged(make: MakeRig) -> None:
    rig = make()
    rig.llm.errors["warm_up"] = LlmError("overloaded")
    await rig.start()
    assert rig.svc.state == ("ready", None)
    assert rig.sink.about_answers == []
    await rig.clock.advance(241)
    assert len(rig.llm.calls_to("warm_up")) == 2


async def test_warm_up_finds_a_bad_key(make: MakeRig) -> None:
    rig = make()
    rig.llm.errors["warm_up"] = LlmError("bad_key")
    await rig.start()
    assert rig.svc.state == ("blocked", "LLM_BAD_KEY")
    await rig.clock.advance(1000)
    assert len(rig.llm.calls_to("warm_up")) == 1


async def test_profile_change_rewarms_and_applies_to_next_question(
    make: MakeRig,
) -> None:
    rig = make([["- раз\n", 1.0, "- два"]])
    await rig.start()
    await rig.say()
    rig.config = AnswerConfig(
        OPUS, HAIKU, profile("cv.pdf", mode="only_me", names=("Иван",))
    )
    rig.expect_warm_up()
    await rig.svc.config_changed()
    await rig.clock.advance(1)
    assert rig.svc.history[0].bullets == "раз\nдва"
    warm = rig.llm.calls_to("warm_up")[-1]
    assert warm.model == OPUS
    assert warm.prompt is not None
    assert "cv.pdf" in str(warm.prompt.stable)
    await rig.say(QUESTION_2)
    assert rig.answers[-1].model == OPUS
    assert rig.answers[-1].prompt is not None
    assert rig.answers[-1].prompt.stable == warm.prompt.stable
    assert "Иван" in rig.checks[-1].system


async def test_settings_changed_while_off_send_nothing(make: MakeRig) -> None:
    rig = make()
    await rig.svc.config_changed()
    await rig.svc.key_changed()
    await settle()
    assert rig.llm.calls == []
    assert rig.sink.events == []


# --- what the user sees while waiting ---------------------------------------


async def test_block_while_the_warm_up_reads_the_key_stops_it(make: MakeRig) -> None:
    rig = make()
    reading, go_on = threading.Event(), threading.Event()

    def broken(provider: str) -> str | None:
        raise OSError("credential manager")

    def slow(provider: str) -> str | None:
        reading.set()
        go_on.wait(5)
        return KEY

    access = model_access(rig)
    rig.keys.get = broken  # type: ignore[method-assign]
    await access.renew(listening=True)  # so the warm-up has to read the key again
    rig.keys.get = slow  # type: ignore[method-assign]
    await until(reading.is_set)
    access.block_on(LlmError("no_balance"), access.epoch)
    go_on.set()
    await until(lambda: len(asyncio.all_tasks()) == 1)
    assert rig.llm.calls == []


async def test_slow_is_reported_once(make: MakeRig) -> None:
    rig = make([[7.0, "- раз\n", 10.0, "- два"]])
    await rig.start()
    await rig.say(latency_ms=1000)
    await rig.clock.advance(3.75)
    assert rig.sink.of("slow") == []
    await rig.clock.advance(0.25)  # 5 s after the end of the phrase
    [(id, *_)] = rig.sink.of("started")
    assert rig.sink.of("slow") == [(id,)]
    await rig.clock.advance(30)
    assert rig.sink.of("slow") == [(id,)]
    assert rig.svc.history[0].state == "done"


async def test_card_shown_late_is_not_slow_at_once(make: MakeRig) -> None:
    rig = make([[asyncio.Event()]], [verdict("incomplete")])
    await rig.start()
    await rig.say(HALF_1)
    for _ in range(6):
        await rig.clock.advance(1)
        rig.svc.partial("them")
    await rig.clock.advance(1.5)  # shown 7.5 s after the phrase
    assert len(rig.sink.of("started")) == 1
    await rig.clock.advance(4.75)
    assert rig.sink.of("slow") == []
    await rig.clock.advance(0.25)
    assert len(rig.sink.of("slow")) == 1


async def test_answer_with_words_is_not_slow(make: MakeRig) -> None:
    rig = make([["- раз\n", 10.0, "- два"]])
    await rig.start()
    await rig.say()
    await rig.clock.advance(30)
    assert rig.sink.of("slow") == []


async def test_source_numbers_become_file_names(make: MakeRig) -> None:
    rig = make([["- раз\n---\nтело\n@@ 2, 7, general"]])
    rig.config = AnswerConfig(
        SONNET,
        HAIKU,
        profile("a.pdf", "bad.pdf", "c.md", problems=(None, "FILE_BROKEN", None)),
    )
    await rig.start()
    await rig.say()
    sources = (("file", "c.md"), ("general", None))
    assert rig.sink.of("done")[0][1] == sources
    assert rig.svc.history[0].sources == sources


# --- log --------------------------------------------------------------------


def answer_lines(caplog: pytest.LogCaptureFixture) -> list[dict[str, str]]:
    return [
        dict(re.findall(r"(\w+)=(\S+)", r.getMessage()))
        for r in caplog.records
        if re.match(r"answer id=\d+ utt=", r.getMessage())
    ]


async def test_shown_ms_counts_from_phrase_end(
    make: MakeRig, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    rig = make([[0.5, "- раз\n", 1.0, "- два"]], [[0.75, verdict()]])
    await rig.start()
    u = await rig.say(latency_ms=400)
    await rig.clock.advance(5)
    [line] = answer_lines(caplog)
    assert line == {
        "id": str(rig.svc.history[0].id),
        "utt": str(u.id),
        "stt_ms": "400",
        "detect_ms": "750",
        "first_ms": "500",
        "shown_ms": "1150",
        "total_ms": "1900",
        "model": SONNET.id,
        "in": "100",
        "cached": "1000",
        "wrote": "0",
        "out": "50",
        "outcome": "done",
    }


@pytest.mark.parametrize(
    ("reply", "outcome"),
    [
        (verdict(), "question"),
        (verdict("incomplete"), "incomplete"),
        (SKIP, "skip:not_question"),
        (verdict("skip", reason="other_person"), "skip:other_person"),
        (LlmError("refused"), "error:refused"),
        (LlmError("bad_key"), "error:bad_key"),
        (RuntimeError("boom"), "error:failed"),
    ],
)
async def test_every_finished_check_is_logged(
    make: MakeRig,
    caplog: pytest.LogCaptureFixture,
    reply: VerdictStep,
    outcome: str,
) -> None:
    caplog.set_level(logging.INFO)
    rig = make(verdicts=[[asyncio.Event()], [0.5, reply]])
    await rig.start()
    u1 = await rig.say(HALF_1)  # its check is cancelled, not finished
    u2 = await rig.say(STATEMENT)
    await rig.clock.advance(5)
    lines = [m for m in caplog.messages if m.startswith("check ")]
    utt = f"{u1.id}+{u2.id}"
    assert lines == [
        f"check utt={utt} detect_ms=500 outcome={outcome} model={HAIKU.id}"
    ]


async def test_hidden_answer_that_failed_is_logged_as_failed(
    make: MakeRig, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    rig = make([[LlmError("refused")]], [[0.5, SKIP]])
    await rig.start()
    await rig.say()
    await rig.clock.advance(1)
    [line] = answer_lines(caplog)
    assert (line["outcome"], line["code"]) == ("failed", "LLM_REFUSED")


async def test_every_answer_is_logged_once(
    make: MakeRig, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    rig = make(
        [[ANSWER], [asyncio.Event()], [LlmError("refused")]],
        [SKIP, [0.5, SKIP], verdict()],
    )
    await rig.start()
    for _ in range(3):
        await rig.say()
        await rig.clock.advance(1)
    rig.say_now()
    await rig.svc.stop()  # before the tasks of this phrase ran at all
    await settle()
    lines = answer_lines(caplog)
    assert [x["outcome"] for x in lines] == [
        "cancelled",
        "cancelled",
        "failed",
        "cancelled",
    ]
    assert len({x["id"] for x in lines}) == 4


async def test_log_has_no_texts(
    make: MakeRig, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    secret = "СЕКРЕТ"
    rig = make(
        [[f"- {secret}\n---\n{secret}"], [RuntimeError(secret)]],
        [
            verdict(question=secret),
            RuntimeError(secret),
            verdict("skip", secret, reason="other_person", addressee=secret),
        ],
        key=f"sk-{secret}",
    )
    rig.config = AnswerConfig(
        SONNET, HAIKU, profile(f"{secret}.pdf", note=secret, names=(secret,))
    )
    await rig.start()
    rig.sink.broken = True
    for _ in range(3):
        await rig.say(f"Кто такой {secret} на самом деле?")
        await rig.clock.advance(6)
    assert len(answer_lines(caplog)) == 3
    logged = "\n".join(logging.Formatter().format(r) for r in caplog.records)
    assert "RuntimeError" in logged
    assert secret not in logged


# --- robustness -------------------------------------------------------------


async def test_failing_sink_does_not_stop_the_service(make: MakeRig) -> None:
    rig = make([["- раз\n", 6.0], [LlmError("refused")]], [verdict(), verdict(), SKIP])
    rig.sink.broken = True
    await rig.start()
    for _ in range(3):
        await rig.say()
        await rig.clock.advance(10)
    assert [r.state for r in rig.svc.history] == ["done", "failed"]
    assert len(rig.sink.of("skipped")) == 1
    rig.sink.broken = False
    await rig.say()
    assert len(rig.sink.of("done")) == 2


async def test_aclose_is_bounded(make: MakeRig) -> None:
    rig = make(llm=StubbornLlm)
    llm = rig.llm
    assert isinstance(llm, StubbornLlm)
    await rig.start()
    llm.stubborn = True
    await rig.say()
    closing = asyncio.create_task(rig.svc.aclose())
    await settle()
    assert not closing.done()
    assert CLOSE_TIMEOUT_S <= 1
    await rig.clock.advance(CLOSE_TIMEOUT_S)
    assert closing.done()
    seen = len(rig.sink.events)
    llm.release.set()
    await settle()
    assert rig.sink.events[seen:] == []


async def test_nothing_happens_after_aclose(make: MakeRig) -> None:
    rig = make([["- раз\n", asyncio.Event()]])
    await rig.start()
    await rig.say()
    seen = len(rig.sink.events)
    await rig.svc.aclose()
    assert asyncio.all_tasks() == {asyncio.current_task()}
    assert rig.answers[0].state == "cancelled"
    sent = len(rig.llm.calls)
    await rig.say()
    assert rig.svc.answer_last() is False
    await rig.svc.start()
    await rig.svc.key_changed()
    await rig.svc.stop()
    await settle()
    assert len(rig.llm.calls) == sent
    assert rig.sink.events[seen:] == []


# --- any order of events ----------------------------------------------------


class CheckedSink(Sink):
    """Notes every event that a client could not make sense of."""

    def __init__(self, clock: Clock) -> None:
        super().__init__()
        self.clock = clock
        self.problems: list[str] = []
        self.said: set[int] = set()  # in this session
        self.writing: dict[int, float] = {}  # cards without an end: when shown
        self.cards: set[int] = set()  # on screen
        self.last_id = 0
        self.last_state: tuple[str, str | None] = ("off", None)

    def new_session(self) -> None:
        self.said.clear()
        self.writing.clear()
        self.cards.clear()

    def _expect(self, ok: bool, event: tuple[Any, ...]) -> None:
        if not ok:
            self.problems.append(f"t={self.clock.t} {event}")

    def _add(self, name: str, *args: Any) -> None:
        event = (name, *args)
        if name == "started":
            id, ids, _, _, _, replaces = args
            self._expect(id > self.last_id, event)
            self._expect(set(ids) <= self.said and [*ids] == sorted({*ids}), event)
            self._expect(replaces is None or replaces in self.cards, event)
            self.cards.discard(replaces)
            if replaces is not None:
                self.writing.pop(replaces, None)
            self.cards.add(id)
            self.writing[id] = self.clock.t
            self.last_id = id
        elif name == "skipped":
            self._expect(args[0] in self.said, event)
            self._expect(self.last_state[0] == "ready", event)
        elif name == "state":
            self._expect(args != self.last_state, event)
            self.last_state = args
        else:
            id = args[0]
            self._expect(id in self.writing, event)
            if name == "slow":
                self._expect(self.clock.t > self.writing.get(id, 0), event)
                self._expect((id,) not in self.of("slow"), event)
                self._expect(id not in [d[0] for d in self.of("delta")], event)
            elif name in ("done", "failed"):
                self.writing.pop(id, None)
        super()._add(name, *args)


class CheckedCalls(list[LlmCall]):
    """Notes requests sent although answers are off or blocked."""

    def __init__(self, sink: CheckedSink) -> None:
        super().__init__()
        self.sink = sink
        self.allowed_while_blocked = 0

    def append(self, call: LlmCall) -> None:
        super().append(call)
        state = self.sink.last_state[0]
        if call.method == "answer":
            if state == "blocked":
                self.allowed_while_blocked -= 1
                self.sink._expect(self.allowed_while_blocked >= 0, (call.method, state))
        else:
            self.sink._expect(state == "ready", (call.method, state))


def random_pause(rng: random.Random) -> float:
    return rng.choice([0, 0, 0.25, 0.5, 1, 2, 4])


def random_answer(rng: random.Random, errors: float) -> list[AnswerStep]:
    script: list[AnswerStep] = []
    for chunk in ("- СЕКРЕТ\n", "- два\n---\n", "тело\n@@ general"):
        script.append(random_pause(rng))
        if rng.random() < errors:
            return [*script, random_error(rng)]
        script.append(chunk)
    return script


def random_verdict(rng: random.Random, errors: float) -> list[VerdictStep]:
    if rng.random() < errors:
        return [random_pause(rng), random_error(rng)]
    kind = rng.choice(["question", "question", "incomplete", "skip"])
    reply = verdict(kind, "СЕКРЕТ?", continues=rng.random() < 0.3)
    return [random_pause(rng), reply]


def random_error(rng: random.Random) -> Exception:
    kinds: list[Any] = [k for k in ERROR_CODES if k != "no_key"]
    if rng.random() < 0.1:
        return RuntimeError("СЕКРЕТ")
    return LlmError(rng.choice(kinds))


@pytest.mark.parametrize("seed", range(40))
async def test_any_order_of_events_makes_sense(
    make: MakeRig,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    seed: int,
) -> None:
    async def at_once(work: Callable[..., Any], *args: Any) -> Any:
        return work(*args)  # a real thread would make the order random

    monkeypatch.setattr(asyncio, "to_thread", at_once)
    caplog.set_level(logging.INFO)
    rng = random.Random(seed)
    errors = (0, 0.05, 0.2, 0.5)[seed % 4]
    rig = make(
        [random_answer(rng, errors) for _ in range(300)],
        [random_verdict(rng, errors) for _ in range(300)],
    )
    sink = CheckedSink(rig.clock)
    calls = rig.llm.calls = CheckedCalls(sink)
    svc = AnswerService(
        rig.llm, rig.keys, lambda: rig.config, sink, rig.clock, rig.clock.sleep
    )
    rig.svc, rig.sink = svc, sink

    await svc.start()
    actions = ["them"] * 8 + ["me", "partial", "partial"] + ["last"] * 3
    actions += ["start", "stop", "key", "config"]
    for _ in range(60):
        if rng.random() < 0.5:
            await settle(rng.randint(1, 3))
        else:
            await rig.clock.advance(rng.choice([0.25, 0.5, 1, 1.5, 3, 30, 250]))
        match rng.choice(actions):
            case "them":
                sink.said.add(rig._ids["them"] + 1)
                rig.say_now(rng.choice([QUESTION_2, STATEMENT, "Угу."]))
            case "me":
                rig.say_now("СЕКРЕТ", "me")
            case "partial":
                svc.partial("them")
            case "last":
                calls.allowed_while_blocked += 2  # one request and one retry
                assert svc.answer_last() is bool(sink.said)
            case "start":
                sink.new_session()
                await svc.start()
            case "stop":
                await svc.stop()
            case "key":
                await svc.key_changed()
            case "config":
                await svc.config_changed()
    await rig.clock.advance(60)
    assert sink.writing == {}
    assert {r.id for r in svc.history} == sink.cards
    assert svc.state == sink.last_state
    seen = len(sink.events)
    await svc.aclose()
    await rig.clock.advance(60)
    assert len(sink.events) == seen
    assert sink.problems == []
    logged = sorted(int(line["id"]) for line in answer_lines(caplog))
    assert logged == list(range(1, len(logged) + 1))
    assert "СЕКРЕТ" not in caplog.text
