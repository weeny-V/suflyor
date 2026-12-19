"""Tasks on the screen among the answers to what is said."""

import asyncio
import gc
import logging
import random
import re
import weakref
from collections.abc import Callable, Iterator
from contextlib import aclosing
from dataclasses import replace
from typing import Any

import pytest
from answer_rig import (
    ANSWER,
    IMAGE,
    KEY,
    OPUS,
    QUESTION,
    QUESTION_2,
    SKIP,
    SONNET,
    CheckedSink,
    Clock,
    MakeRig,
    Rig,
    Sink,
    StubbornLlm,
    lines_of,
    profile,
    settle,
    until,
    verdict,
)

from suflyor_engine.adapters.llm.fake import AnswerStep, FakeLlm
from suflyor_engine.adapters.storage.keys import MemoryKeyStore
from suflyor_engine.core.answer_service import (
    CLOSE_TIMEOUT_S,
    ERROR_CODES,
    HISTORY_SIZE,
    TALK_FRESH_S,
    AnswerConfig,
    AnswerService,
)
from suflyor_engine.core.llm_types import ImagePart, LlmError
from suflyor_engine.core.screen_prompt import CHECK_SYSTEM
from suflyor_engine.core.screen_run import (
    ASKED_ABOUT_S,
    CHECK_LIMIT_S,
    START_LIMIT_S,
)
from suflyor_engine.core.screen_types import ScreenError, ScreenRect

RECT = ScreenRect(0, 0, 800, 600)
START = "Начну с энергии."
SOLUTION = "= 10\n---\nЗначит, десять.\n@@ general"
QUICK = "= C. is cooking\n---\nБо є слово now."


def warm_ups(rig: Rig) -> int:
    return len(rig.llm.calls_to("warm_up"))


async def solve(rig: Rig) -> int:
    """Take a picture and let it get as far as it can without time passing; returns
    the id of its card."""
    sent = len(rig.llm.calls)
    rig.svc.solve_screen(RECT)
    id = rig.sink.of("screen_started")[-1][0]
    # the first request of a rig reads the key in a thread
    await until(
        lambda: len(rig.llm.calls) > sent or id in [f[0] for f in rig.sink.of("failed")]
    )
    return id


# --- one task ---------------------------------------------------------------


async def test_works_while_off(make: MakeRig) -> None:
    rig = make([[START], [SOLUTION]])
    rig.config = replace(rig.config, active=profile("cv.pdf"))
    rig.svc.solve_screen(RECT)
    assert rig.sink.of("screen_started") == [(1, None)]  # at once
    await until(lambda: bool(rig.sink.of("done")))
    assert rig.grabber.rects == [RECT]
    assert [c.model for c in rig.answers] == [OPUS, OPUS]  # its own, not SONNET
    assert {c.key for c in rig.answers} == {KEY}
    [card] = rig.svc.history
    assert (card.kind, card.start, card.result, card.state) == (
        "screen",
        START,
        "10",
        "done",
    )
    assert rig.sink.of("state") == []


async def test_conversation_is_the_context(make: MakeRig) -> None:
    rig = make([[ANSWER], [START], [SOLUTION]])
    await rig.start()
    await rig.say(QUESTION)
    await rig.say("секунду", "me")
    await solve(rig)
    for n in (-1, -2):
        assert f"them: {QUESTION}\nme: секунду" in rig.volatile(n)


@pytest.mark.parametrize("source", ["them", "me"])
@pytest.mark.parametrize(("later", "known"), [(0, True), (0.01, False)])
async def test_old_talk_is_no_context_while_off(
    make: MakeRig, source: str, later: float, known: bool
) -> None:
    """A call of the morning must not decide the language of a task in the evening."""
    rig = make([[ANSWER], [START], [SOLUTION]])
    await rig.start()
    await rig.say(QUESTION)
    await rig.clock.advance(100)
    await rig.say("секунду", source)  # the last phrase counts, whoever said it
    await rig.svc.stop()
    await rig.clock.advance(TALK_FRESH_S + later)
    await solve(rig)
    await settle()
    for n in (-1, -2):  # all of the conversation or nothing
        assert (QUESTION in rig.volatile(n)) is known
        assert ("секунду" in rig.volatile(n)) is known
    assert TALK_FRESH_S == 600


