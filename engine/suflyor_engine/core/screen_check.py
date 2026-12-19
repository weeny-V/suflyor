"""Reading the check of a quick answer to a task on the screen. No external dependencies.

The reply should be a short working, a line "===", then the verdict: "+" or the
correction ("= ..." lines, "---", why). The model may mix these up, so:
- What follows the last line "===" is the verdict. Without one (or with nothing after it)
  the verdict is looked for in the whole reply, where "= ..." may also be the working.
- "+" confirms only if no line starts with "=". With both, the "=" lines are the
  correction: "+ 1, 2, 4" and "= 3 — B. since".
- The correction is the last run of "=" lines, or all of those that name their questions.
  In a reply without "===" a run followed by text other than "---" is working, and so is
  one at the very end, unless it names its question or option or is all there is.

What comes out is always the whole right answer, so that the card can show what was wrong
by comparing the lines: first the lines of the quick answer in their order, each as it
was or corrected, then those that are new. A correction may name only the questions that
were wrong or missed; the labels tell which. If it cannot be matched with a quick answer
to several questions, nothing is known to be wrong there, and the correction comes after
it. Everything unclear is shown to the user as a correction or as a failed check, never
as confirmed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from suflyor_engine.core.screen_labels import (
    Label,
    in_a_row,
    label_of,
    looks_like_answer,
    plain,
    split_option,
)

_LINE = re.compile(r"={3,}")  # between the working and the verdict
_RESULT = re.compile(r"=(?![=>])\s*(?=\S)")
_QUOTES = ('""', "''", "«»", "“”", "„“", "„”", "‘’", "``")


@dataclass(frozen=True)
class Verdict:
    state: Literal["confirmed", "corrected", "failed"]
    result: str = ""  # the whole right answer, only when corrected, like `why`
    why: str = ""


def read_verdict(reply: str, quick: str) -> Verdict:
    """`quick` is the result of the quick answer, its lines apart."""
    lines = [line.strip() for line in reply.splitlines() if line.strip()]
    marks = [i for i, line in enumerate(lines) if _LINE.fullmatch(line)]
    sure = bool(marks) and marks[-1] + 1 < len(lines)
    if sure:
        lines = lines[marks[-1] + 1 :]
    else:
        lines = [line for line in lines if not _LINE.fullmatch(line)]
    if not any(line.startswith("=") for line in lines):
        right = bool(lines) and (lines[0].startswith("+") or lines[-1] == "+")
        return Verdict("confirmed" if right else "failed")
    fix, why = _correction(lines, sure)
    if not fix:
        return Verdict("failed")
    whole = _whole(quick.split("\n"), fix)
    if whole == quick.split("\n"):
        return Verdict("confirmed")
    return Verdict("corrected", "\n".join(whole), why)


# --- finding the correction ---------------------------------------------------


def _correction(lines: list[str], sure: bool) -> tuple[list[str], str]:
    """Its lines without the mark, and why. No lines: there is none."""
    lines = [x for x in lines if not (x.startswith("+") if sure else x == "+")]
    runs: list[range] = []
    for i, line in enumerate(lines):
        if not _RESULT.match(line):
            continue
        if runs and runs[-1].stop == i:
            runs[-1] = range(runs[-1].start, i + 1)
        else:
            runs.append(range(i, i + 1))

    def text(i: int) -> str:
        return _RESULT.sub("", lines[i], count=1)

    def may_be_verdict(run: range) -> bool:
        if sure:
            return True
        if run.stop < len(lines):
            return lines[run.stop] == "---"
        alone = len(run) == len(lines) and not any("=" in text(i) for i in run)
        return alone or all(looks_like_answer(text(i)) for i in run)

    runs = [run for run in runs if may_be_verdict(run)]
    named = [run for run in runs if all(_names_a_question(plain(text(i))) for i in run)]
    if len(named) > 1:  # each may have a why of its own
        taken = {i for run in named for i in run}
        last = {_label(text(i)).key: text(i) for i in sorted(taken)}
        return list(last.values()), _why(lines[named[0].start :], set(last.values()))
    chosen: range | None = None
    for run in runs:
        if chosen is not None and "---" in lines[chosen.stop : run.start - 1]:
            break  # a formula in the why
        chosen = run
    if chosen is None:
        return [], ""
    return [text(i) for i in chosen], _why(lines[chosen.stop :], set())


def _names_a_question(line: str) -> bool:
    label = label_of(line)
    return label is not None and bool(label.sure)


def _label(line: str) -> Label:
    label = label_of(plain(line))
    assert label is not None
    return label


def _why(lines: list[str], results: set[str]) -> str:
    return "\n".join(
        line
        for line in lines
        if line != "---"
        and not line.startswith("@@")
        and _RESULT.sub("", line, count=1) not in results
    )


# --- putting it together with the quick answer --------------------------------


def _whole(quick: list[str], fix: list[str]) -> list[str]:
    """A line that says the same as the quick one keeps its wording."""

    def right(old: str, new: str) -> str:
        return old if _same(old, new) else new

    old = _questions(quick)
    new = _of_questions(fix, old) if old else None
    if old and new:
        kept = [right(line, new.get(key, line)) for key, line in old.items()]
        return kept + [line for key, line in new.items() if key not in old]
    labels = [label_of(plain(line)) for line in quick + fix]
    if len(quick) == len(fix) and (
        len(fix) == 1 or not any(label and label.sure for label in labels)
    ):
        return [right(a, b) for a, b in zip(quick, fix, strict=True)]
    if any(label and label.sure is not None for label in labels):
        return quick + fix
    return fix


def _questions(lines: list[str]) -> dict[str, str] | None:
    """The lines of an answer to several questions, or to one that is named. Numbers and
    letters that may be those of options have to stand in a row."""
    labels = [label_of(plain(line)) for line in lines]
    found = {
        label.key: line for label, line in zip(labels, lines, strict=True) if label
    }
    if len(found) < len(lines):
        return None
    if all(label and label.sure for label in labels):
        return found
    return found if len(found) > 1 and _first(found) and in_a_row([*found]) else None


def _first(found: dict[str, str]) -> bool:
    """With nothing but bare numbers, "2 м" and "3 м" are no questions 2 and 3."""
    bare = any(_label(line).sure is None for line in found.values())
    return not bare or next(iter(found)) == "1"


def _of_questions(lines: list[str], known: dict[str, str]) -> dict[str, str] | None:
    found: dict[str, str] = {}
    for line in lines:
        label = label_of(plain(line))
        if label is None or label.key in found:
            return None
        if label.sure is None and label.key not in known:
            return None
        found[label.key] = line
    return found


def _same(a: str, b: str) -> bool:
    """One answer written in two ways. Only what surely means nothing is ignored: case,
    bold, spare spaces, a final full stop, quotes around the whole, the kind of minus and
    of mark after a question number or an option letter."""
    x, y = _essence(a), _essence(b)
    return x[1:] == y[1:] and (x[0] == y[0] or "" in (x[0], y[0]))


def _essence(line: str) -> tuple[str, str, str]:
    """The question, the option and its text."""
    line = plain(line)
    label = label_of(line)
    question = ""
    if (
        label
        and label.sure is not None
        and not (label.key.isalpha() and not label.sure)
    ):
        question, line = label.key, label.rest
    option, text = split_option(_bare(line))
    return question, option.casefold(), _bare(text).casefold()


def _bare(text: str) -> str:
    text = text.strip()
    if text.endswith(".") and not text.endswith(".."):
        text = text[:-1].rstrip()
    if len(text) > 1 and text[0] + text[-1] in _QUOTES:
        text = text[1:-1].strip()
    return text
