"""One card of a task on the screen: the picture, the start, the solution."""

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

import pytest
from answer_rig import IMAGE, KEY, OPUS, Clock, Sink, lines_of, profile, settle

from suflyor_engine.adapters.llm.fake import AnswerStep, FakeLlm
from suflyor_engine.adapters.screen.fake import FakeGrabber
from suflyor_engine.core.llm_types import LlmError, LlmUsage, Prompt
from suflyor_engine.core.profile import ActiveProfile
from suflyor_engine.core.screen_prompt import CHECK_SYSTEM, START_SYSTEM
from suflyor_engine.core.screen_run import (
    ASKED_ABOUT_S,
    CHECK_LIMIT_S,
    REPEAT_WITHIN_S,
    START_LIMIT_S,
    ScreenRun,
)
from suflyor_engine.core.screen_types import ScreenError, ScreenRect
from suflyor_engine.core.transcript import Utterance

RECT = ScreenRect(-1920, 0, 800, 600)
START = "Так, тело падает. Начну с энергии."
SOLUTION = (
    "= 10 м/с\n- **энергия**\n```python\nv = 10\n```\n---\nЗначит, десять.\n@@ general"
)
QUICK = "= C. is cooking\n---\nБо є слово now."
FIX = "= B. cooks\n---\nБо це щоранку."
SAID = (Utterance("them", 1, "Решите задачу", "ru", 0, 900),)


class Card:
    """A run on its own, without the service."""

    def __init__(
        self,
        *answers: Sequence[AnswerStep],
        grabber: FakeGrabber | None = None,
        active: ActiveProfile | None = None,
    ) -> None:
        self.clock = Clock()
        self.sink = Sink()
        self.llm = FakeLlm(answers, sleep=self.clock.sleep)
        self.grabber = grabber or FakeGrabber(IMAGE)
        self.block: str | None = None
        self.get_key: Callable[[], Awaitable[str]] = self._key
        self.run = ScreenRun(
            7, RECT, OPUS, active, self.sink, self.clock, self.clock.sleep
        )
        self.run.show(None)
        self.error: LlmError | None = None

    async def _key(self) -> str:
        return KEY

    async def _solve(self) -> None:
        self.error = await self.run.solve(
            self.llm, self.grabber, self.get_key, SAID, lambda: self.block
        )

    def begin(self) -> asyncio.Task[None]:
        self.run.task = asyncio.create_task(self._solve())
        return self.run.task

    async def finish(self, seconds: float = 0) -> LlmError | None:
        work = self.begin()
        await self.clock.advance(seconds)
        assert work.done()
        return self.error

    def prompt(self, n: int) -> Prompt:
        prompt = self.llm.calls[n].prompt
        assert prompt is not None
        return prompt

    def said(self, n: int = -1) -> list[str]:
        """The start the solution was told about."""
        return lines_of("said", self.prompt(n).volatile)

    def text(self, part: str) -> str:
        return self.sink.text(7, part)

    @property
    def last_event(self) -> tuple[Any, ...]:
        return self.sink.events[-1]


def screen_lines(caplog: pytest.LogCaptureFixture) -> list[dict[str, str]]:
    return [
        dict(re.findall(r"(\w+)=(\S+)", m))
        for m in caplog.messages
        if re.match(r"screen id=\d+ rect=", m)
    ]


# --- the usual order --------------------------------------------------------


async def test_picture_then_start_then_solution() -> None:
    card = Card([START], [SOLUTION])
    assert card.sink.events == [("screen_started", 7, None)]  # before the picture
    assert await card.finish() is None
    assert card.grabber.rects == [RECT]
    order = list(
        dict.fromkeys(e[2] if e[0] == "delta" else e[0] for e in card.sink.events)
    )
    assert order == [
        "screen_started",
        "start",
        "result",
        "bullets",
        "code",
        "body",
        "done",
    ]
    assert {p: card.text(p) for p in order[1:-1]} == {
        "start": START,
        "result": "10 м/с",
        "bullets": "**энергия**",
        "code": "v = 10",
        "body": "Значит, десять.",
    }
    assert card.last_event == ("done", 7, (("general", None),))


STEPS = "- первый вызов: [1]\n- третий: [1, 3]\n"


