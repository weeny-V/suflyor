"""Streaming parser of the model's answer. No external dependencies.

The answer should be: bullet lines ("- text"), a line "---", the spoken text, a line
"@@ ...". The model may deviate (an intro line, no "---"), so the rules are:
- Before "---" and before the first non-bullet line that follows bullets, a line that
  starts with a bullet mark ("- ", "* ", "• ", "1. ", "1) ") is a bullet, also after an
  intro. Marks of any kind in the body (after "---" or after the bullets) are text.
- The first line that is exactly "---" is the separator, wherever it is. It is never shown.
  So is a bullet with nothing but "---" in it ("- ---").
- A line starting with "@@" is the source line; it is never shown and ends the answer.

What `feed` and `finish` deliver, however the text was cut into chunks (the pieces of
one part joined together are always the same):
- "bullets": the bullets, one per line, without the mark, trimmed, empty ones skipped,
  joined by "\\n" with no newline at the start or end. **bold** marks stay as they are.
- "body": everything else: an intro, if any, and the spoken text, trimmed at both ends.
  Line breaks inside stay as "\\n". If bullets or the separator came between two pieces
  of text, they are joined by one "\\n". A second line "---" in the body is text, but is
  shown only if more text follows it. "\\r\\n" is read as "\\n".
- Whatever follows the "@@" line is dropped. A marker that is unfinished when the
  answer ends ("@", "-", "--" alone on the last line) is dropped.

Text is delivered as early as possible: only the start of a line that may still turn
into a marker (a lone "-", "--", "@", a number up to its "." or ")", or the dashes a
bullet begins with) is held back,
and spaces at the end of a line or of the text until something follows them.
"""

from __future__ import annotations

import re
from typing import Literal

AnswerPart = Literal["bullets", "body"]
AnswerOrigin = tuple[Literal["file", "general", "template"], int | None]
Piece = tuple[AnswerPart, str]

_DASHES_ONLY = re.compile(r"-[- ]*")
_NUMBER_START = re.compile(r"\d{1,2}[.)]?")  # may still become "1. "
_NUMBER_MARK = re.compile(r"\d{1,2}[.)] ")


def read_sources(line: str) -> list[AnswerOrigin]:
    """What the text after "@@" names, each once; anything else in it is skipped."""
    origins: list[AnswerOrigin] = []
    for token in re.split(r"[,\s]+", line.strip().lower()):
        if token == "general":
            origin: AnswerOrigin = ("general", None)
        elif token == "template":
            origin = ("template", None)
        elif token.isascii() and token.isdigit() and int(token) >= 1:
            origin = ("file", int(token))
        else:
            continue
        if origin not in origins:
            origins.append(origin)
    return origins


