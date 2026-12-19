"""Question numbers and option letters at the start of an answer. No external dependencies.

One line of a test's answer is "3 — B. since": the number of the question, the letter of
the option, its text. The model writes the same in many ways: "3) B) since", "Q3: (B)".
A number may also be that of an option ("2) UDP"): the line alone does not tell.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_NUMBER = r"(\d{1,3}(?:\.\d{1,2})*)"
_WORD = r"(?:q|№|#|no\.|question|task|вопрос|задание|задача|питання|завдання)"
_NAMED = re.compile(
    rf"\(?{_WORD}\s*{_NUMBER}(?!\d)\)?(?:\s*(?:[.):—–]|-(?!\d)))?\s*", re.IGNORECASE
)
_NUMBERED = re.compile(
    rf"""\(?{_NUMBER}(?:
        [.)](?!\d)                          # "3. B", not "2.5"
        |\)?\s*:(?!\d)                      # not "10:30"
        |\)?(?:\s+[—–]|[—–](?!\d))          # not "3–5"
        |\)?\s+-(?=\s+[^\W\d])              # not "10 - 5"
        |-(?=[^\W\d_](?:[.)]|$))            # "3-B"
        |\s+(?=[A-ZА-ЯІЇЄҐ](?:[.)]|$))      # "3 B"
    )\s*""",
    re.VERBOSE,
)
_OPTION = re.compile(
    r"""\(?([^\W\d_])[.)](?=\s|$)\s*        # "C. x", "c) x", "(C) x"
    |([A-ZА-ЯІЇЄҐ])\s*(?:[—–:]|-(?=\s+[^\W\d_]{2}))\s*  # "C — x", not "A - B"
    |([^\W\d_])$""",
    re.VERBOSE,
)
_BOLD = re.compile(r"(?<!\w)\*\*(?=\S)(.+?)(?<=\S)\*\*(?!\w)")


@dataclass(frozen=True)
class Label:
    key: str  # "3" or "1.1"
    rest: str  # the line without it
    named: bool  # "Q3" or "№3": surely a question


def plain(line: str) -> str:
    """Without bold marks and spaces that mean nothing."""
    return " ".join(_BOLD.sub(r"\1", line).replace("−", "-").split())


def label_of(line: str) -> Label | None:
    line = plain(line)
    named = _NAMED.match(line)
    m = named or _NUMBERED.match(line)
    if not m or m.end() == len(line):  # a label needs an answer
        return None
    key = ".".join(str(int(n)) for n in m[1].split("."))
    return Label(key, line[m.end() :], bool(named))


def split_option(text: str) -> tuple[str, str]:
    """The letter of the option, "" if there is none, and the text after it."""
    m = _OPTION.match(text)
    return (m[1] or m[2] or m[3], text[m.end() :]) if m else ("", text)


def looks_like_answer(line: str) -> bool:
    """Starts with the number of a question or the letter of an option: no formula."""
    return label_of(line) is not None or split_option(plain(line))[0].isupper()