async def test_old_talk_is_context_while_listening(make: MakeRig) -> None:
    rig = make([[ANSWER], [START], [SOLUTION]])
    await rig.start()
    await rig.say(QUESTION)
    await rig.clock.advance(TALK_FRESH_S * 5)
    await solve(rig)
    await settle()
    for n in (-1, -2):
        assert QUESTION in rig.volatile(n)


async def test_profile_changed_in_the_middle_applies_to_the_next_task(
    make: MakeRig,
) -> None:
    go = asyncio.Event()
    rig = make([[START, go], ["= да\n---\nДа.\n@@ 1"], [START], [SOLUTION]])
    rig.config = replace(rig.config, active=profile("old.pdf"))
    rig.svc.solve_screen(RECT)
    await until(lambda: bool(rig.answers))
    rig.config = replace(rig.config, active=None, screen_model=SONNET)
    await rig.svc.config_changed()
    go.set()
    await settle()
    assert rig.sink.of("done") == [(1, (("file", "old.pdf"),))]
    assert rig.answers[-1].model == OPUS
    await solve(rig)
    await settle()
    assert rig.answers[-1].model == SONNET


# --- several pictures -------------------------------------------------------


@pytest.mark.parametrize("stage", ["picture", "start", "solution"])
async def test_new_picture_replaces_the_one_being_solved(
    make: MakeRig, stage: str
) -> None:
    hang = asyncio.Event()
    first: list[list[AnswerStep]] = {
        "picture": [],
        "start": [["Так", hang]],
        "solution": [[START], ["= 1\n", hang]],
    }[stage]
    rig = make([*first, [START], [SOLUTION]])
    if stage == "picture":
        rig.grabber.gate = asyncio.Event()
    rig.svc.solve_screen(RECT)
    if stage != "picture":
        await until(lambda: len(rig.answers) == len(first))
    await settle()
    rig.grabber.gate = None
    rig.svc.solve_screen(RECT)
    assert rig.sink.of("screen_started") == [(1, None), (2, 1)]
    assert [r.id for r in rig.svc.history] == [2]
    seen = len(rig.sink.events)
    await until(lambda: bool(rig.sink.of("done")))
    assert all(e[1] == 2 for e in rig.sink.events[seen:])
    states = [c.state for c in rig.answers[:-2]]
    assert states == ["done", "cancelled"][2 - len(first) :]
    assert rig.svc.history[0].state == "done"


@pytest.mark.parametrize("end", [SOLUTION, LlmError("refused")])
async def test_finished_task_stays(make: MakeRig, end: AnswerStep) -> None:
    rig = make([[START], [end], [START], [SOLUTION]])
    rig.svc.solve_screen(RECT)
    await until(lambda: rig.svc.history[0].state != "writing")
    await solve(rig)
    assert rig.sink.of("screen_started") == [(1, None), (2, None)]
    assert [r.id for r in rig.svc.history] == [1, 2]


async def test_only_the_last_cards_are_kept(make: MakeRig) -> None:
    rig = make()
    rig.grabber.result = ScreenError("SCREEN_BLACK")
    for _ in range(HISTORY_SIZE + 3):
        rig.svc.solve_screen(RECT)
        await settle()
    assert [r.id for r in rig.svc.history] == list(range(4, HISTORY_SIZE + 4))


async def test_new_picture_lets_a_check_go_on(make: MakeRig) -> None:
    rig = make(
        [[QUICK], [5.0, "+"], [QUICK], [2.0, "= B\n---\nТак."], [START], [SOLUTION]]
    )
    for _ in range(3):
        await solve(rig)
        await settle()
    assert rig.sink.of("screen_started") == [(1, None), (2, None), (3, None)]
    assert [r.state for r in rig.svc.history] == ["writing", "writing", "done"]
    await rig.clock.advance(5)
    assert [(r.id, r.check) for r in rig.svc.history] == [
        (1, "confirmed"),
        (2, "corrected"),
        (3, None),
    ]
    assert [r.state for r in rig.svc.history] == ["done"] * 3


async def test_new_picture_replaces_the_unfinished_task_next_to_a_check(
    make: MakeRig,
) -> None:
    hang = asyncio.Event()
    rig = make([[QUICK], [hang, "+"], [START], ["= 1\n", hang], ["= C", hang], [QUICK]])
    for _ in range(4):
        await solve(rig)
        await settle()
    # a quick answer that is not whole yet is not an answer
    assert rig.sink.of("screen_started") == [(1, None), (2, None), (3, 2), (4, 3)]
    assert [r.id for r in rig.svc.history] == [1, 4]


