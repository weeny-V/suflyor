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
        ("a ===\n= B ===", FAILED),
    ],
)
def test_after_the_line(reply: str, verdict: Verdict) -> None:
    assert read_verdict(reply, QUICK) == verdict


@pytest.mark.parametrize(
    ("reply", "verdict"),
    [
        ("Слово now, тож is cooking.\n\n+", OK),
        # a line with "=" that is no verdict: nobody knows what the "+" is about
        ("v = 60 / 5\n= 12\n+", FAILED),
        ("= 12 виходить\nОтже, все так.\n+", FAILED),
        ("= 60 / 5 = 12, тож відповідь вірна.", FAILED),
        ("= 60 / 5\n= 12, тож відповідь вірна.\nУсе так.", FAILED),
        ("Рахуємо.\n= 60 / 5", FAILED),
        ("+\n=> B", FAILED),
        ("= B\n---\nБо 60 / 5\n= 12", fixed("B", "Бо 60 / 5\n= 12")),
        ("a + b\n+ c", FAILED),
        ("Щоранку.\n= B. cooks\n---\nБо так.", fixed("B. cooks", "Бо так.")),
        ("Рахуємо:\n= 60 / 5\nце 12.\n= B\n---\nТак.", fixed("B", "Так.")),
        ("Рахуємо:\n= 60 / 5\nце 12, усе гаразд.", FAILED),
        (
            "Два:\n= 1 — B\n\n  = 2 — A\n\n---\nТак.",
            fixed("1 — B\n2 — A", "Так."),
        ),
        ("Отже\n=> B", FAILED),
    ],
)
def test_working_without_the_line(reply: str, verdict: Verdict) -> None:
    assert read_verdict(reply, QUICK) == verdict


@pytest.mark.parametrize(
    "reply",
    [
        "===\n+ 1, 2\n3 — B. since",
        "===\n+\n3) B. since\n---\nБо так.",
        "===\n3 — B. since\n+",
        "===\n+ 3 — B. since",
        "+ 1, 2\n3 — B. since",
    ],
)
def test_plus_next_to_an_answer_without_its_mark_does_not_confirm(reply: str) -> None:
    assert read_verdict(reply, MANY) == FAILED


@pytest.mark.parametrize("reply", ["1 — B\n2 — A\n3 — D\n+", "===\n+ 1, 2, 3"])
def test_working_and_numbers_do_not_spoil_the_plus(reply: str) -> None:
    assert read_verdict(reply, MANY) == OK


@pytest.mark.parametrize("line", ["", "Робота: 3 невірно.\n===\n"])
@pytest.mark.parametrize(
    "verdict",
    [
        "+ 1, 2\n= 3 — B. since\n---\nБо так.",
        "+\n= 3 — B. since\n---\nБо так.",
        "= 3 — B. since\n---\nБо так.\n+",
        "= 3 — B. since\n+\n---\nБо так.",
    ],
)
def test_plus_next_to_a_correction_does_not_confirm(line: str, verdict: str) -> None:
    assert read_verdict(line + verdict, MANY) == fixed(
        "1 — B. is\n2 — A. went\n3 — B. since", "Бо так."
    )


def test_every_question_with_a_why_of_its_own() -> None:
    reply = "===\n= 1 — C\n---\nПерше.\n= 3 — A\n---\nТретє."
    assert read_verdict(reply, MANY) == fixed(
        "1 — C\n2 — A. went\n3 — A", "Перше.\nТретє."
    )


def test_last_word_on_a_question_counts() -> None:
    reply = "= 1 — B. is\n= 3 — D\n---\nСтоп.\n= 1 — B. is\n= 3 — A\n---\nТак."
    assert read_verdict(reply, MANY) == fixed(
        "1 — B. is\n2 — A. went\n3 — A", "Стоп.\nТак."
    )


@pytest.mark.parametrize(
    ("quick", "fix", "right"),
    [
        ("C. is cooking", "**c)** is cooking.", True),
        ("C. is cooking", "C — is  cooking", True),
        ("C. is cooking", "(C) is cooking", True),
        ("C. is cooking", "C. Is cooking", False),
        ("True", "true", False),
        # an option that looks the same in Latin and Cyrillic
        ("В — 1996", "B) 1996", True),
        ("в) 1996", "В. 1996", True),
        ("в) 1996", "b) 1996", False),
        ("C. сat", "C. cat", False),  # not in its text
        # the letter alone names the same option
        ("1 — B", "1 — B. goes", True),
        ("B. goes", "B", True),
        ("A", "A. GET, C. PUT", False),
        ("A. GET, C. PUT", "A", False),
        ("C. is cooking", "C is cooking", False),
        ("1 — B. is", "1) (B) is", True),
        ("2) UDP", "2. UDP", True),
        ("C", "c.", True),
        ("−5", "-5", True),
        ("2,5", "2,5.", True),
        ("'5'", "5", False),
        ("«так»", "так", False),
        ("B. cooks", "C. cooks", False),
        ("5", "-5", False),
        ("25", "2.5", False),
        ("x > 3", "x < 3", False),
        ("x - 5", "x + 5", False),
        ("(a + b) * c", "a + b * c", False),
        ("a * b", "a b", False),
        ("2**3**4", "234", False),
        ("[1, 2]", "1, 2", False),
        ('["1"]', "[1]", False),
        ("10:30", "1030", False),
        ("a;b", "ab", False),
        ("wait...", "wait", False),
    ],
)
def test_the_same_answer_written_otherwise_is_no_correction(
    quick: str, fix: str, right: bool
) -> None:
    expected = OK if right else fixed(fix)
    assert read_verdict(f"===\n= {fix}", quick) == expected