async def test_steps_written_first_are_shown_below_the_whole_result() -> None:
    """The result must not push down what is being read."""
    reply = [STEPS, "= 1 — B\n", "= 2 — А\n", "---\n", "Так."]
    card = Card(["?"], reply)
    await card.finish()
    parts = [e[2] for e in card.sink.events if e[0] == "delta"]
    assert list(dict.fromkeys(parts)) == ["result", "bullets", "body"]
    assert parts.index("bullets") > max(
        i for i, part in enumerate(parts) if part == "result"
    )
    assert card.text("result") == "1 — B\n2 — А"
    assert card.text("bullets") == "первый вызов: [1]\nтретий: [1, 3]"


async def test_formula_in_the_steps_is_not_shown_as_the_result() -> None:
    card = Card(
        ["?"],
        ["- v² = 2gh\n= 2·10·5\n", "= 100\n- корень\n", "= 10 м/с\n", "---\nТак."],
    )
    await card.finish()
    assert card.text("result") == "10 м/с"
    assert card.text("bullets") == "v² = 2gh = 2·10·5 = 100\nкорень"


async def test_solution_cut_after_a_formula_is_asked_for_again() -> None:
    card = Card(["?"], ["- a\n= 2·5\n= 1", LlmError("network")], [SOLUTION])
    await card.finish(5)
    assert card.text("result") == "10 м/с"


async def test_steps_without_a_result_are_shown_at_the_end() -> None:
    card = Card(["?"], [STEPS])
    await card.finish()
    assert card.text("bullets").startswith("первый")


async def test_a_solution_cut_in_its_steps_is_asked_for_again() -> None:
    card = Card(["?"], [STEPS, LlmError("network")], [SOLUTION])
    await card.finish(5)
    assert card.text("bullets") == "**энергия**"
    assert card.last_event[0] == "done"


async def test_start_is_quick_and_the_solution_thorough_with_the_same_model() -> None:
    card = Card([START], [SOLUTION], active=profile("cv.pdf"))
    await card.finish()
    start, solution = card.llm.calls
    assert [start.thorough, solution.thorough] == [False, True]
    assert [start.model, solution.model] == [OPUS, OPUS]
    assert [card.prompt(0).images, card.prompt(1).images] == [(IMAGE,), (IMAGE,)]
    assert card.prompt(0).system == START_SYSTEM
    assert card.prompt(0).stable == () and card.prompt(1).stable != ()
    for n in (0, 1):
        assert lines_of("conversation", card.prompt(n).volatile) == [
            "them: Решите задачу"
        ]
    assert card.said(0) == []
    assert card.said() == [START]


async def test_start_is_shown_as_it_arrives_and_trimmed() -> None:
    card = Card(["\n Так, ", "тело", 1.0, " падает.\n", "\n"], [asyncio.Event()])
    card.begin()
    await settle()
    assert card.text("start") == "Так, тело"
    await card.clock.advance(1)
    assert card.text("start") == "Так, тело падает."
    assert card.said() == ["Так, тело падает."]
    card.run.cancel()
    await settle()


async def test_sources_are_files_of_the_profile() -> None:
    card = Card([START], ["= да\n---\nДа.\n@@ 2,9"], active=profile("a.pdf", "b.pdf"))
    await card.finish()
    assert card.last_event == ("done", 7, (("file", "b.pdf"),))


async def test_record_has_every_part() -> None:
    card = Card([START], [SOLUTION])
    assert card.run.record().state == "writing"
    await card.finish()
    r = card.run.record()
    assert (r.kind, r.id, r.question, r.lang) == ("screen", 7, "", "other")
    assert (r.start, r.result, r.bullets) == (START, "10 м/с", "**энергия**")
    assert (r.code_text, r.body) == ("v = 10", "Значит, десять.")
    assert (r.sources, r.state, r.code) == ((("general", None),), "done", None)


# --- the start may go wrong -------------------------------------------------


@pytest.mark.parametrize(
    ("script", "kept"),
    [
        ([LlmError("network")], ""),
        ([LlmError("overloaded")], ""),
        ([LlmError("refused")], ""),
        ([LlmError("rate_limit")], ""),
        ([RuntimeError("boom")], ""),
        (["  \n"], ""),
        ([LlmUsage(1, 0, 0, 1)], ""),
        (["Так, у нас", LlmError("network")], "Так, у нас"),
    ],
)
async def test_solution_comes_whatever_the_start_does(
    script: list[AnswerStep], kept: str
) -> None:
    card = Card(script, [SOLUTION])
    assert await card.finish() is None
    assert card.text("start") == kept
    assert card.said() == ([kept] if kept else [])
    assert len(card.llm.calls) == 2  # the start is never repeated
    assert card.last_event[0] == "done"