async def test_checks_do_not_outlive_the_session(make: MakeRig) -> None:
    hang = asyncio.Event()
    for end in ("start", "aclose"):
        rig = make([[QUICK], ["+", hang], [QUICK], [hang]])
        for _ in range(2):
            await solve(rig)
            await settle()
        seen = len(rig.sink.events)
        await (rig.svc.start() if end == "start" else rig.svc.aclose())
        hang.set()
        await settle()
        assert [c.state for c in rig.answers if c.thorough] == ["cancelled"] * 2
        assert [e for e in rig.sink.events[seen:] if e[0] != "state"] == []
        hang.clear()


async def test_card_pushed_out_takes_its_check_along(make: MakeRig) -> None:
    rig = make([[QUICK], [asyncio.Event()]])
    await solve(rig)
    await settle()
    rig.grabber.result = ScreenError("SCREEN_BLACK")
    for _ in range(HISTORY_SIZE):
        rig.svc.solve_screen(RECT)
        await settle()
    assert rig.answers[-1].state == "cancelled"


# --- next to the voice ------------------------------------------------------


async def test_question_during_the_solution_gets_its_own_card(make: MakeRig) -> None:
    rig = make(
        [[START], [2.0, SOLUTION], [1.0, ANSWER]],
        [verdict(continues=True)],
    )
    await rig.start()
    task = await solve(rig)
    await settle()
    u = await rig.say()
    [(card, ids, *_, replaces)] = rig.sink.of("started")
    assert ids == (u.id,)
    assert replaces is None  # a task is nothing that a question can continue
    prompt = rig.checks[0].user
    assert "Вопрос?" not in prompt
    await rig.clock.advance(3)
    assert [(r.id, r.state) for r in rig.svc.history] == [
        (task, "done"),
        (card, "done"),
    ]
    assert rig.sink.text(task, "body") == "Значит, десять."
    assert rig.sink.text(card, "body") == "тело ответа"


async def test_follow_up_continues_the_question_before_the_picture(
    make: MakeRig,
) -> None:
    rig = make(
        [[ANSWER], [START], [SOLUTION], [ANSWER], [ANSWER]],
        [verdict(question="Первый?"), verdict(continues=True)],
    )
    await rig.start()
    await rig.say()
    question = rig.svc.history[0].id
    task = await solve(rig)
    await settle()
    await rig.say(QUESTION_2)
    assert rig.sink.of("started")[-1][-1] == question
    assert [r.id for r in rig.svc.history][0] == task


async def test_answer_last_after_a_picture_answers_the_phrase(make: MakeRig) -> None:
    rig = make([[ANSWER], [START], [SOLUTION], [ANSWER]])
    await rig.start()
    u = await rig.say()
    old = rig.svc.history[0].id
    task = await solve(rig)
    await settle()
    assert rig.svc.answer_last() is True
    await settle()
    (id, ids, _, _, forced, replaces) = rig.sink.of("started")[-1]
    assert (ids, forced, replaces) == ((u.id,), True, old)
    assert [r.id for r in rig.svc.history] == [task, id]


async def test_answer_last_while_both_are_written_changes_nothing(
    make: MakeRig,
) -> None:
    rig = make([["- раз\n", 5.0], [START], [5.0, SOLUTION]])
    await rig.start()
    await rig.say()
    await solve(rig)
    assert rig.svc.answer_last() is True
    await settle()
    assert len(rig.sink.of("started")) == 1


async def test_answer_last_with_only_a_picture(make: MakeRig) -> None:
    rig = make([[START], [SOLUTION]])
    await solve(rig)
    assert rig.svc.answer_last() is False


async def test_picture_does_not_disturb_the_question_being_checked(
    make: MakeRig,
) -> None:
    rig = make([[ANSWER], [START], [SOLUTION]], [[1.0, verdict()]])
    await rig.start()
    u = await rig.say()
    await solve(rig)
    await rig.clock.advance(1)
    assert rig.sink.of("started")[0][1] == (u.id,)
    assert len(rig.sink.of("done")) == 2


