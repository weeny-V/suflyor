import wave
from datetime import datetime

import numpy as np
import pytest

from suflyor_engine.core.recorder import RecordError, WavRecorder


def test_writes_16k_mono_wav(tmp_path):
    r = WavRecorder(tmp_path)
    p = r.start("ru-en", datetime(2026, 12, 18, 10, 0, 0))
    r.write(np.zeros(16000, np.int16))
    r.write_silence(0.5)
    res = r.stop()
    assert p.name == "2026-12-18_10-00-00_ru-en.wav" and abs(res.seconds - 1.5) < 0.01
    with wave.open(str(p)) as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (16000, 1, 2)


def test_label_is_sanitized_and_names_dont_collide(tmp_path):
    r = WavRecorder(tmp_path)
    now = datetime(2026, 12, 18, 10, 0, 0)
    a = r.start("укр/рус?", now)
    r.stop()
    b = r.start("укр/рус?", now)
    r.stop()
    assert a != b and all(ch.isascii() for ch in a.name)


def test_stop_without_start_raises(tmp_path):
    with pytest.raises(RecordError):
        WavRecorder(tmp_path).stop()