def test_same_answers_to_several_questions() -> None:
    assert read_verdict("= 1 - B\n= 2: A", "1 — B\n2 — A") == OK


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
    verdict = read_verdict("= 1) b. is\n= 2) B. goes\n= 3) D", MANY)
    assert verdict == fixed("1 — B. is\n2) B. goes\n3 — D. the")
    assert read_verdict("= is\n= was", "is.\nhas") == fixed("is.\nwas")
    assert read_verdict("= B\n= C\n= D", MANY) == fixed("1 — B. is\nC\n3 — D. the")


@pytest.mark.parametrize(
    ("quick", "fix"),
    [
        ("1. GET\n2. POST\n3. PUT", "1. GET\n3. PUT"),
        ("1. GET\n2. POST\n3. PUT", "1. GET\n4. PATCH"),
        ("A. GET\nB. POST\nC. PUT", "A. GET\nC. PUT"),
        ("A. GET\nB. POST\nC. PUT", "A. GET\nD. PATCH"),
        ("A. GET\nC. PUT", "B. POST\nD. PATCH"),
        ("x = 2\nx = 3", "x = 2"),
        (MANY, "2. a) went"),
    ],
)
def test_lines_that_are_left_out_were_wrong(quick: str, fix: str) -> None:
    """Nothing it names is changed, so it is no correction of single questions."""
    reply = "===\n" + "\n".join(f"= {line}" for line in fix.split("\n"))
    assert read_verdict(reply, quick) == fixed(fix)


@pytest.mark.parametrize(
    ("quick", "fix", "whole"),
    [
        ("1.1 — B\n1.2 — A", "1.2 — C", "1.1 — B\n1.2 — C"),
        ("Q1: B\nQ2: A", "2 — C", "Q1: B\n2 — C"),
        ("№1 B\n№2 A", "№2 C", "№1 B\n№2 C"),
        ("1. 5 м\n2. 7 м", "2. 8 м", "1. 5 м\n2. 8 м"),
        ("1 B\n2 A", "2 C", "1 B\n2 C"),
        ("1 — B\n2 — 5", "2 — -5", "1 — B\n2 — -5"),
    ],
)
def test_labels_of_questions(quick: str, fix: str, whole: str) -> None:
    assert read_verdict(f"= {fix}\n---\nТак.", quick) == fixed(whole, "Так.")


@pytest.mark.parametrize(
    ("quick", "fix", "whole"),
    [
        (MANY, "4 — B", f"{MANY}\n4 — B"),
        ("1 — B\n3 — D", "2 — A", "1 — B\n3 — D\n2 — A"),
        ("1 — B\n3 — D", "1 — B\n2 — A\n3 — C", "1 — B\n3 — C\n2 — A"),
        ("Q1: B", "Q2: A", "Q1: B\nQ2: A"),
        ("№1 — B", "№2 — A\n№3 — C", "№1 — B\n№2 — A\n№3 — C"),
    ],
)
def test_question_that_was_missed_is_added(quick: str, fix: str, whole: str) -> None:
    reply = "===\n" + "\n".join(f"= {line}" for line in fix.split("\n"))
    assert read_verdict(reply, quick) == fixed(whole)


@pytest.mark.parametrize(
    ("quick", "fix"),
    [
        (MANY, "B. goes"),  # which one?
        (MANY, "2 — B\nі ще щось"),
        ("1 — B\nA", "1 — C"),
        ("a) 5\nb) 7", "b) 8"),  # questions or options
        ("2.5 м\n3.5 м", "2.7 м"),
        ("1 — B\n1 — A", "1 — C"),  # two parts of a test
    ],
)
def test_correction_that_cannot_be_matched_comes_after_the_answer(
    quick: str, fix: str
) -> None:
    reply = "===\n" + "\n".join(f"= {line}" for line in fix.split("\n"))
    assert read_verdict(reply, quick) == fixed(f"{quick}\n{fix}")


@pytest.mark.parametrize(
    ("quick", "fix"),
    [
        ("3 — D. the", "3 — A. an"),  # a single answer
        ("C. is cooking", "B. cooks"),
        ("c) is cooking", "b) cooks"),  # options, not questions
        ("2) UDP", "1) TCP"),
        ("C. is cooking", "1 — B. cooks"),
        ("2 — UDP", "3 — TCP"),
        ("3–5 дней", "4–5 дней"),
        ("3 — D. the", "4 — B. at"),
        ("C. is cooking", "1 — B\n2 — A"),
        ("x = 2", "x = 2\nx = 3"),
    ],
)
def test_correction_of_one_question_is_the_whole_answer(quick: str, fix: str) -> None:
    reply = "===\n" + "\n".join(f"= {line}" for line in fix.split("\n"))
    assert read_verdict(reply, quick) == fixed(fix)
