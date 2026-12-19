"""Streaming parser of the solution of a task on the screen. No external dependencies.

The solution should be: step lines ("- text"), "= result", a fenced code block if the
task is about code, a line "---", the spoken text, a line "@@ ...". The steps come first
because a result written before them is often wrong; `ResultFirst` turns them round. The
model may deviate, so this parser takes out what a voice answer does not have and leaves
the rest to AnswerParser, whose rules for steps, "---" and spoken text hold here too:
- A line that starts with "=" (but not "==" or "=>") before "---" is the result. Another
  one right after it adds a line to it.
- After a step such lines are the result or the formula of the step going on. This is
  known when the steps end: at code, "---", "@@", text or the end of the reply. If the
  last of these lines are answers to questions or options ("1 — B. goes"), all lines like
  that are the result, also those between the steps. Otherwise the last line is, if no
  step follows it: "= 2 · 10 · 5", "= 100", "= 10 m/s". The others go back to their step.
- Any other line that starts with "=" is a formula that goes on: among the steps it
  continues the last step on the same line, elsewhere it is text.
- A line "```", alone or with a language name (and its version or attributes), opens a
  block of code, anywhere. Inside it everything is code, until a line with nothing but as
  many backticks or more.
- A line starting with "@@" is the source line; it is never shown. Unlike in a voice
  answer, what follows it is still read.
- "---" is never shown when no spoken text has come yet, however often it is repeated.

What `feed` and `finish` deliver, however the text was cut into chunks (the pieces of
one part joined together are always the same):
- "result": without the mark, trimmed; several lines are joined by "\\n".
- "code": the code with its line breaks and indents, less the indent of the fence itself.
  No fences, no language, no blank lines at the start or end. Blocks are joined by a
  blank line. A block that was never closed keeps all that came.
- "bullets" and "body": as in AnswerParser.
- A marker that is unfinished when the answer ends ("=", "``", "@"...) is dropped.

Text is delivered as early as possible: only the start of a line that may still turn
into a marker or a fence is held back, "=" lines after a step and what follows them until
the steps end, and spaces and line breaks until text follows.
"""

from __future__ import annotations

import io
import re
from collections.abc import Iterable
from typing import Literal

from suflyor_engine.core.answer_format import AnswerOrigin, AnswerParser, read_sources
from suflyor_engine.core.screen_labels import looks_like_answer

ScreenPart = Literal["result", "bullets", "code", "body"]
ScreenPiece = tuple[ScreenPart, str]

_FENCE_START = re.compile(r"`{1,2}|(`{3,})([^`]*)")
_LANGUAGE = re.compile(r"[\w+#.:/-]*")
# With more words on the line only a known name is a language: "int x=5" is code.
_LANGUAGE_WITH_ATTRIBUTES = re.compile(
    r"""(?:bash|c|c\+\+|c\#|clojure|cpp|cs|csharp|css|dart|diff|dockerfile|elixir|erlang
    |f\#|fortran|fsharp|go|golang|graphql|groovy|haskell|html|java|javascript|js|json|jsx
    |julia|kotlin|lua|makefile|matlab|mysql|objective-c|ocaml|pascal|perl|php|plsql
    |postgresql|powershell|prolog|py|python|python2|python3|r|rb|ruby|rs|rust|scala|sh
    |shell|sql|swift|text|toml|ts|tsx|typescript|vb|xml|yaml|yml|zig)
    (?:\s+(?:v?\d+(?:\.\w+)*|[\w-]+=(?:"[^"]*"|'[^']*'|[^\s"']+)))+""",
    re.IGNORECASE | re.VERBOSE,
)


class ResultFirst:
    """Holds the steps back until the result is whole: on the card they stand below it,
    and what the user reads must not be pushed down. Code and text are not held: the
    steps then come after them, but never before the result."""

    def __init__(self) -> None:
        self._steps = ""
        self._open = False  # nothing is held back any more
        self._has_result = False

    def take(self, pieces: Iterable[ScreenPiece], settled: bool) -> list[ScreenPiece]:
        """`settled`: of the parser that gave the pieces, after it gave them."""
        out: list[ScreenPiece] = []
        for part, text in pieces:
            if part == "result":
                self._has_result = True
            elif self._has_result:
                out += self._release()
            if part == "bullets" and not self._open:
                self._steps += text
            else:
                out.append((part, text))
        return out + self._release() if settled else out

    def finish(self, whole: bool) -> list[ScreenPiece]:
        """Steps of a reply that was cut before its result are dropped."""
        return self._release() if whole or self._has_result else []

    def _release(self) -> list[ScreenPiece]:
        self._open = True
        steps, self._steps = self._steps, ""
        return [("bullets", steps)] if steps else []