async def test_previous_question_pushed_out_by_pictures(make: MakeRig) -> None:
    """The card to continue may leave the list while the follow-up is being checked."""
    rig = make(verdicts=[verdict(), [1.0, verdict(continues=True)]])
    await rig.start()
    await rig.say()
    await rig.say(QUESTION_2)
    rig.grabber.result = ScreenError("SCREEN_BLACK")
    for _ in range(HISTORY_SIZE):
        rig.svc.solve_screen(RECT)
        await settle()
    await rig.clock.advance(1)
    assert rig.svc.history[-1].kind == "speech"
    assert rig.svc.history[-1].state == "done"


# --- questions about the solved task ----------------------------------------

SOLVED = "= O(n)\n- **хеш-таблица**\n```py\nfor x in xs:\n    f(x)\n```\n---\nВслух."


def told(rig: Rig) -> list[str]:
    """What the last voice answer was told about the task."""
    return lines_of("screen_task", rig.volatile())


async def test_question_after_the_solution_knows_the_task(make: MakeRig) -> None:
    rig = make([[START], [SOLVED]], [verdict(question="Какая сложность?")])
    await rig.start()
    await solve(rig)
    await settle()
    await rig.say("а какая тут сложность?")
    assert told(rig) == [
        "answer: O(n)",
        "steps:",
        "**хеш-таблица**",
        "code:",
        "for x in xs:",
        "    f(x)",
    ]
    assert rig.asked() == ["а какая тут сложность?"]
    assert "screen_task" not in rig.checks[-1].user
    assert "O(n)" not in rig.checks[-1].user
    [started] = rig.sink.of("started")
    assert started[2] == "Какая сложность?" and started[-1] is None


async def test_task_is_known_for_ten_minutes_from_its_end(make: MakeRig) -> None:
    rig = make([[START], [60.0, SOLVED]])
    await rig.start()
    await solve(rig)
    await rig.clock.advance(60)
    await rig.clock.advance(ASKED_ABOUT_S - 1)
    await rig.say()
    assert told(rig)[0] == "answer: O(n)"
    await rig.clock.advance(1)
    await rig.say()
    assert "screen_task" not in rig.volatile()
    assert ASKED_ABOUT_S == 600


async def test_unfinished_task_is_not_known(make: MakeRig) -> None:
    rig = make([[START], ["= O(n)\n- шаг\n", 5.0, "- ещё"]])
    await rig.start()
    await solve(rig)
    await settle()
    await rig.say()
    assert "screen_task" not in rig.volatile()


async def test_failed_task_is_not_known(make: MakeRig) -> None:
    rig = make([[START], ["= O(n)\n- шаг\n", LlmError("network")]])
    await rig.start()
    await solve(rig)
    await settle()
    assert rig.svc.history[0].state == "failed"
    await rig.say()
    assert "screen_task" not in rig.volatile()


@pytest.mark.parametrize("second", [LlmError("refused"), asyncio.Event()])
async def test_newer_task_without_an_end_does_not_hide_the_solved_one(
    make: MakeRig, second: AnswerStep
) -> None:
    rig = make([[START], [SOLVED], [START], ["= 2\n", second]])
    await rig.start()
    for _ in range(2):
        await solve(rig)
        await settle()
    await rig.say()
    assert told(rig)[0] == "answer: O(n)"


async def test_the_last_solved_task_counts(make: MakeRig) -> None:
    rig = make([[START], [SOLVED], [START], [SOLUTION]])
    await rig.start()
    for _ in range(2):
        await solve(rig)
        await settle()
    await rig.say()
    # neither steps nor code: what was to be said tells about the task
    assert told(rig) == ["answer: 10", "said:", "Значит, десять."]


async def test_corrected_answer_is_the_one_that_counts(make: MakeRig) -> None:
    """Also the answer that is still being checked: it is what the user has said."""
    rig = make(
        [
            [START],
            [SOLVED],
            [QUICK, 1.0],
            [5.0, "= B. cooks\n---\nЩоранку."],
        ]
    )
    await rig.start()
    for _ in range(2):
        await solve(rig)
        await settle()
    rig.llm.answers.insert(0, [ANSWER])
    await rig.say("почему так быстро?")
    assert told(rig)[0] == "answer: O(n)"  # the quick answer is not whole yet
    await rig.clock.advance(1)
    await rig.say("почему C?")
    assert told(rig) == ["answer: C. is cooking", "said:", "Бо є слово now."]
    await rig.clock.advance(5)
    await rig.say("почему не C?")
    assert told(rig) == ["answer: B. cooks", "said:", "Щоранку."]


