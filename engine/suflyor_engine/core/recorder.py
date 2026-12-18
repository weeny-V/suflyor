"""WAV recorder for test fragments: writes 16 kHz mono int16 files into a directory."""

from __future__ import annotations

import re
import wave
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

RATE = 16000
_UNSAFE = re.compile(r"[^A-Za-z0-9_-]+")


class RecordError(Exception):
    """Raised when a recording cannot be started, written or finished."""


@dataclass(frozen=True)
class RecordResult:
    path: Path
    seconds: float


class WavRecorder:
    def __init__(self, directory: Path) -> None:
        self._directory = directory
        self._wave: wave.Wave_write | None = None
        self._path: Path | None = None
        self._frames = 0

    @property
    def recording(self) -> bool:
        return self._wave is not None

    @property
    def seconds(self) -> float:
        return self._frames / RATE

    def start(self, label: str | None, now: datetime) -> Path:
        if self._wave is not None:
            raise RecordError("recording already in progress")
        try:
            self._directory.mkdir(parents=True, exist_ok=True)
            path = self._unique_path(label, now)
            # held open across write() calls; closed in stop()
            wf: wave.Wave_write = wave.open(str(path), "wb")  # noqa: SIM115
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(RATE)
        except OSError as e:
            raise RecordError(f"cannot start recording: {e}") from e
        self._wave = wf
        self._path = path
        self._frames = 0
        return path

    def write(self, pcm16k: np.ndarray) -> None:
        wf = self._require_open()
        data = np.ascontiguousarray(pcm16k, dtype="<i2")
        try:
            wf.writeframes(data.tobytes())
        except OSError as e:
            raise RecordError(f"cannot write recording: {e}") from e
        self._frames += len(data)

    def write_silence(self, seconds: float) -> None:
        self.write(np.zeros(round(seconds * RATE), np.int16))

    def stop(self) -> RecordResult:
        wf = self._require_open()
        assert self._path is not None
        path = self._path
        self._wave = None
        self._path = None
        try:
            wf.close()
        except OSError as e:
            raise RecordError(f"cannot finish recording: {e}") from e
        return RecordResult(path=path, seconds=self.seconds)

    def _require_open(self) -> wave.Wave_write:
        if self._wave is None:
            raise RecordError("no recording in progress")
        return self._wave

    def _unique_path(self, label: str | None, now: datetime) -> Path:
        base = now.strftime("%Y-%m-%d_%H-%M-%S")
        if label:
            safe = _UNSAFE.sub("_", label).strip("_")
            if safe:
                base = f"{base}_{safe}"
        path = self._directory / f"{base}.wav"
        n = 2
        while path.exists():
            path = self._directory / f"{base}_{n}.wav"
            n += 1
        return path
