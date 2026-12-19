"""Streaming parser of the model's answer. No external dependencies.

The answer is: bullet lines ("- text"), a line "---", the spoken text, a line "@@ ...".

What `feed` and `finish` deliver, however the text was cut into chunks (the pieces of
one part joined together are always the same):
- "bullets": the bullets, one per line, without the "- " ("* " and "• " count too),
  trimmed, empty ones skipped, joined by "\\n" with no newline at the start or end.
  **bold** marks stay as they are.
- "body": the spoken text after "---" (or, if there is no "---", from the first line
  that is not a bullet), trimmed at both ends. Line breaks inside stay as "\\n"; "---"
  inside it is text.
- The "@@" line is never delivered; it gives the sources.
- Whatever follows the "@@" line is dropped. "\\r\\n" is read as "\\n".

Text is delivered as early as possible: only the start of a line that may still turn
into a marker ("-", "--", "@") is held back, and spaces at the end of a line or
of the text until something follows them.
"""

from __future__ import annotations

import re
from typing import Literal

AnswerPart = Literal["bullets", "body"]
AnswerOrigin = tuple[Literal["file", "general", "template"], int | None]
Piece = tuple[AnswerPart, str]

_BULLET_MARKS = "-*•"
_DASHES_ONLY = re.compile(r"-[- ]*")


class AnswerParser:
    def __init__(self) -> None:
        self._state: Literal["bullets", "body", "done"] = "bullets"
        self._cr = (
            False  # a "\r" at the end of the last chunk, not yet known to be "\r\n"
        )
        self._line = ""  # start of the current line that is not yet understood
        self._kind: Literal["new", "bullet", "text", "marker"] = "new"
        self._ws = ""  # spaces (and in the body line breaks) held until text follows
        self._bullets_started = False  # some bullet text was delivered
        self._bullet_has_text = False  # the current bullet has text
        self._body_has_text = False
        self._sources: list[AnswerOrigin] = []
        self._out: list[Piece] = []

    def feed(self, chunk: str) -> list[Piece]:
        self._out = []
        text = ("\r" if self._cr else "") + chunk
        self._cr = text.endswith("\r")
        if self._cr:
            text = text[:-1]
        for ch in text.replace("\r\n", "\n").replace("\r", "\n"):
            self._char(ch)
        return self._out

    def finish(self) -> tuple[list[Piece], tuple[AnswerOrigin, ...]]:
        """Deliver what was held back and close the answer."""
        self._out = []
        if self._state != "done":
            if self._cr:
                self._char("\n")
            self._char("\n")  # ends the last line, held text and markers included
            self._state = "done"
        self._cr = False
        return self._out, tuple(self._sources)

    # -- characters ---------------------------------------------------------------

    def _char(self, ch: str) -> None:
        if self._state == "done":
            return
        if self._kind == "bullet":
            self._bullet_char(ch)
        elif self._kind == "text":
            self._body_char(ch)
            if ch == "\n":
                self._new_line()
        elif ch == "\n":
            self._end_held_line()
        else:
            self._line += ch
            self._classify()

    def _new_line(self) -> None:
        self._line = ""
        self._kind = "new"

    def _classify(self) -> None:
        """Decide what the current line is from its start, or wait for more."""
        s = self._line.lstrip()
        if not s:
            return
        first = s[0]
        if first == "@":
            if len(s) == 1:
                return
            if s[1] == "@":
                self._kind = "marker"
                return
        elif self._state == "bullets" and first in _BULLET_MARKS:
            if len(s) == 1:
                return
            if s[1] == " ":
                self._kind = "bullet"
                self._line = ""
                self._bullet_has_text = False
                self._ws = ""
                return
            if first == "-" and _DASHES_ONLY.fullmatch(s):
                return  # maybe "---"; known at the end of the line
        self._to_text()

    def _to_text(self) -> None:
        self._kind = "text"
        if self._state == "bullets":
            self._state = "body"
            self._ws = ""
        line, self._line = self._line, ""
        for c in line:
            self._body_char(c)

    def _end_held_line(self) -> None:
        """A line ended while it was still not understood: blank, a lone mark, "---" or "@@"."""
        s = self._line.strip()
        if self._kind == "marker":
            self._read_sources(s[2:])
            self._state = "done"
        elif self._state == "bullets" and s == "---":
            self._state = "body"
            self._ws = ""
            self._new_line()
        elif not s:
            if self._state == "body":
                for c in self._line + "\n":
                    self._body_char(c)
            self._new_line()
        else:
            self._to_text()
            self._body_char("\n")
            self._new_line()

    # -- delivery -----------------------------------------------------------------

    def _bullet_char(self, ch: str) -> None:
        if ch == "\n":
            self._ws = ""
            self._new_line()
            return
        if ch in " \t":
            if self._bullet_has_text:
                self._ws += ch
            return
        if not self._bullet_has_text:
            self._bullet_has_text = True
            if self._bullets_started:
                self._emit("bullets", "\n")
            self._bullets_started = True
        self._emit("bullets", self._ws + ch)
        self._ws = ""

    def _body_char(self, ch: str) -> None:
        if ch in " \t\n":
            if self._body_has_text:
                self._ws += ch
            return
        self._body_has_text = True
        self._emit("body", self._ws + ch)
        self._ws = ""

    def _emit(self, part: AnswerPart, text: str) -> None:
        if self._out and self._out[-1][0] == part:
            self._out[-1] = (part, self._out[-1][1] + text)
        else:
            self._out.append((part, text))

    def _read_sources(self, rest: str) -> None:
        for token in re.split(r"[,\s]+", rest.strip().lower()):
            if token == "general":
                origin: AnswerOrigin = ("general", None)
            elif token == "template":
                origin = ("template", None)
            elif token.isascii() and token.isdigit() and int(token) >= 1:
                origin = ("file", int(token))
            else:
                continue
            if origin not in self._sources:
                self._sources.append(origin)
