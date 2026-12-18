import warnings

import numpy as np

from suflyor_engine.core.audio_math import rms_dbfs, to_mono_16k


def test_rms_full_scale_sine_is_about_minus_3():
    t = np.arange(16000) / 16000
    assert abs(rms_dbfs(np.sin(2 * np.pi * 440 * t).astype(np.float32)) - (-3.01)) < 0.1


def test_rms_silence_is_floor():
    assert rms_dbfs(np.zeros(100, np.float32)) == -120.0
    assert rms_dbfs(np.zeros(0, np.float32)) == -120.0


def test_to_mono_16k_from_48k_stereo():
    out = to_mono_16k(np.zeros((48000, 2), np.float32), 48000)
    assert out.dtype == np.int16 and out.ndim == 1 and abs(len(out) - 16000) <= 16


def test_to_mono_16k_from_44100_six_channels():
    out = to_mono_16k(np.full((44100, 6), 0.5, np.float32), 44100)
    assert abs(len(out) - 16000) <= 16 and abs(int(out[8000]) - 16384) < 200


def test_rms_nan_is_floor():
    assert rms_dbfs(np.full(100, np.nan, np.float32)) == -120.0


def test_to_mono_16k_nan_becomes_zero():
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        out = to_mono_16k(np.full(16000, np.nan, np.float32), 16000)
    assert out.dtype == np.int16 and not out.any()


def test_mono_16k_stream_chunked_length_matches_one_shot():
    from suflyor_engine.core.audio_math import Mono16kStream

    stream = Mono16kStream(48000, 2)
    total = 0
    for _ in range(10):
        out = stream.process(np.full((4800, 2), 0.25, np.float32))
        assert out.dtype == np.int16 and out.ndim == 1
        total += len(out)
    # soxr keeps ~20 ms of filter tail inside the stream until flushed
    assert 15500 <= total <= 16000
    total += len(stream.flush())
    assert abs(total - 16000) <= 32