async def test_check_that_ends_late_does_not_hide_a_newer_task(make: MakeRig) -> None:
    rig = make([[QUICK], [5.0, "+"], [START], [SOLVED]])
    await rig.start()
    for _ in range(2):
        await solve(rig)
        await settle()
    await rig.clock.advance(5)
    assert [r.state for r in rig.svc.history] == ["done", "done"]
    await rig.say()
    assert told(rig)[0] == "answer: O(n)"


async def test_task_stays_known_when_answers_push_its_card_out(make: MakeRig) -> None:
    rig = make([[START], [SOLVED]])
    await rig.start()
    task = await solve(rig)
    await settle()
    for _ in range(HISTORY_SIZE + 1):
        await rig.say()
    assert task not in [r.id for r in rig.svc.history]
    assert told(rig)[0] == "answer: O(n)"


async def test_new_session_does_not_know_the_task(make: MakeRig) -> None:
    rig = make([[START], [SOLVED]])
    await solve(rig)
    await settle()
    await rig.start()
    await rig.say()
    assert "screen_task" not in rig.volatile()


async def test_answer_last_knows_the_task(make: MakeRig) -> None:
    """Often the phrase before the picture is the one that has set the task."""
    rig = make([[ANSWER], [START], [SOLVED]])
    await rig.start()
    await rig.say("решите вот эту задачу")
    assert "screen_task" not in rig.volatile()
    await solve(rig)
    await settle()
    assert rig.svc.answer_last() is True
    await settle()
    assert told(rig)[0] == "answer: O(n)"


# --- sessions ---------------------------------------------------------------


async def test_start_takes_the_tasks_away(make: MakeRig) -> None:
    rig = make([[START], [SOLUTION], [START], ["= 1\n", 5.0, "- хвост"]])
    await solve(rig)
    await settle()
    await solve(rig)
    await settle()
    assert [r.state for r in rig.svc.history] == ["done", "writing"]
    await rig.start()
    assert rig.svc.history == []
    assert rig.answers[-1].state == "cancelled"
    seen = len(rig.sink.events)
    await rig.clock.advance(10)
    assert rig.sink.events[seen:] == []


async def test_stop_lets_the_solution_finish(make: MakeRig) -> None:
    rig = make([[START], [5.0, SOLUTION]])
    await rig.start()
    await solve(rig)
    await rig.svc.stop()
    await rig.clock.advance(5)
    assert [r.state for r in rig.svc.history] == ["done"]


async def test_aclose_ends_the_task(make: MakeRig) -> None:
    rig = make([[START], ["= 1\n", asyncio.Event()]])
    await solve(rig)
    await settle()
    seen = len(rig.sink.events)
    await rig.svc.aclose()
    assert rig.answers[-1].state == "cancelled"
    rig.svc.solve_screen(RECT)
    await settle()
    assert rig.sink.events[seen:] == []
    assert len(rig.grabber.rects) == 1


async def test_aclose_is_bounded_with_a_task(make: MakeRig) -> None:
    rig = make(llm=StubbornLlm)
    llm = rig.llm
    assert isinstance(llm, StubbornLlm)
    llm.stubborn = True
    rig.svc.solve_screen(RECT)
    await until(lambda: bool(rig.grabber.rects))
    await settle()
    closing = asyncio.create_task(rig.svc.aclose())
    await rig.clock.advance(CLOSE_TIMEOUT_S)
    assert closing.done()
    seen = len(rig.sink.events)
    llm.release.set()
    await settle()
    assert rig.sink.events[seen:] == []


# --- blocks -----------------------------------------------------------------


async def test_without_a_key_says_why(make: MakeRig) -> None:
    rig = make(key=None)
    await solve(rig)
    await until(lambda: bool(rig.sink.of("failed")))
    assert rig.sink.of("failed") == [(1, "LLM_NO_KEY")]
    assert rig.llm.calls == []


async def test_blocked_tries_once_and_stays_blocked(make: MakeRig) -> None:
    rig = make([[LlmError("no_balance")]] * 3)
    await rig.start()
    await rig.say()
    assert rig.svc.state == ("blocked", "LLM_NO_BALANCE")
    sent = len(rig.llm.calls)
    await solve(rig)
    assert len(rig.llm.calls) == sent + 1
    assert rig.sink.of("failed")[-1][1] == "LLM_NO_BALANCE"
    assert rig.svc.state == ("blocked", "LLM_NO_BALANCE")


