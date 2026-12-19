"""Reading the check of a quick answer to a task on the screen. No external dependencies.

The reply should be a short working, a line "===", then the verdict: "+" or the
correction ("= ..." lines, "---", why). The model may leave the line out or write the
working anyway, so the verdict is looked for:
- after the last line "===", if anything follows it, else in the whole reply;
- a last line that is just "+" confirms, whatever stands before it;
- a text that starts with "+" or "=" is the verdict itself;
- otherwise the last run of "= " lines is the correction, if only "---" and why follow
  it. A "= ..." line with more working after it is working.

A correction may name only the questions that were wrong: the others are taken from the
quick answer, so that what comes out is always the whole right answer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from suflyor_engine.core.screen_format import ScreenParser

# How two ways to write one answer may differ. Every other character counts: "-5" is not
# "5", "2.5" is not "25", "x > 3" is not "x < 3".
_PUNCTUATION = re.compile(
    r"""[\s*_`"'«»“”„’()\[\]:;—–]|(?<!\d)[.,]|[.,](?!\d)|(?<!\S)[-−](?!\S)"""
)
# "3", "3.", "3)", "3 —" before an answer, but not "2.5" or "3x"
_NUMBER = re.compile(r"\s*\**(\d+)\**(?:\s*[.):—–-](?!\d)|\s|$)")


@dataclass(frozen=True)
class Verdict:
    state: Literal["confirmed", "corrected", "failed"]
    result: str = ""  # the whole right answer, only when corrected, like `why`
    why: str = ""


_CONFIRMED = Verdict("confirmed")
_FAILED = Verdict("failed")


def read_verdict(reply: str, quick: str) -> Verdict:
    """`quick` is the result of the quick answer, its lines apart."""
    text = _verdict_text(reply)
    if text.startswith("+"):
        return _CONFIRMED
    if not text.startswith("="):
        return _FAILED
    parser = ScreenParser()
    pieces = parser.feed(text) + parser.finish()[0]
    result, why = (
        "".join(piece for part, piece in pieces if part == wanted)
        for wanted in ("result", "body")
    )
    if not result:
        return _FAILED
    result = _whole(quick, result)
    return _CONFIRMED if _same(result, quick) else Verdict("corrected", result, why)


def _verdict_text(reply: str) -> str:
    """From the first character of the verdict on; "" if there is none."""
    lines = reply.strip().splitlines()
    marks = [i for i, line in enumerate(lines) if line.strip() == "==="]
    if marks and (after := "\n".join(lines[marks[-1] + 1 :]).strip()):
        lines = after.splitlines()
    else:
        lines = [line for line in lines if line.strip() != "==="]
    while lines and not lines[0].strip():
        del lines[0]
    while lines and not lines[-1].strip():
        del lines[-1]
    if not lines:
        return ""
    if lines[-1].strip() == "+":
        return "+"
    text = "\n".join(lines).strip()
    return text if text.startswith(("+", "=")) else _last_run(lines)


def _last_run(lines: list[str]) -> str:
    """The last lines in a row that start with "= " (blank ones may stand between), with
    "---" and why; "" if anything else follows them."""
    marked = [i for i, line in enumerate(lines) if line.lstrip().startswith("= ")]
    if not marked:
        return ""
    start = end = marked[-1]
    while start > 0 and (start - 1 in marked or not lines[start - 1].strip()):
        start -= 1
    after = next((line.strip() for line in lines[end + 1 :] if line.strip()), "---")
    return "\n".join(lines[start:]).strip() if after == "---" else ""


def _whole(quick: str, fix: str) -> str:
    """The right answer to all the questions. A line that says the same as the quick one
    keeps its wording: only what is wrong looks changed."""
    before, after = quick.split("\n"), fix.split("\n")
    old, new = _by_number(before), _by_number(after)
    if len(old) > 1 and new and new.keys() <= old.keys():
        pairs = [(line, new.get(n, line)) for n, line in old.items()]
    elif len(before) == len(after):
        pairs = list(zip(before, after, strict=True))
    else:
        return fix
    return "\n".join(a if _same(a, b) else b for a, b in pairs)


def _by_number(lines: list[str]) -> dict[int, str]:
    """Empty unless every line starts with a number of its own."""
    found = [_NUMBER.match(line) for line in lines]
    numbered = {int(m[1]): line for m, line in zip(found, lines, strict=True) if m}
    return numbered if len(numbered) == len(lines) else {}


def _same(a: str, b: str) -> bool:
    return _PUNCTUATION.sub("", a.casefold()) == _PUNCTUATION.sub("", b.casefold())