@pytest.mark.parametrize("before", [[], ["Так, у нас"]])
async def test_start_that_hangs_is_cut(before: list[AnswerStep]) -> None:
    card = Card([*before, asyncio.Event(), " ещё"], [SOLUTION])
    work = card.begin()
    await card.clock.advance(START_LIMIT_S - 0.01)
    assert len(card.llm.calls) == 1
    await card.clock.advance(0.01)
    assert card.llm.calls[0].state == "cancelled"  # closed: it costs money
    kept = "".join(str(x) for x in before)
    assert card.text("start") == kept
    assert card.said() == ([kept] if kept else [])
    assert work.done() and card.last_event[0] == "done"
    assert START_LIMIT_S == 8


async def test_slow_key_store_does_not_hold_the_solution() -> None:
    """The limit counts from the picture: what is slow before the request counts too."""
    card = Card([SOLUTION])
    reads = 0

    async def slow_once() -> str:
        nonlocal reads
        reads += 1
        if reads == 1:
            await asyncio.Event().wait()
        return KEY

    card.get_key = slow_once
    assert await card.finish(START_LIMIT_S) is None
    assert [c.thorough for c in card.llm.calls] == [True]
    assert card.last_event[0] == "done"


@pytest.mark.parametrize("kind", ["no_key", "bad_key", "no_balance", "bad_model"])
async def test_error_only_the_user_can_fix_is_told_once(kind: Any) -> None:
    card = Card([LlmError(kind)], [SOLUTION])
    error = await card.finish()
    assert error is not None and error.kind == kind  # the service blocks on it
    assert len(card.llm.calls) == 1
    assert card.last_event == ("failed", 7, f"LLM_{kind.upper()}")


# --- the solution may go wrong ----------------------------------------------


async def test_failed_solution_keeps_the_start() -> None:
    card = Card([START], [LlmError("refused")])
    error = await card.finish()
    assert error is not None and error.kind == "refused"
    assert card.last_event == ("failed", 7, "LLM_REFUSED")
    r = card.run.record()
    assert (r.start, r.state, r.code) == (START, "failed", "LLM_REFUSED")


async def test_solution_is_repeated_once_before_its_first_word() -> None:
    card = Card([START], [LlmError("network")], ["=", LlmError("overloaded")])
    work = card.begin()
    await settle()
    assert len(card.llm.calls) == 2
    await card.clock.advance(0.5)
    assert len(card.llm.calls) == 3
    assert card.said(1) == card.said(2) == [START]
    assert work.done()
    assert card.last_event == ("failed", 7, "LLM_OVERLOADED")


async def test_repeated_solution_works() -> None:
    card = Card([START], [5.0, LlmError("network")], [SOLUTION])
    assert await card.finish(10) is None
    assert card.text("result") == "10 м/с"
    assert card.last_event[0] == "done"


async def test_cut_solution_keeps_all_that_came_and_is_not_repeated() -> None:
    came = "= 10 м/с\n- шаг\n```python\nif x:\n    y = `"
    card = Card([START], [came, LlmError("network")])
    await card.finish(5)
    assert len(card.llm.calls) == 2
    r = card.run.record()
    assert (r.start, r.result, r.bullets) == (START, "10 м/с", "шаг")
    assert r.code_text == "if x:\n    y = `"
    assert card.last_event == ("failed", 7, "LLM_NETWORK")


async def test_text_the_parser_held_back_is_not_lost_at_a_cut() -> None:
    """A lone number may still become the mark of a step; it is the last to come."""
    card = Card([START], ["12", LlmError("network")])
    await card.finish(5)
    assert card.text("body") == "12"
    assert card.run.record().body == "12"
    assert len(card.llm.calls) == 2