async def test_money_runs_out_during_a_task_blocks_the_answers(make: MakeRig) -> None:
    rig = make([[START], [LlmError("no_balance")]])
    await rig.start()
    await solve(rig)
    assert rig.svc.state == ("blocked", "LLM_NO_BALANCE")
    sent = len(rig.llm.calls)
    await rig.say()
    assert len(rig.llm.calls) == sent


async def test_money_runs_out_during_a_check_blocks_the_answers(make: MakeRig) -> None:
    rig = make([[QUICK], [LlmError("no_balance")]])
    await rig.start()
    await solve(rig)
    await settle()
    assert rig.svc.state == ("blocked", "LLM_NO_BALANCE")
    [card] = rig.svc.history
    assert (card.state, card.check, card.code) == ("done", "failed", None)


async def test_solution_that_works_lifts_the_money_block(make: MakeRig) -> None:
    rig = make([[LlmError("no_balance")], [START], [SOLUTION]])
    await rig.start()
    await rig.say()
    assert rig.svc.state == ("blocked", "LLM_NO_BALANCE")
    before = warm_ups(rig)
    rig.expect_warm_up()
    await solve(rig)
    await settle()
    assert rig.svc.state == ("ready", None)
    # the task has warmed up neither the prompt nor, perhaps, the model of the answers
    assert warm_ups(rig) == before + 1


async def test_unavailable_screen_model_does_not_stop_the_voice(make: MakeRig) -> None:
    rig = make([[LlmError("bad_model")], [ANSWER]])
    await rig.start()
    await solve(rig)
    assert rig.sink.of("failed") == [(1, "LLM_BAD_MODEL")]
    assert rig.svc.state == ("ready", None)
    await rig.say()
    assert len(rig.sink.of("done")) == 1


async def test_unavailable_voice_model_does_not_stop_the_task(make: MakeRig) -> None:
    rig = make([[START, 1.0], [SOLUTION], [LlmError("bad_model")]])
    await rig.start()
    await solve(rig)
    rig.llm.answers.insert(0, [LlmError("bad_model")])
    await rig.say()
    assert rig.svc.state == ("blocked", "LLM_BAD_MODEL")
    await rig.clock.advance(1)
    assert len(rig.sink.of("done")) == 1


async def test_money_ran_out_between_the_start_and_the_solution(make: MakeRig) -> None:
    rig = make([[START, 1.0], [LlmError("no_balance")], [SOLUTION]])
    await rig.start()
    task = await solve(rig)
    await rig.say()
    sent = len(rig.answers)
    await rig.clock.advance(1)
    assert len(rig.answers) == sent
    assert (task, "LLM_NO_BALANCE") in rig.sink.of("failed")


async def test_key_removed_during_the_start(make: MakeRig) -> None:
    rig = make([[START, 1.0], [SOLUTION]])
    await solve(rig)
    await until(lambda: bool(rig.answers))
    rig.keys.delete("anthropic")
    await rig.svc.key_changed()
    await rig.clock.advance(1)
    await until(lambda: bool(rig.sink.of("failed")))
    assert rig.sink.of("failed") == [(1, "LLM_NO_KEY")]
    assert rig.svc.history[0].start == START
    assert len(rig.answers) == 1


async def test_failing_sink_does_not_stop_the_task(make: MakeRig) -> None:
    rig = make([[START], [SOLUTION]])
    rig.sink.broken = True
    await solve(rig)
    await until(lambda: rig.svc.history[0].state == "done")


# --- the picture is not kept ------------------------------------------------


@pytest.fixture
def no_gc() -> Iterator[None]:
    gc.collect()
    gc.disable()
    yield
    gc.enable()


class SdkLikeLlm(FakeLlm):
    """Fails as the real client does: on the way from an error of the SDK, which is
    still held by a frame that it has passed."""

    async def answer(self, key, model, prompt, thorough=False):
        async with aclosing(super().answer(key, model, prompt, thorough)) as reply:
            try:
                async for item in reply:
                    yield item
            except LlmError as e:
                kind, of_the_sdk = e.kind, RuntimeError("from the SDK")
                try:
                    raise of_the_sdk
                except RuntimeError:
                    raise LlmError(kind) from None


