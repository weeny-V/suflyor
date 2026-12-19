"""What the two measuring scripts share: prices, the key, the gate before any request.

Run them from engine/: `uv run python -m scripts.eval_detector`. They use the engine's
own prompts, detector and client, so that what is measured is what runs.
"""

from __future__ import annotations

import asyncio
import statistics
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from suflyor_engine.adapters.storage.keys import KeyringKeyStore
from suflyor_engine.core.llm_types import DEFAULT_MODELS, LlmModel, LlmUsage

# The one place with prices. Update both the numbers and the date together.
PRICES_DATE = "2026-12-19"


@dataclass(frozen=True)
class Price:
    """US dollars per million tokens."""

    input: float
    cache_write: float  # 5-minute cache
    cache_read: float
    output: float


PRICES: dict[str, Price] = {
    "claude-sonnet-5-5": Price(input=2.0, cache_write=2.5, cache_read=0.1, output=10.0),
    "claude-haiku-5-5": Price(
        input=0.1, cache_write=0.125, cache_read=0.01, output=0.5
    ),
    "claude-opus-5-5": Price(input=4.0, cache_write=5.0, cache_read=0.2, output=20.0),
}

# A request longer than this costs five times as much. The plan's wording does not say
# whether that holds for every model, so it is assumed for all: an estimate may only
# err upwards.
LONG_REQUEST_TOKENS = 100_000
LONG_REQUEST_FACTOR = 5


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
        usd *= LONG_REQUEST_FACTOR
    return usd


def find_model(model_id: str) -> LlmModel | None:
    return next((m for m in DEFAULT_MODELS if m.id == model_id), None)


def known_models() -> str:
    return ", ".join(m.id for m in DEFAULT_MODELS)


def read_anthropic_key() -> str | None:
    """From Credential Manager. Called only after --yes."""
    return KeyringKeyStore().get("anthropic")


async def get_key(read_key: Callable[[], str | None]) -> str | None:
    return await asyncio.to_thread(read_key)


def announce(usd: float, what: str, yes: bool) -> None:
    print(
        f"Estimated price: about ${usd:.2f} for {what} "
        f"(prices of {PRICES_DATE}; a request over {LONG_REQUEST_TOKENS:,} tokens "
        f"is counted {LONG_REQUEST_FACTOR} times dearer)."
    )
    if not yes:
        print(
            "Nothing was sent, and the key was not read. Add --yes to run it for real."
        )


def median(values: Sequence[float]) -> float:
    return statistics.median(values)


def percent(part: int, whole: int) -> str:
    return f"{part} of {whole} ({100 * part / whole:.1f}%)" if whole else "0 of 0 (n/a)"
