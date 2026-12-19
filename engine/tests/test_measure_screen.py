"""scripts/measure_screen.py with a fake model: no network, no key, no money."""

from __future__ import annotations

import re

import pytest

from scripts import measure_screen
from scripts.measure_screen import TASKS, Outcome, Task, draw, way_of
from suflyor_engine.adapters.llm.fake import FakeLlm
from suflyor_engine.core.answer_run import AnswerRecord
from suflyor_engine.core.llm_types import LlmError, LlmUsage

USAGE = LlmUsage(input=1000, cache_read=0, cache_write=1000, output=100)
KEY = "sk-test-not-a-key"


async def measure(llm: FakeLlm, *argv: str) -> int:
    return await measure_screen.run(argv, llm_factory=lambda: llm, read_key=lambda: KEY)


def requests(llm: FakeLlm) -> int:
    return sum(call.method == "answer" for call in llm.calls)


def task(name: str) -> Task:
    return next(t for t in TASKS if t.name == name)


async def test_sends_nothing_without_yes(capsys: pytest.CaptureFixture[str]) -> None:
    llm = FakeLlm()
    assert await measure(llm) == 0
    assert llm.calls == []
    assert "Nothing was sent" in capsys.readouterr().out


async def test_quick_answer_and_its_check(capsys: pytest.CaptureFixture[str]) -> None:
    llm = FakeLlm([["= C — is cooking\n---\nЕсть now.", USAGE], ["+", USAGE]])
    assert await measure(llm, "--yes", "--only", "grammar") == 0
    out = capsys.readouterr().out
    assert requests(llm) == 2
    assert re.search(r"^ok\s+grammar\s+quick", out, re.M)
    assert "confirmed" in out
    assert "Right: 1 of 1" in out
    assert "is cooking" not in out.split("ok ")[1]  # texts only with --show-text
    assert KEY not in out


async def test_a_planted_mistake_costs_one_request_and_must_be_corrected(
    capsys: pytest.CaptureFixture[str],
) -> None:
    fixed = "= C — is cooking\n---\nЭто происходит сейчас."
    llm = FakeLlm([[fixed, USAGE]])
    assert await measure(llm, "--yes", "--only", "check_one") == 0
    assert "corrected" in capsys.readouterr().out
    assert await measure(FakeLlm([["+", USAGE]]), "--yes", "--only", "check_one") == 1
    assert capsys.readouterr().out.count("BAD") == 1


async def test_stops_before_the_limit(capsys: pytest.CaptureFixture[str]) -> None:
    llm = FakeLlm([["?", USAGE]])
    argv = ("--yes", "--only", "price_test,physics", "--max-usd", "0.05")
    assert await measure(llm, *argv) == 1  # the thorough request could cost 0.16
    assert requests(llm) == 1
    assert "could be passed" in capsys.readouterr().out


async def test_a_dead_key_stops_the_run(capsys: pytest.CaptureFixture[str]) -> None:
    llm = FakeLlm([[LlmError("no_balance")]])
    assert await measure(llm, "--yes") == 1
    assert requests(llm) == 1
    assert "no_balance" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("name", "result", "right"),
    [
        ("several_right", "A — GET, C — PUT, D — DELETE", True),
        ("several_right", "GET, POST, PUT, DELETE", False),
        ("logic", "Б — рыцарь, А и В — лжецы", True),
        ("logic", "Все лжецы", False),
        ("price_test", "Б — 2208 грн", True),
        ("physics", "45 м; 5 с", True),
        ("physics", "45 м; 4 с", False),
    ],
)
def test_what_counts_as_right(name: str, result: str, right: bool) -> None:
    record = AnswerRecord(1, "", "other", "", "", (), "done", None, result=result)
    assert Outcome(task(name), "start", record, {}, 0, (), ()).right is right


def test_tasks_have_their_own_names_and_pictures() -> None:
    assert len({t.name for t in TASKS}) == len(TASKS)
    assert draw(task("code")).data.startswith(b"\x89PNG")
    assert [way_of(x) for x in (" = 1", "?", "Так", "")] == [
        "quick",
        "pass",
        "start",
        "none",
    ]