@pytest.mark.parametrize("llm", [FakeLlm, SdkLikeLlm])
@pytest.mark.parametrize(
    ("how", "state"),
    [
        ("done", "done"),
        ("start cut by its limit", "done"),
        ("start failed", "done"),
        ("start crashed", "done"),
        ("solution repeated", "done"),
        ("solution failed", "failed"),
        ("solution crashed", "failed"),
        ("start cancelled", None),
        ("solution cancelled", None),
        ("pause cancelled", None),
        ("passed", "done"),
        ("confirmed", "done"),
        ("corrected", "done"),
        ("check repeated", "done"),
        ("check failed", "done"),
        ("check crashed", "done"),
        ("check cut by its limit", "done"),
        ("quick answer failed", "failed"),
        ("check cancelled", None),
    ],
)
async def test_picture_is_gone_once_the_task_is_over(
    make: MakeRig, no_gc: None, how: str, state: str | None, llm: type[FakeLlm]
) -> None:
    """At once, not when the garbage collector finds it: it is the user's screen."""
    hang = asyncio.Event()
    scripts: dict[str, list[list[AnswerStep]]] = {
        "done": [[START], [SOLUTION]],
        "start cut by its limit": [["Так", hang], [SOLUTION]],
        "start failed": [[LlmError("refused")], [SOLUTION]],
        "start crashed": [[RuntimeError("boom")], [SOLUTION]],
        "solution repeated": [[START], [LlmError("network")], [SOLUTION]],
        "solution failed": [[START], [LlmError("refused")]],
        "solution crashed": [[START], [RuntimeError("boom")]],
        "start cancelled": [["Так", hang]],
        "solution cancelled": [[START], ["= 1\n", hang]],
        "pause cancelled": [[START], [LlmError("network")]],
        "passed": [["? ", "нет"], [SOLUTION]],
        "confirmed": [[QUICK], ["+"]],
        "corrected": [[QUICK], ["= B"]],
        "check repeated": [[QUICK], [LlmError("network")], ["+"]],
        "check failed": [[QUICK], [LlmError("refused")]],
        "check crashed": [[QUICK], [RuntimeError("boom")]],
        "check cut by its limit": [[QUICK], ["+", hang]],
        "quick answer failed": [["= C", RuntimeError("boom")]],
        "check cancelled": [[QUICK], ["+", hang]],
    }
    rig = make(scripts.pop(how), llm=llm)
    scripts.clear()  # an exception would keep the frames it has passed
    image = ImagePart("image/png", b"PICTURE")
    picture = weakref.ref(image)
    rig.grabber.result = image
    del image
    await solve(rig)
    await settle()
    if state is None:
        assert rig.svc.history[0].state == "writing"
        await rig.start()
        await settle()
    else:
        await rig.clock.advance(CHECK_LIMIT_S if "check" in how else START_LIMIT_S)
        assert rig.svc.history[0].state == state
    # the fakes keep what they are given and what they give
    rig.grabber.result = IMAGE
    for call in rig.llm.calls:
        call.prompt = None
    assert picture() is None


class FailsAfterThePicture:
    """The error is still held by a frame that has the picture as well."""

    def __init__(self, image: ImagePart, kind: type[Exception]) -> None:
        self._image: ImagePart | None = image
        self._kind = kind

    async def grab(self, rect: ScreenRect) -> ImagePart:
        image, self._image = self._image, None
        error = self._kind("SCREEN_GRAB_FAILED")
        assert image is not None
        raise error


@pytest.mark.parametrize("kind", [ScreenError, OSError])
async def test_picture_is_gone_when_the_grab_fails_after_it(
    no_gc: None, kind: type[Exception]
) -> None:
    image = ImagePart("image/png", b"PICTURE")
    picture = weakref.ref(image)
    grabber = FailsAfterThePicture(image, kind)
    del image
    clock, sink, llm = Clock(), Sink(), FakeLlm()
    config = AnswerConfig(SONNET, SONNET, None, OPUS)
    svc = AnswerService(
        llm,
        MemoryKeyStore(),
        lambda: config,
        sink,
        clock,
        clock.sleep,
        grabber=grabber,
    )
    svc.solve_screen(RECT)
    await settle()
    assert sink.of("failed") == [(1, "SCREEN_FAILED")]
    assert picture() is None
    await svc.aclose()


# --- any order of events ----------------------------------------------------


