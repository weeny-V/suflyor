"""What the two measuring scripts share: prices, the key, the gate before any request.

Run them from engine/: `uv run python -m scripts.eval_detector`. They use the engine's
own prompts, detector and client, so that what is measured is what runs.
"""

from __future__ import annotations

import asyncio
import math
import statistics
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from suflyor_engine.adapters.storage.keys import KeyringKeyStore
from suflyor_engine.core.llm_types import DEFAULT_MODELS, LlmError, LlmModel, LlmUsage

# The one place with prices. Update both the numbers and the date together.
PRICES_DATE = "2026-12-19"


@dataclass(frozen=True)
class Price:
    """US dollars per million tokens. `long_factor`: how many times dearer a request
    is whose prompt (new, cache-read and cache-written tokens together) is over
    LONG_REQUEST_TOKENS."""

    input: float
    cache_write: float  # 5-minute cache
    cache_read: float
    output: float
    long_factor: int = 1


PRICES: dict[str, Price] = {
    "claude-sonnet-5-5": Price(input=2.0, cache_write=2.5, cache_read=0.1, output=10.0),
    "claude-haiku-5-5": Price(
        input=0.1, cache_write=0.125, cache_read=0.01, output=0.5, long_factor=5
    ),
    "claude-opus-5-5": Price(input=4.0, cache_write=5.0, cache_read=0.2, output=20.0),
}

LONG_REQUEST_TOKENS = 100_000

# The newer tokenizer may count more tokens than the engine's own estimate
# (estimate_tokens). The scripts' estimates and worst cases are multiplied by this;
# the engine's estimate stays as it is.
TOKEN_MARGIN = 1.3


def margined(tokens: int) -> int:
    return math.ceil(tokens * TOKEN_MARGIN)


def price_for(model_id: str) -> Price:
    try:
        return PRICES[model_id]
    except KeyError:
        raise ValueError(f"no price for {model_id}: add it to PRICES") from None


def cost_usd(
    model_id: str,
    usage: LlmUsage | None = None,
    *,
    input: int = 0,
    cache_read: int = 0,
    cache_write: int = 0,
    output: int = 0,
) -> float:
    """Price of one request, from its usage figures (or the same four numbers)."""
    if usage is not None:
        input, cache_read = usage.input, usage.cache_read
        cache_write, output = usage.cache_write, usage.output
    p = price_for(model_id)
    usd = (
        input * p.input
        + cache_read * p.cache_read
        + cache_write * p.cache_write
        + output * p.output
    ) / 1_000_000
    if input + cache_read + cache_write > LONG_REQUEST_TOKENS:
        usd *= p.long_factor
    return usd


@dataclass(frozen=True)
class Estimate:
    """`typical`: what the run should cost. `at_most`: every request as dear as it can
    be (no cache hits, the engine's own limit on the reply). The run stops at the
    limit long before it could cost `at_most`."""

    typical: float
    at_most: float


class Budget:
    """Money the run may still spend. A request is reserved at its worst case before
    it is sent and settled at its real cost after, so that requests running at the
    same time cannot pass the limit together."""

    def __init__(self, limit: float) -> None:
        self.limit = limit
        self.spent = 0.0
        self.reserved = 0.0
        self.refused = 0

    def reserve(self, worst: float) -> bool:
        if self.spent + self.reserved + worst > self.limit + 1e-12:
            self.refused += 1
            return False
        self.reserved += worst
        return True

    def settle(self, reserved: float, actual: float) -> None:
        self.reserved = max(0.0, self.reserved - reserved)
        self.spent += actual


# Errors that mean the provider did not start the request: nothing is billed. For any
# other outcome (a timeout, a reset, an unexpected error, a cancel) the provider may
# have billed the cache write and the thinking, so the worst case is counted.
UNBILLED_KINDS = frozenset(
    {
        "no_key",
        "bad_key",
        "no_balance",
        "rate_limit",
        "overloaded",
        "bad_model",
        "rejected",
    }
)


def maybe_billed(error: BaseException) -> bool:
    return not (isinstance(error, LlmError) and error.kind in UNBILLED_KINDS)


class Streak:
    """Stops a run after rejected requests in a row (the same request would be
    rejected again and again) or after failures of any kind in a row, at the user's
    cost."""

    REJECTED_LIMIT = 3
    FAILED_LIMIT = 4

    def __init__(self) -> None:
        self.rejected = 0
        self.failed = 0

    def note(self, kind: str | None) -> str | None:
        """Record the result of a request (None: success); why to stop, if so."""
        if kind is None:
            self.rejected = self.failed = 0
            return None
        self.failed += 1
        self.rejected = self.rejected + 1 if kind == "rejected" else 0
        if self.rejected >= self.REJECTED_LIMIT:
            return f"{self.REJECTED_LIMIT} requests in a row were rejected"
        if self.failed >= self.FAILED_LIMIT:
            return f"{self.FAILED_LIMIT} requests in a row failed"
        return None


def find_model(model_id: str) -> LlmModel | None:
    return next((m for m in DEFAULT_MODELS if m.id == model_id), None)


def known_models() -> str:
    return ", ".join(m.id for m in DEFAULT_MODELS)


def read_anthropic_key() -> str | None:
    """From Credential Manager. Called only after --yes."""
    return KeyringKeyStore().get("anthropic")


async def get_key(read_key: Callable[[], str | None]) -> str | None:
    return await asyncio.to_thread(read_key)


def announce(estimate: Estimate, what: str, yes: bool, max_usd: float) -> None:
    print(
        f"Estimated price: typically about ${estimate.typical:.2f}, at most "
        f"${estimate.at_most:.2f} for {what} (prices of {PRICES_DATE}; token "
        f'estimates carry a margin of {TOKEN_MARGIN}; "at most" has no cache hits '
        "and the engine's own limit on every reply)."
    )
    print(
        f"Limit --max-usd ${max_usd:g}: before each request the run stops if the "
        "money spent plus its worst case would pass the limit. The worst case is an "
        "estimate: if a request's real usage is above it, the limit can be passed by "
        "that difference, by one request at most."
    )
    if not yes:
        print(
            "Nothing was sent, and the key was not read. Add --yes to run it for real."
        )


def median(values: Sequence[float]) -> float:
    return statistics.median(values)


def percent(part: int, whole: int) -> str:
    return f"{part} of {whole} ({100 * part / whole:.1f}%)" if whole else "0 of 0 (n/a)"