@pytest.mark.parametrize(
    ("after", "requests"), [(REPEAT_WITHIN_S - 1, 3), (REPEAT_WITHIN_S, 2), (45, 2)]
)
async def test_late_failure_is_not_repeated(after: float, requests: int) -> None:
    card = Card([7.0, START], [after, LlmError("network")], [SOLUTION])
    await card.finish(100)
    assert len(card.llm.calls) == requests
    assert card.last_event[0] == ("done" if requests == 3 else "failed")
    assert REPEAT_WITHIN_S == 15


@pytest.mark.parametrize(
    "script", [[LlmUsage(9, 0, 0, 16000)], ["\n"], ["=\n---\n@@ general"]]
)
async def test_solution_without_text_is_an_error(script: list[AnswerStep]) -> None:
    """For example, the thinking has used all the tokens up."""
    card = Card([START], script)
    await card.finish(5)
    assert len(card.llm.calls) == 2
    assert card.last_event == ("failed", 7, "LLM_FAILED")


async def test_crash_of_the_client_ends_the_card() -> None:
    card = Card([START], [RuntimeError("boom")])
    error = await card.finish()
    assert error is not None and error.kind == "failed"
    assert card.last_event == ("failed", 7, "LLM_FAILED")


async def test_key_removed_between_the_two_requests() -> None:
    card = Card([START], [SOLUTION])
    keys = [KEY]

    async def read() -> str:
        if not keys:
            raise LlmError("no_key")
        return keys.pop()

    card.get_key = read
    await card.finish()
    assert len(card.llm.calls) == 1
    assert card.text("start") == START
    assert card.last_event == ("failed", 7, "LLM_NO_KEY")


@pytest.mark.parametrize("at", [0, 1])
async def test_new_block_stops_what_is_not_sent_yet(at: int) -> None:
    gate = asyncio.Event()
    card = Card([gate, START], [SOLUTION])
    if at == 0:
        card.block = "LLM_NO_BALANCE"
    work = card.begin()
    await settle()
    card.block = "LLM_NO_BALANCE"
    gate.set()
    await settle()
    assert work.done() and card.error is None
    assert len(card.llm.calls) == at
    assert card.last_event == ("failed", 7, "LLM_NO_BALANCE")
    assert len(card.sink.of("failed")) == 1


# --- a quick answer ---------------------------------------------------------


def verdicts(card: Card) -> list[tuple[Any, ...]]:
    return [e[1:] for e in card.sink.of("check")]


async def test_quick_answer_is_shown_at_once_and_checked() -> None:
    card = Card([QUICK], ["+"], active=profile("cv.pdf"))
    assert await card.finish() is None
    assert card.sink.events == [
        ("screen_started", 7, None),
        ("delta", 7, "result", "C. is cooking"),
        ("delta", 7, "body", "Бо є слово now."),
        ("check", 7, "checking", "", ""),
        ("check", 7, "confirmed", "", ""),
        ("done", 7, ()),
    ]
    look, check = card.llm.calls
    assert [look.thorough, check.thorough] == [False, True]
    assert [look.model, check.model] == [OPUS, OPUS]
    prompt = card.prompt(1)
    assert prompt.system == CHECK_SYSTEM
    assert prompt.images == (IMAGE,) and prompt.stable != ()
    assert lines_of("conversation", prompt.volatile) == ["them: Решите задачу"]
    assert lines_of("answer", prompt.volatile) == ["C. is cooking", "Бо є слово now."]


async def test_quick_answer_comes_in_pieces_and_is_whole_only_at_its_end() -> None:
    card = Card([" \n", "=", " C", 1.0, ". is\n---\nБо", 1.0, " now"], ["+"])
    card.begin()
    await settle()
    assert (card.text("result"), card.text("start")) == ("C", "")
    await card.clock.advance(1)
    assert (card.text("result"), card.text("body")) == ("C. is", "Бо")
    assert not card.run.answered and card.run.record().check is None
    await card.clock.advance(1)
    assert card.run.answered
    assert card.last_event[0] == "done"


async def test_answers_to_several_questions() -> None:
    card = Card(["= 1 — B\n= 2 — A"], ["= 1 — B\n= 2 — D\n---\nТам минуле."])
    await card.finish()
    assert card.text("result") == "1 — B\n2 — A"
    assert lines_of("answer", card.prompt(1).volatile) == ["1 — B", "2 — A"]
    assert verdicts(card)[-1] == ("corrected", "1 — B\n2 — D", "Там минуле.")


