"""Files that another program holds for a moment: an antivirus, an indexer, an editor.

It blocks for up to 0.65 s, so call it only where files may be read and written: in a
thread, never in the event loop."""

from __future__ import annotations

import time
from collections.abc import Callable

LOCK_RETRIES_S = (0.05, 0.1, 0.2, 0.3)


def retry_locked[T](action: Callable[[], T]) -> T:
    """Only a refused access is tried again: a missing file does not appear by itself."""
    for delay in LOCK_RETRIES_S:
        try:
            return action()
        except PermissionError:
            time.sleep(delay)
    return action()
