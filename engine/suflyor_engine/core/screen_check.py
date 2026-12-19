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

What comes out is always the whole right answer:
- The check is asked for a line for every question, but may name only the wrong ones. So
  lines with numbers are joined: those of the quick answer in their order, each as it was
  or corrected, then the new ones.
- A correction that leaves out lines and changes none of those it names is the whole
  answer already: the numbers were of options, and those left out are wrong.
- One line corrects one line, whatever numbers they have: "2 — UDP", "3 — TCP". But "Q2"
  and "№2" are surely questions.
- Without numbers, as many lines stand for each other in order. Fewer that repeat none of
  the quick ones cannot be matched: they come after the quick answer, where nothing is
  known to be wrong.
Everything unclear is shown to the user as a correction or as a failed check, never as
confirmed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from itertools import dropwhile
from typing import Literal

from suflyor_engine.core.screen_labels import (
    Label,
    label_of,
    looks_like_answer,
    plain,
    split_option,
)

_LINE = re.compile(r"={3,}")  # between the working and the verdict
_RESULT = re.compile(r"=(?![=>])\s*(?=\S)")
_CAPITAL_ALONE = re.compile(r"\b[A-ZА-ЯІЇЄҐ]\b")
_LOOKALIKES = str.maketrans("АВСЕНІКМОРТХасеіорх", "ABCEHIKMOPTXaceiopx")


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
        # an answer next to the "+" may be a correction without its mark
        verdict = lines if sure else dropwhile(lambda x: not x.startswith("+"), lines)
        unclear = any(label_of(line.lstrip("+ ")) for line in verdict)
        return Verdict("confirmed" if right and not unclear else "failed")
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
    named = [run for run in runs if all(label_of(text(i)) for i in run)]
    if len(named) > 1:  # each may have a why of its own; the last word on one counts
        said = [text(i) for run in named for i in run]
        last = {label.key: x for x in said if (label := label_of(x))}
        return list(last.values()), _why(lines[named[0].start :], set(said))
    chosen: range | None = None
    for run in runs:
        if chosen is not None and "---" in lines[chosen.stop : run.start - 1]:
            break  # a formula in the why
        chosen = run
    if chosen is None:
        return [], ""
    return [text(i) for i in chosen], _why(lines[chosen.stop :], set())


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

    old, new = _by_number(quick), _by_number(fix)
    if old and new and (len(old) > 1 or next(iter(old.values()))[0].named):
        named = old.keys() & new.keys()
        kept = [
            right(line, new.get(key, ("", line))[1]) for key, (_, line) in old.items()
        ]
        if named and kept == quick and len(named) < len(old):
            return fix
        return kept + [line for key, (_, line) in new.items() if key not in old]
    if len(fix) == len(quick):
        return [right(a, b) for a, b in zip(quick, fix, strict=True)]
    if len(fix) > len(quick) or any(_same(a, b) for a in quick for b in fix):
        return fix
    return quick + fix


def _by_number(lines: list[str]) -> dict[str, tuple[Label, str]] | None:
    """None if not every line has a number of its own."""
    found = {label.key: (label, x) for x in lines if (label := label_of(x))}
    return found if len(found) == len(lines) else None


def _same(a: str, b: str) -> bool:
    """One answer written in two ways. Only what surely means nothing is ignored: bold,
    spare spaces, a final full stop, the kind of minus and of mark after a number or an
    option letter, the case and the alphabet of that letter. The letter alone is the same
    as with its text, unless that names another option."""
    (number_a, letter_a, text_a), (number_b, letter_b, text_b) = (
        _essence(a),
        _essence(b),
    )
    if number_a != number_b and number_a and number_b:
        return False
    if letter_a.casefold() != letter_b.casefold() and letter_a.translate(
        _LOOKALIKES
    ) != letter_b.translate(_LOOKALIKES):
        return False
    if letter_a and not (text_a and text_b):
        return not _CAPITAL_ALONE.search(text_a + text_b)
    return text_a == text_b


def _essence(line: str) -> tuple[str, str, str]:
    """The number, the option and its text."""
    line = plain(line)
    if line.endswith(".") and not line.endswith(".."):
        line = line[:-1].rstrip()
    label = label_of(line)
    option, text = split_option(label.rest if label else line)
    return label.key if label else "", option, text