class ScreenSink(CheckedSink):
    """Checks the cards of tasks as well."""

    def __init__(self, clock: Clock) -> None:
        super().__init__(clock)
        self.tasks: set[int] = set()
        self.checks: dict[int, str] = {}  # a card with one has an answer
        self.shown: set[int] = set()

    def _add(self, name: str, *args: Any) -> None:
        if name in ("started", "screen_started"):
            # an answer gets its id before it is shown: a task may come in between
            self._expect(args[0] not in self.shown, (name, *args))
            self.shown.add(args[0])
            self.last_id = 0
        if name == "screen_started":
            id, replaces = args
            unfinished = (self.tasks & self.writing.keys()) - self.checks.keys()
            self._expect(unfinished == {replaces} - {None}, (name, *args))
            self.tasks.add(id)
            self.writing.pop(replaces, None)
            self.cards.discard(replaces)
            self.cards.add(id)
            self.writing[id] = self.clock.t
            self.events.append((name, *args))
            return
        if name == "started":
            self._expect(args[-1] not in self.tasks, (name, *args))
        if name == "check":
            id, state, result, why = args
            before = self.checks.get(id)
            self._expect(before == (None if state == "checking" else "checking"), args)
            self._expect(bool(result) is (state == "corrected"), args)
            self.checks[id] = state
        if name in ("done", "failed"):
            self._expect(self.checks.get(args[0]) != "checking", (name, *args))
        super()._add(name, *args)


@pytest.mark.parametrize("seed", range(40))
async def test_any_order_with_pictures_makes_sense(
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

    def script() -> list[AnswerStep]:
        steps: list[AnswerStep] = []
        if (short := rng.random()) < 0.3:  # as the quick look or as the check
            steps.append(rng.choice([0, 1, 10]))
            steps.append("+" if short < 0.15 else "?")
            return steps
        for chunk in ("= СЕКРЕТ\n", "- два\n```py\nx\n", "```\n---\nтело\n@@ general"):
            steps.append(rng.choice([0, 0, 0.25, 1, 4, 10, 20]))
            if rng.random() < errors:
                kinds: list[Any] = [k for k in ERROR_CODES if k != "no_key"]
                return [*steps, LlmError(rng.choice(kinds))]
            steps.append(chunk)
        return steps

    def check() -> Any:
        if rng.random() < errors:
            return LlmError("network")
        return [
            rng.choice([0, 0.5, 2]),
            rng.choice([SKIP, verdict(), verdict(continues=True)]),
        ]

    rig = make([script() for _ in range(300)], [check() for _ in range(300)])
    sink = ScreenSink(rig.clock)
    svc = AnswerService(
        rig.llm,
        rig.keys,
        lambda: rig.config,
        sink,
        rig.clock,
        rig.clock.sleep,
        grabber=rig.grabber,
    )
    rig.svc, rig.sink = svc, sink
    actions = ["screen"] * 6 + ["them"] * 4 + ["last", "last", "start", "stop"]
    actions += ["key", "config", "black"]
    for _ in range(60):
        if rng.random() < 0.5:
            await settle(rng.randint(1, 3))
        else:
            await rig.clock.advance(rng.choice([0.25, 1, 3, 10, 60]))
        match rng.choice(actions):
            case "screen":
                svc.solve_screen(RECT)
            case "black":
                rig.grabber.result = ScreenError("SCREEN_BLACK")
                svc.solve_screen(RECT)
                await settle(rng.randint(0, 3))
                rig.grabber.result = IMAGE
            case "them":
                sink.said.add(rig._ids["them"] + 1)
                rig.say_now(QUESTION_2)
            case "last":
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
        running = [
            c
            for c in rig.llm.calls
            if c.state == "running"
            and c.thorough
            and c.prompt is not None
            and c.prompt.system != CHECK_SYSTEM
        ]
        await settle(5)
        assert len([c for c in running if c.state == "running"]) <= 1
    await rig.clock.advance(300)
    assert sink.writing == {}  # every card has come to its end
    assert {r.id for r in svc.history} == sink.cards
    seen = len(sink.events)
    await svc.aclose()
    await rig.clock.advance(60)
    assert len(sink.events) == seen
    assert sink.problems == []
    logged = [
        m[1]
        for x in caplog.messages
        if (m := re.match(r"\w+ id=(\d+) (?:utt|rect)=", x))
    ]
    assert len(logged) == len(set(logged))  # one line for each card
    assert sink.tasks <= {int(x) for x in logged}
    assert "СЕКРЕТ" not in caplog.text
