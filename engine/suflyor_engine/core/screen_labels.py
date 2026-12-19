"""Question numbers and option letters at the start of an answer. No external dependencies.

One line of a test's answer is "3 — B. since": the label of the question, the letter or
number of the option, its text. The model writes the same in many ways: "3) B) since",
"Q3: (B) since", "a) since". A number alone says little: "2) UDP" may be the second
question or the second option, "10 м/с" is neither. `Label.sure` tells them apart.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_NUMBER = r"(\d{1,3}(?:\.\d{1,2})*)"
_WORD = r"(?:q|№|#|no\.|question|task|вопрос|задание|задача|питання|завдання)"
_NAMED = re.compile(
    rf"\(?{_WORD}\s*{_NUMBER}(?!\d)\)?(?:\s*(?:[.):—–]|-(?!\d)))?\s*", re.IGNORECASE
)
# a hyphen with spaces may be a minus: only before a word
_DASHED = re.compile(
    rf"\(?{_NUMBER}\)?(?:\s*(?:[—–]|:(?!\d))|\s+-(?=\s+[^\W\d])|-(?=[^\W\d_](?:[.)]|$)))\s*"
)
_MARKED = re.compile(rf"\(?{_NUMBER}[.)](?!\d)\s*")
_BARE = re.compile(rf"{_NUMBER}(?:\s+|$)")
_LETTER = re.compile(r"\(?([a-zа-яіїєґ])[.)](?=\s|$)\s*")
_CAPITAL = re.compile(r"[A-ZА-ЯІЇЄҐ]")
_OPTION = re.compile(
    r"""\(?([^\W\d_])[.)](?=\s|$)\s*        # "C. x", "c) x", "(C) x"
    |([A-ZА-ЯІЇЄҐ])\s*(?:[—–:]|-(?=\s))(?=\s*[^\W\d_]{2})\s*  # "C — is", not "A - B"
    |([^\W\d_])$""",
    re.VERBOSE,
)
_BOLD = re.compile(r"(?<!\w)\*\*(?=\S)(.+?)(?<=\S)\*\*(?!\w)")


@dataclass(frozen=True)
class Label:
    key: str  # "3", "1.1" or "a"
    rest: str  # the line without it
    # True: the label of a question; False: perhaps of an option; None: a number with
    # nothing to tell that it is a label at all
    sure: bool | None


def plain(line: str) -> str:
    """Without bold marks and spaces that mean nothing."""
    return " ".join(_BOLD.sub(r"\1", line).replace("−", "-").split())


def label_of(line: str) -> Label | None:
    """Of a `plain` line."""
    if m := _NAMED.match(line) or _DASHED.match(line):
        return Label(_key(m[1]), line[m.end() :], True)
    if m := _MARKED.match(line) or _LETTER.match(line):
        rest = line[m.end() :]
        return Label(_key(m[1]), rest, _OPTION.match(rest) is not None)
    if m := _BARE.match(line):
        rest = line[m.end() :]
        if _CAPITAL.fullmatch(rest):
            return Label(_key(m[1]), rest, False)
        marked = re.match(r"\(?[A-ZА-ЯІЇЄҐ][.)](?=\s|$)", rest)
        return Label(_key(m[1]), rest, True if marked else None)
    return None


def split_option(text: str) -> tuple[str, str]:
    """The letter of the option, "" if there is none, and the text after it."""
    m = _OPTION.match(text)
    return (m[1] or m[2] or m[3], text[m.end() :]) if m else ("", text)


def looks_like_answer(line: str) -> bool:
    """Starts with a label or with the letter of an option, so it is no formula."""
    line = plain(line)
    label = label_of(line)
    if label is not None and label.sure is not None:
        return True
    return _CAPITAL.match(line.lstrip("(")) is not None and bool(split_option(line)[0])


def in_a_row(keys: list[str]) -> bool:
    """1, 2, 3 or a, b, c or 2.1, 2.2"""
    return all(_next(a) == b for a, b in zip(keys, keys[1:], strict=False))


def _next(key: str) -> str:
    if key.isalpha():
        return chr(ord(key) + 1)
    *chapter, last = key.split(".")
    return ".".join([*chapter, str(int(last) + 1)])


def _key(text: str) -> str:
    return text if text.isalpha() else ".".join(str(int(n)) for n in text.split("."))