class ScreenParser:
    def __init__(self) -> None:
        self._newlines = io.IncrementalNewlineDecoder(None, translate=True)
        self._rest = AnswerParser()  # steps, the separator and the spoken text
        self._line = ""  # start of the current line that is not yet understood
        # new: not yet understood; sources: the "@@" line, read when it ends;
        # formula: after a step, see _held; rest: the line belongs to AnswerParser;
        # code: a line of code being delivered
        self._kind: Literal["new", "sources", "result", "formula", "rest", "code"] = (
            "new"
        )
        # "=" lines after a step that may be the result, and the steps after them
        self._held: list[tuple[Literal["formula", "steps"], str]] = []
        self._ws = ""  # spaces (and in code line breaks) held until text follows
        self._result_started = False
        self._result_has_text = False  # the current result line has text
        self._text_since_mark = False  # a step or text came after the result or "---"
        self._fence = 0  # backticks of the open block, 0: not in a block
        self._indent = 0  # spaces before the fence that opened the block
        self._code_started = False
        self._block_has_text = False
        self._sources: list[AnswerOrigin] = []
        self._out: list[ScreenPiece] = []

    @property
    def settled(self) -> bool:
        """The result is whole, or there will be none."""
        return self._rest.separated or (self._result_started and self._text_since_mark)

    def feed(self, chunk: str) -> list[ScreenPiece]:
        self._out = []
        self._read(self._newlines.decode(chunk))
        return self._out

    def finish(
        self, whole: bool = True
    ) -> tuple[list[ScreenPiece], tuple[AnswerOrigin, ...]]:
        """Deliver what was held back and close the solution. Of one that was cut, not
        `whole`, nobody knows whether the last formula would have been the result."""
        self._out = []
        self._read(self._newlines.decode("", final=True))
        if self._kind in ("new", "sources") and not self._unfinished():
            self._char("\n")
        self._deliver(self._rest.finish()[0])
        if whole:
            self._end_steps()
        return self._out, tuple(self._sources)

    # -- characters ---------------------------------------------------------------

    def _read(self, text: str) -> None:
        for ch in text:
            self._char(ch)

    def _char(self, ch: str) -> None:
        if self._kind == "rest":
            self._pass(ch)
        elif self._kind == "result":
            self._result_char(ch)
        elif self._kind == "code":
            self._code_char(ch)
        elif self._kind == "formula":
            self._held[-1] = ("formula", self._held[-1][1] + ch)
        elif ch == "\n":
            self._end_held_line()
        else:
            self._line += ch
            if self._kind == "new":
                self._classify()
        if ch == "\n":
            self._line = ""
            self._kind = "new"

    def _classify(self) -> None:
        """Decide what the current line is from its start, or wait for more."""
        if self._fence:
            if not self._may_close():
                self._to_code()
            return
        s = self._line.lstrip()
        if not s or s in ("=", "@", "-", "--") or _FENCE_START.fullmatch(s):
            return
        if s.rstrip() == "---":
            return  # known at the end of the line
        if s.startswith("@@"):
            self._kind = "sources"
            self._end_steps()
        elif s[0] != "=":
            self._to_rest()
        elif (self._held and self._held[-1][0] == "formula") or (
            s[1] not in "=>" and self._rest.in_bullets and not self._result_started
        ):
            self._kind = "formula"
            self._held.append(("formula", s))
        elif s[1] not in "=>" and self._result_allowed():
            self._kind = "result"
            self._result_has_text = False
            self._text_since_mark = False
            self._ws = ""
            for c in s[1:]:
                self._result_char(c)
        else:
            if self._rest.continue_bullet():
                self._line = s
            self._to_rest()

    def _end_held_line(self) -> None:
        """A line ended while it was still not understood."""
        s = self._line.strip()
        fence = _FENCE_START.fullmatch(s)
        if self._fence:
            if self._may_close() and len(s) >= self._fence:
                self._fence = 0
                self._ws = ""
            else:
                self._to_code()
                self._code_char("\n")
        elif self._kind == "sources":
            for origin in read_sources(s[2:]):
                if origin not in self._sources:
                    self._sources.append(origin)
        elif fence and fence[1]:
            self._fence = len(fence[1])
            self._indent = len(self._line) - len(self._line.lstrip())
            self._block_has_text = False
            self._ws = ""
            info = fence[2].strip()
            if not (
                _LANGUAGE.fullmatch(info) or _LANGUAGE_WITH_ATTRIBUTES.fullmatch(info)
            ):
                for c in info + "\n":  # no language: code already
                    self._code_char(c)
        elif s == "=":
            pass  # a result with nothing in it
        elif s == "---" and self._rest.separated and not self._text_since_mark:
            pass  # the separator again, for example on both sides of the code
        else:
            self._to_rest()
            self._pass("\n")

    def _unfinished(self) -> bool:
        """The last line is a marker that did not come whole."""
        s = self._line.strip()
        if s and not s.strip("`"):
            return len(s) < (self._fence or 3)
        return s in ("=", "@", "-", "--")

    def _result_allowed(self) -> bool:
        if self._rest.separated:
            return False
        return not self._result_started or not self._text_since_mark

    def _may_close(self) -> bool:
        """The line so far may be the fence that closes the block. Deeper indented
        backticks are code, as in Markdown."""
        return bool(
            re.fullmatch(
                rf"[ \t]{{0,{self._indent}}} {{0,3}}(`*|`{{{self._fence},}}[ \t]*)",
                self._line,
            )
        )

    # -- "=" lines after a step ---------------------------------------------------

    def _end_steps(self) -> None:
        """No step follows any more: tell the result from the formulas."""
        held, self._held = self._held, []
        formulas = [i for i, (kind, _) in enumerate(held) if kind == "formula"]
        if not formulas:
            return
        last = formulas[-1]
        texts = {i: held[i][1].lstrip("=>").strip() for i in formulas}
        result = [i for i in formulas if looks_like_answer(texts[i])]
        if last not in result:
            result = [last] if last == len(held) - 1 else []
        for i, (kind, text) in enumerate(held):
            if i not in result:
                self._emit("bullets", " " + text.strip() if kind == "formula" else text)
        if result:
            self._result_started = True
            self._emit("result", "\n".join(texts[i] for i in result))

    # -- delivery -----------------------------------------------------------------

    def _to_rest(self) -> None:
        self._kind = "rest"
        self._pass(self._line)

    def _pass(self, text: str) -> None:
        separated = self._rest.separated
        pieces = self._rest.feed(text)
        if self._rest.separated and not separated:
            self._text_since_mark = False
            self._end_steps()
        self._deliver(pieces)

    def _deliver(self, pieces: list[tuple[Literal["bullets", "body"], str]]) -> None:
        for part, text in pieces:
            self._text_since_mark = True
            self._emit(part, text)

    def _result_char(self, ch: str) -> None:
        if ch in " \t\n":
            if self._result_has_text:
                self._ws += ch
            return
        if not self._result_has_text:
            self._result_has_text = True
            if self._result_started:
                self._emit("result", "\n")
            self._result_started = True
        self._emit("result", self._ws + ch)
        self._ws = ""

    def _to_code(self) -> None:
        """The line is code: take the indent of the fence off it."""
        self._kind = "code"
        spaces = len(self._line) - len(self._line.lstrip())
        for c in self._line[min(spaces, self._indent) :]:
            self._code_char(c)

    def _code_char(self, ch: str) -> None:
        if ch == "\n" and not self._block_has_text:
            self._ws = ""  # a blank line at the start
            return
        if ch in " \t\n":
            self._ws += ch
            return
        if not self._block_has_text:
            self._block_has_text = True
            if self._code_started:
                self._emit("code", "\n\n")
            self._code_started = True
        self._emit("code", self._ws + ch)
        self._ws = ""

    def _emit(self, part: ScreenPart, text: str) -> None:
        if self._held and part == "bullets":
            self._held.append(("steps", text))
            return
        self._end_steps()
        if self._out and self._out[-1][0] == part:
            self._out[-1] = (part, self._out[-1][1] + text)
        else:
            self._out.append((part, text))
