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

    `start_ms` is the earliest provider start time of the utterance's text. Without one it
    falls back to the end time of the first update that had text: the end of its first words.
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
        self._start_ms: int | None = None  # fallback: end of the first text
        self._given_start_ms: int | None = None  # from the provider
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
        has_text = bool((ev.final + ev.pending).strip())
        if ev.start_ms is not None and has_text:
            given = self._given_start_ms
            self._given_start_ms = (
                ev.start_ms if given is None else min(given, ev.start_ms)
            )
        if ev.end_ms is not None and has_text:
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
        chars, end = self._chars, self._end_ms
        start = self._given_start_ms
        if start is None:
            start = self._start_ms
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
