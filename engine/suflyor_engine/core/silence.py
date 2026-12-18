"""Silence watchdog: reports once per silent period, based on time since the last audible frame."""


class SilenceWatchdog:
    def __init__(self, threshold_db: float = -50.0, timeout_s: float = 10.0) -> None:
        self._threshold_db = threshold_db
        self._timeout_s = timeout_s
        self._last_sound = 0.0
        self._fired = False

    def feed(self, db: float, now: float) -> None:
        if db > self._threshold_db:
            self._last_sound = now
            self._fired = False

    def check(self, now: float) -> bool:
        """True exactly once when silence has lasted at least timeout_s."""
        if self._fired or now - self._last_sound < self._timeout_s:
            return False
        self._fired = True
        return True

    def reset(self, now: float) -> None:
        self._last_sound = now
        self._fired = False
