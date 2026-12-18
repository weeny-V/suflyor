"""Pure audio helpers: level measurement and conversion to the engine's wire format."""

import numpy as np
import soxr

FLOOR_DBFS = -120.0
TARGET_RATE = 16000


def rms_dbfs(samples: np.ndarray) -> float:
    """RMS level in dBFS for float samples in [-1, 1], floored at FLOOR_DBFS."""
    if samples.size == 0:
        return FLOOR_DBFS
    rms = float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))
    if not np.isfinite(rms) or rms <= 0.0:
        return FLOOR_DBFS
    return max(20.0 * float(np.log10(rms)), FLOOR_DBFS)


def to_mono_16k(samples: np.ndarray, rate: int) -> np.ndarray:
    """Average channels of a (n, channels) float32 block, resample to 16 kHz, return int16 1-D."""
    mono = samples.mean(axis=1) if samples.ndim == 2 else samples
    resampled = soxr.resample(mono.astype(np.float32), rate, TARGET_RATE)
    clean = np.nan_to_num(resampled, nan=0.0, posinf=1.0, neginf=-1.0)
    clipped = np.clip(np.round(clean * 32767.0), -32768, 32767)
    return clipped.astype(np.int16)
