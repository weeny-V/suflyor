"""Assembles provider updates into utterances of one source."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from suflyor_engine.core.stt_types import Source, SttEndpoint, SttUpdate


@dataclass(frozen=True)
class Utterance:
    source: Source
    id: int
    text: str
    lang: str | None
    start_ms: int
    end_ms: int


class TranscriptAssembler:
    """Joins final text until an endpoint. Times are taken as given (the caller offsets them).

    Updates carry only an end time, so `start_ms` is the end time of the first update of the
    utterance that had text: the end of its first recognized words.
    """

    def __init__(self, source: Source) -> None:
        self._source: Source = source
        self._next_id = 1
        self._last_end_ms = 0  # end of the previous utterance
        self._reset()

    def _reset(self) -> None:
        self._final = ""
        self._pending = ""
        self._chars: Counter[str] = Counter()  # final non-space characters per language
        self._start_ms: int | None = None
        self._end_ms: int | None = None
        self._shown = ""  # last partial text handed out

    def feed(self, ev: SttUpdate | SttEndpoint) -> tuple[str | None, Utterance | None]:
        """Returns (new partial text or None, finished utterance or None)."""
        if isinstance(ev, SttEndpoint):
            shown = self._shown
            done = self._finish(self._final)
            if done is None and shown:
                return "", None  # clear a partial that never became an utterance
            return None, done
        self._final += ev.final
        self._pending = ev.pending
        if ev.lang is not None:
            n = sum(1 for c in ev.final if not c.isspace())
            if n:
                self._chars[ev.lang] += n
        if ev.end_ms is not None and (ev.final + ev.pending).strip():
            if self._start_ms is None:
                self._start_ms = ev.end_ms
            self._end_ms = max(ev.end_ms, self._end_ms or ev.end_ms)
        text = (self._final + self._pending).strip()
        if text == self._shown:
            return None, None
        self._shown = text
        return text, None

    def flush(self) -> Utterance | None:
        """Finish the open utterance now, keeping its non-final tail (stream stopped or lost)."""
        return self._finish(self._final + self._pending)

    def _finish(self, raw: str) -> Utterance | None:
        text = raw.strip()
        chars, start, end = self._chars, self._start_ms, self._end_ms
        self._reset()
        if not text:
            return None
        end = end if end is not None else self._last_end_ms
        start = min(start if start is not None else end, end)
        u = Utterance(
            source=self._source,
            id=self._next_id,
            text=text,
            lang=chars.most_common(1)[0][0] if chars else None,
            start_ms=start,
            end_ms=end,
        )
        self._next_id += 1
        self._last_end_ms = end
        return u