async def test_correction_stands_next_to_the_quick_answer() -> None:
    card = Card([QUICK], [5.0, FIX])
    work = card.begin()
    await settle()
    r = card.run.record()
    assert (r.state, r.check, r.fix_result, r.fix_why) == (
        "writing",
        "checking",
        "",
        "",
    )
    # not yet checked, but this is what the user talks about already
    assert card.run.asked_about() == "answer: C. is cooking\nsaid:\nБо є слово now."
    await card.clock.advance(5)
    assert work.done() and card.error is None
    assert verdicts(card) == [
        ("checking", "", ""),
        ("corrected", "B. cooks", "Бо це щоранку."),
    ]
    r = card.run.record()
    assert (r.state, r.code, r.check) == ("done", None, "corrected")
    assert (r.result, r.body) == ("C. is cooking", "Бо є слово now.")
    assert (r.fix_result, r.fix_why) == ("B. cooks", "Бо це щоранку.")
    assert card.run.asked_about() == "answer: B. cooks\nsaid:\nБо це щоранку."
    await card.clock.advance(ASKED_ABOUT_S - 1)
    assert card.run.asked_about() is not None  # counted from the correction
    await card.clock.advance(1)
    assert card.run.asked_about() is None


async def test_correction_of_one_question_is_the_whole_answer() -> None:
    card = Card(["= 1 — B\n= 2 — A"], ["Перше так.\n= 60 / 5\nДруге ні.\n===\n= 2 — D"])
    await card.finish()
    assert verdicts(card)[-1] == ("corrected", "1 — B\n2 — D", "")
    assert card.run.record().fix_result == "1 — B\n2 — D"
    assert card.run.asked_about() == "answer: 1 — B\n2 — D"


async def test_confirmed_answer_is_what_is_asked_about() -> None:
    card = Card([QUICK], ["+"])
    await card.finish()
    assert card.run.asked_about() == "answer: C. is cooking\nsaid:\nБо є слово now."


@pytest.mark.parametrize(
    "reply",
    [
        [],
        ["Усе правильно"],
        ["=\n---\nБо так."],
        ["=", LlmError("network")],
        ["+", LlmError("network")],
        [LlmError("refused")],
        [RuntimeError("boom")],
        [asyncio.Event()],
        ["= B", asyncio.Event()],
        [REPEAT_WITHIN_S, LlmError("network")],
    ],
)
async def test_failed_check_leaves_the_answer(reply: list[AnswerStep]) -> None:
    card = Card([QUICK], reply)
    await card.finish(CHECK_LIMIT_S)
    assert len(card.llm.calls) == 2
    assert card.llm.calls[1].state != "running"
    assert verdicts(card) == [("checking", "", ""), ("failed", "", "")]
    assert card.last_event == ("done", 7, ())
    r = card.run.record()
    assert (r.state, r.code, r.check, r.fix_result) == ("done", None, "failed", "")
    assert card.run.asked_about() is not None
    assert CHECK_LIMIT_S == 60


async def test_check_is_repeated_once_if_nothing_has_come() -> None:
    card = Card([QUICK], [LlmError("network")], ["+"], ["+"])
    assert await card.finish(1) is None
    assert len(card.llm.calls) == 3
    assert verdicts(card) == [("checking", "", ""), ("confirmed", "", "")]


async def test_limit_of_the_check_counts_the_repeat_too() -> None:
    card = Card([QUICK], [10.0, LlmError("network")], [asyncio.Event()])
    work = card.begin()
    await card.clock.advance(CHECK_LIMIT_S - 0.01)
    assert len(card.llm.calls) == 3 and not work.done()
    await card.clock.advance(0.01)
    assert work.done() and verdicts(card)[-1][0] == "failed"


@pytest.mark.parametrize("kind", ["no_balance", "bad_key"])
async def test_error_of_the_check_is_told_to_the_service(kind: Any) -> None:
    card = Card([QUICK], [LlmError(kind)])
    error = await card.finish()
    assert error is not None and error.kind == kind
    assert card.last_event == ("done", 7, ())


async def test_block_before_the_check() -> None:
    card = Card([QUICK, 1.0], ["+"])
    card.begin()
    await settle()
    card.block = "LLM_NO_BALANCE"
    await card.clock.advance(1)
    assert len(card.llm.calls) == 1
    assert verdicts(card)[-1][0] == "failed"
    assert card.last_event == ("done", 7, ())


