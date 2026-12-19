"""How the answer path reports failures: codes for the user, crashes for the log."""

from __future__ import annotations

import logging
import traceback

from suflyor_engine.core.llm_types import LlmErrorKind

log = logging.getLogger(__name__)

ERROR_CODES: dict[LlmErrorKind, str] = {
    "no_key": "LLM_NO_KEY",
    "bad_key": "LLM_BAD_KEY",
    "no_balance": "LLM_NO_BALANCE",
    "rate_limit": "LLM_RATE_LIMIT",
    "network": "LLM_NETWORK",
    "overloaded": "LLM_OVERLOADED",
    "refused": "LLM_REFUSED",
    "bad_model": "LLM_BAD_MODEL",
    "rejected": "LLM_REJECTED",
    "failed": "LLM_FAILED",
}


def log_crash(what: str, e: BaseException) -> None:
    """Log an unexpected exception. Its message may quote speech, an answer or the
    profile, so only its type and place are logged (that is why not log.exception)."""
    where = "".join(traceback.format_tb(e.__traceback__))
    log.error("%s: unexpected %s at\n%s", what, type(e).__name__, where)


def drop_frames(e: BaseException | None) -> None:
    """Forget where the exception, and those it came from, have been. Their frames hold
    what was sent, and often the exception itself: the picture of a screen would stay
    until the garbage collector finds it."""
    seen: set[int] = set()  # a chain made by hand may go round
    while e is not None and id(e) not in seen:
        seen.add(id(e))
        e.__traceback__ = None
        e = e.__context__
