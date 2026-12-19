"""Reading the check of a quick answer."""

import pytest

from suflyor_engine.core.screen_check import Verdict, read_verdict

OK = Verdict("confirmed")
FAILED = Verdict("failed")
QUICK = "C. is cooking"
MANY = "1 — B. is\n2 — A. went\n3 — D. the"


def fixed(result: str, why: str = "") -> Verdict:
    return Verdict("corrected", result, why)


@pytest.mark.parametrize(
    ("reply", "verdict"),
    [
        ("+", OK),
        ("\n + \n", OK),
        ("+ правильно", OK),
        ("= B. cooks\n---\nБо щоранку.", fixed("B. cooks", "Бо щоранку.")),
        ("= B. cooks", fixed("B. cooks")),
        ("", FAILED),
        ("Усе правильно", FAILED),
        ("=\n---\nБо так.", FAILED),
        ("== B", FAILED),
    ],
)
def test_a_bare_verdict(reply: str, verdict: Verdict) -> None:
    assert read_verdict(reply, QUICK) == verdict


@pytest.mark.parametrize(
    ("reply", "verdict"),
    [
        ("Тут now.\n===\n+", OK),
        ("Тут now.\r\n  ===  \r\n\r\n+\r\n", OK),
        ("= D\n===\nНі, інакше.\n===\n= B\n---\nТак.", fixed("B", "Так.")),
        # only what follows the line counts
        ("= B\n===\n+", OK),
        ("+\n===\n= B", fixed("B")),
        ("= B\n===\nУсе гаразд", FAILED),
        ("+\n===\nНе знаю", FAILED),
        # also there the working may go on
        ("Раз.\n===\nОтже:\n= B", fixed("B")),
        # nothing follows it
        ("+\n===", OK),
        ("Робота.\n= B\n===\n", fixed("B")),
        ("===\n= B\n---\nТак.\n===", fixed("B", "Так.")),
        ("===", FAILED),
        ("===\n===", FAILED),
        ("a ===\n= B === C", fixed("B === C")),
    ],
)
def test_after_the_line(reply: str, verdict: Verdict) -> None:
    assert read_verdict(reply, QUICK) == verdict


@pytest.mark.parametrize(
    ("reply", "verdict"),
    [
        ("Слово now, тож is cooking.\n\n+", OK),
        ("v = 60 / 5\n= 12\n+", OK),
        ("= 12 виходить\nОтже, все так.\n+", OK),
        ("a + b\n+ c", FAILED),
        ("Щоранку.\n= B. cooks\n---\nБо так.", fixed("B. cooks", "Бо так.")),
        ("Рахуємо:\n= 60 / 5\nце 12.\n= B\n---\nТак.", fixed("B", "Так.")),
        ("Рахуємо:\n= 60 / 5\nце 12, усе гаразд.", FAILED),
        ("Два:\n= 1 — B\n\n  = 2 — A\n\n---\nТак.", fixed("1 — B\n2 — A", "Так.")),
        ("Отже\n=> B", FAILED),
    ],
)
def test_working_without_the_line(reply: str, verdict: Verdict) -> None:
    assert read_verdict(reply, QUICK) == verdict


@pytest.mark.parametrize(
    ("quick", "fix", "right"),
    [
        ("C. is cooking", "**c)** Is Cooking.", True),
        ("1 — B\n2 — A", "1 - B\n= 2: A", True),
        ("2,5", "2,5.", True),
        ("B. cooks", "C. cooks", False),
        ("5", "-5", False),
        ("25", "2.5", False),
        ("x > 3", "x < 3", False),
        ("x - 5", "x + 5", False),
    ],
)
def test_the_same_answer_written_otherwise_is_no_correction(
    quick: str, fix: str, right: bool
) -> None:
    assert read_verdict(f"= {fix}", quick) == (OK if right else fixed(fix))


@pytest.mark.parametrize(
    "line", ["3 — A. an", "3. A. an", "3) A. an", "3 A. an", "3: A. an", "**3** — A"]
)
def test_one_question_of_several_is_corrected(line: str) -> None:
    assert read_verdict(f"= {line}\n---\nБо так.", MANY) == fixed(
        f"1 — B. is\n2 — A. went\n{line}", "Бо так."
    )


def test_corrected_lines_keep_the_order_of_the_questions() -> None:
    assert read_verdict("= 3 — A\n= 1 — C", MANY) == fixed("1 — C\n2 — A. went\n3 — A")


def test_line_that_was_right_keeps_its_wording() -> None:
    verdict = read_verdict("= 1) b. IS\n= 2) B. goes\n= 3) D. the", MANY)
    assert verdict == fixed("1 — B. is\n2) B. goes\n3 — D. the")
    assert read_verdict("= is\n= was", "IS.\nhas") == fixed("IS.\nwas")


def test_named_question_that_was_right_is_no_correction() -> None:
    assert read_verdict("= 2. a) went", MANY) == OK


@pytest.mark.parametrize(
    ("quick", "fix"),
    [
        (MANY, "4 — B"),  # no such question
        (MANY, "B. goes"),  # which one?
        (MANY, "2 — B\nі ще щось"),
        ("3 — D. the", "3 — A. an"),  # a single answer
        ("1 — B\nA", "1 — C"),
        ("2.5 м\n3.5 м", "2.7 м"),  # numbers, not questions
        ("2 м\n2 с", "2 кг"),
    ],
)
def test_what_cannot_be_merged_is_the_whole_answer(quick: str, fix: str) -> None:
    reply = "\n".join(f"= {line}" for line in fix.split("\n"))
    assert read_verdict(reply, quick) == fixed(fix)