async def test_key_removed_before_the_check() -> None:
    card = Card([QUICK], ["+"])
    keys = [KEY]

    async def read() -> str:
        if not keys:
            raise LlmError("no_key")
        return keys.pop()

    card.get_key = read
    error = await card.finish()
    assert error is not None and error.kind == "no_key"
    assert verdicts(card)[-1][0] == "failed"
    assert card.last_event == ("done", 7, ())


@pytest.mark.parametrize("error", [LlmError("network"), RuntimeError("boom")])
async def test_quick_answer_cut_in_the_middle_fails(error: Exception) -> None:
    card = Card(["= C. is cooking\n---\nБо", error], [SOLUTION])
    assert await card.finish(5) is not None
    assert len(card.llm.calls) == 1
    assert card.last_event[0] == "failed"
    assert not card.run.answered
    r = card.run.record()
    assert (r.result, r.body, r.check) == ("C. is cooking", "Бо", None)


@pytest.mark.parametrize(
    "script",
    [["=\n---\n"], ["= ", LlmError("network")], ["="], ["=\n@@ general"]],
)
async def test_quick_answer_without_text_is_an_empty_start(
    script: list[AnswerStep],
) -> None:
    card = Card(script, [SOLUTION])
    assert await card.finish() is None
    assert [c.thorough for c in card.llm.calls] == [False, True]
    assert card.said() == []
    assert card.text("result") == "10 м/с"
    assert verdicts(card) == []
    assert card.last_event[0] == "done"


async def test_quick_answer_is_not_cut_by_the_limit_of_the_start() -> None:
    card = Card([START_LIMIT_S - 1, "=", 5.0, " C\n---\nБо так."], ["+"])
    await card.finish(START_LIMIT_S + 4)
    assert card.text("result") == "C"
    assert card.last_event == ("done", 7, ())


@pytest.mark.parametrize(
    "script",
    [["?"], [" \n", "?", "\n"], ["?", LlmError("network")]],
)
async def test_pass_shows_nothing_and_the_solution_follows(
    script: list[AnswerStep],
) -> None:
    card = Card(script, [SOLUTION])
    assert await card.finish() is None
    assert card.sink.events[1] == ("delta", 7, "result", "10 м/с")
    assert card.text("start") == "" and card.said() == []
    assert verdicts(card) == []
    r = card.run.record()
    assert (r.start, r.state, r.check) == ("", "done", None)


@pytest.mark.parametrize("script", [["? Тут"], ["?", " Тут"]])
async def test_nobody_waits_for_what_follows_a_pass(script: list[AnswerStep]) -> None:
    card = Card([*script, asyncio.Event()], [SOLUTION])
    await card.finish()
    assert card.llm.calls[0].state == "cancelled"
    assert card.text("start") == "" and card.last_event[0] == "done"


# --- the picture ------------------------------------------------------------