class AnswerParser:
    def __init__(self) -> None:
        # intro: no bullet yet; bullets: some seen; body: the spoken text; done: after "@@"
        self._phase: Literal["intro", "bullets", "body", "done"] = "intro"
        self._separated = False  # the "---" line was seen
        self._cr = (
            False  # a "\r" at the end of the last chunk, not yet known to be "\r\n"
        )
        self._line = ""  # start of the current line that is not yet understood
        self._kind: Literal["new", "bullet", "text", "marker"] = "new"
        self._ws = ""  # spaces (and in the body line breaks) held until text follows
        self._bullets_started = False  # some bullet text was delivered
        self._bullet_has_text = False  # the current bullet has text
        self._dashes = ""  # what the current bullet begins with: maybe the separator
        self._body_has_text = False
        self._gap = False  # bullets or the separator came after body text
        self._sources: list[AnswerOrigin] = []
        self._out: list[Piece] = []

    @property
    def separated(self) -> bool:
        """The line "---" has come."""
        return self._separated

    @property
    def in_bullets(self) -> bool:
        """A bullet has come, and another one may follow."""
        return self._phase == "bullets" and self._bullets_started

    def continue_bullet(self) -> bool:
        """At the start of a line: what follows goes on with the last bullet, after a
        space. False, and nothing changes, if the bullets have not begun or are over."""
        if not self.in_bullets or self._line:
            return False
        self._kind = "bullet"
        self._bullet_has_text = True
        self._ws = " "
        return True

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
        if self._phase != "done":
            if self._kind == "new" and self._line.strip() in ("@", "-", "--"):
                self._line = ""  # an unfinished marker
            if self._cr:
                self._char("\n")
            self._char("\n")  # ends the last line, held text and markers included
            self._phase = "done"
        self._cr = False
        return self._out, tuple(self._sources)

    # -- characters ---------------------------------------------------------------

    def _char(self, ch: str) -> None:
        if self._phase == "done":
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
        bullets_allowed = self._phase in ("intro", "bullets")
        if first == "@":
            if len(s) == 1:
                return
            if s[1] == "@":
                self._kind = "marker"
                return
        elif first == "-":
            if len(s) == 1:
                return
            if bullets_allowed and s[1] == " ":
                self._start_bullet()
                return
            if s[1] == "-" and _DASHES_ONLY.fullmatch(s):
                return  # maybe "---"; known at the end of the line
        elif bullets_allowed and first in "*•":
            if len(s) == 1:
                return
            if s[1] == " ":
                self._start_bullet()
                return
        elif bullets_allowed and first.isdigit():
            if _NUMBER_START.fullmatch(s):
                return
            if _NUMBER_MARK.match(s):
                self._start_bullet()
                return
        self._to_text()

    def _start_bullet(self) -> None:
        self._kind = "bullet"
        self._phase = "bullets"
        self._line = ""
        self._bullet_has_text = False
        self._dashes = ""
        if self._body_has_text:
            self._gap = True
        self._ws = ""

    def _to_text(self) -> None:
        self._kind = "text"
        if self._phase == "bullets":
            self._phase = "body"
        line, self._line = self._line, ""
        for c in line:
            self._body_char(c)

    def _end_held_line(self) -> None:
        """A line ended while it was still not understood: blank, a lone mark, "---" or "@@"."""
        s = self._line.strip()
        if self._kind == "marker":
            self._sources = read_sources(s[2:])
            self._phase = "done"
        elif s == "---" and not self._separated:
            self._separate()
        elif s == "---":
            self._ws += "---"  # text, but only if more text follows
            self._body_char("\n")
            self._new_line()
        elif not s:
            if self._phase != "bullets":
                for c in self._line + "\n":
                    self._body_char(c)
            self._new_line()
        else:
            self._to_text()
            self._body_char("\n")
            self._new_line()

    def _separate(self) -> None:
        self._separated = True
        self._phase = "body"
        if self._body_has_text:
            self._gap = True
        self._ws = ""
        self._new_line()

    # -- delivery -----------------------------------------------------------------

    def _bullet_char(self, ch: str) -> None:
        if not self._bullet_has_text:
            if ch == "-" and not self._ws:
                self._dashes += ch
                return
            if ch in " \t" and self._dashes:
                self._ws += ch
                return
            if ch == "\n" and self._dashes == "---" and not self._separated:
                self._separate()
                return
            if self._dashes:  # it was text after all
                ws, self._ws = self._ws, ""
                self._bullet_text(self._dashes)
                self._ws = ws
        if ch == "\n":
            self._ws = ""
            self._new_line()
            return
        if ch in " \t":
            if self._bullet_has_text:
                self._ws += ch
            return
        self._bullet_text(ch)

    def _bullet_text(self, text: str) -> None:
        if not self._bullet_has_text:
            self._bullet_has_text = True
            if self._bullets_started:
                self._emit("bullets", "\n")
            self._bullets_started = True
        self._emit("bullets", self._ws + text)
        self._ws = ""

    def _body_char(self, ch: str) -> None:
        if ch in " \t\n":
            if (self._body_has_text and not self._gap) or self._ws:
                self._ws += ch
            return
        lead = "\n" if self._gap else ""
        self._gap = False
        self._body_has_text = True
        self._emit("body", lead + self._ws + ch)
        self._ws = ""

    def _emit(self, part: AnswerPart, text: str) -> None:
        if self._out and self._out[-1][0] == part:
            self._out[-1] = (part, self._out[-1][1] + text)
        else:
            self._out.append((part, text))