@pytest.mark.parametrize("error", [ScreenError("SCREEN_BLACK"), OSError("SECRET-PATH")])
async def test_no_picture_no_request(
    error: Exception, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    card = Card(grabber=FakeGrabber(error))
    assert await card.finish() is None
    assert card.llm.calls == []
    assert card.last_event == ("failed", 7, "SCREEN_FAILED")
    assert "SECRET-PATH" not in caplog.text
    [line] = screen_lines(caplog)
    assert (line["outcome"], line["code"]) == ("failed", "SCREEN_FAILED")


# --- cancelling -------------------------------------------------------------


@pytest.mark.parametrize(
    "stage",
    ["not begun", "picture", "start", "solution", "pause", "quick", "check", "repeat"],
)
async def test_cancel_at_any_stage_closes_the_request(
    stage: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    hang = asyncio.Event()
    grabber = FakeGrabber(IMAGE)
    if stage == "picture":
        grabber.gate = hang
    scripts: dict[str, list[list[AnswerStep]]] = {
        "start": [["Так", hang, START]],
        "solution": [[START], ["= 1\n", hang, SOLUTION]],
        "pause": [[START], [LlmError("network")], [SOLUTION]],
        "quick": [["= C", hang, "\n---\nБо"], ["+"]],
        "check": [[QUICK], ["+", hang]],
        "repeat": [[QUICK], [LlmError("network")], ["+"]],
    }
    card = Card(*scripts.get(stage, []), grabber=grabber)
    work = card.begin()
    if stage != "not begun":
        await settle()
    sent = len(card.llm.calls)
    seen = len(card.sink.events)
    card.run.cancel()
    card.run.cancel()
    hang.set()
    await card.clock.advance(100)
    assert work.cancelled()
    assert card.run.phase == "cancelled"
    assert len(card.llm.calls) == sent
    assert "running" not in [c.state for c in card.llm.calls]
    assert card.sink.events[seen:] == []
    assert [line["outcome"] for line in screen_lines(caplog)] == ["cancelled"]


# --- log --------------------------------------------------------------------


async def test_log_line(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    grabber = FakeGrabber(IMAGE)
    grabber.gate = asyncio.Event()
    card = Card(
        [1.0, START, LlmUsage(10, 0, 20, 30)],
        [4.0, SOLUTION, 2.0, LlmUsage(11, 12, 13, 14)],
        grabber=grabber,
    )
    card.begin()
    await card.clock.advance(0.25)
    grabber.gate.set()
    await card.clock.advance(20)
    [line] = screen_lines(caplog)
    assert line == {
        "id": "7",
        "rect": "800x600",
        "bytes": "7",
        "kind": "start",
        "check": "-",
        "grab_ms": "250",
        "start_ms": "1250",
        "first_ms": "5250",
        "check_ms": "-",
        "total_ms": "7250",
        "model": OPUS.id,
        "in": "10+11",
        "cached": "0+12",
        "wrote": "20+13",
        "out": "30+14",
        "outcome": "done",
    }


async def test_log_line_of_a_quick_answer(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    card = Card(
        [1.0, QUICK, LlmUsage(10, 0, 20, 30)], [4.0, "+", LlmUsage(11, 12, 13, 14)]
    )
    await card.finish(5)
    [line] = screen_lines(caplog)
    assert (line["kind"], line["check"], line["outcome"]) == (
        "quick",
        "confirmed",
        "done",
    )
    assert (line["start_ms"], line["first_ms"]) == ("-", "1000")
    assert (line["check_ms"], line["total_ms"]) == ("5000", "5000")
    assert (line["in"], line["out"]) == ("10+11", "30+14")


@pytest.mark.parametrize(
    ("script", "kind"),
    [(["?"], "pass"), ([LlmError("network")], "none"), (["="], "none")],
)
async def test_log_tells_what_the_quick_look_was(
    caplog: pytest.LogCaptureFixture, script: list[AnswerStep], kind: str
) -> None:
    caplog.set_level(logging.INFO)
    await Card(script, [SOLUTION]).finish()
    [line] = screen_lines(caplog)
    assert (line["kind"], line["check"], line["check_ms"]) == (kind, "-", "-")


async def test_log_of_a_failure_has_dashes_for_what_never_came(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    card = Card([LlmError("refused")], [LlmError("refused")])
    await card.finish()
    [line] = screen_lines(caplog)
    assert (line["start_ms"], line["first_ms"], line["out"]) == ("-", "-", "-+-")
    assert (line["outcome"], line["code"]) == ("failed", "LLM_REFUSED")


async def test_no_texts_in_the_log(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    secret = "СЕКРЕТ"
    active = profile(f"{secret}.pdf", note=secret)
    first: list[AnswerStep] = [secret, RuntimeError(secret)]
    quick: list[AnswerStep] = [f"= {secret}\n---\n{secret}"]
    scripts: list[tuple[list[AnswerStep], list[AnswerStep]]] = [
        (first, [f"= {secret}\n---\n{secret}"]),
        (first, [f"= {secret}", RuntimeError(secret)]),
        (quick, [f"= {secret} 2\n---\n{secret}"]),
        (quick, [secret]),
        (quick, [RuntimeError(secret)]),
    ]
    for script in scripts:
        card = Card(*script, active=active)
        card.sink.broken = True
        await card.finish(5)
    logged = "\n".join(logging.Formatter().format(r) for r in caplog.records)
    assert len(screen_lines(caplog)) == len(scripts)
    assert "RuntimeError" in logged
    assert secret not in logged
    assert "PICTURE" not in logged
