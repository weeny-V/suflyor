from __future__ import annotations

import asyncio

import pytest

from suflyor_engine.adapters.llm.fake import FakeLlm
from suflyor_engine.core.llm_types import (
    DEFAULT_MODELS,
    LlmClient,
    LlmError,
    LlmUsage,
    Prompt,
)

MODEL = DEFAULT_MODELS[0]
PROMPT = Prompt("system", (), "question")


async def test_answer_plays_script_with_pauses_and_ends_with_usage():
    pauses: list[float] = []

    async def sleep(seconds: float) -> None:
        pauses.append(seconds)

    fake = FakeLlm(answers=[[0.5, "a", 0.1, "b"]], sleep=sleep)
    client: LlmClient = fake
    pieces = [p async for p in client.answer("key", MODEL, PROMPT)]
    assert pieces[:2] == ["a", "b"]
    assert isinstance(pieces[2], LlmUsage)
    assert pauses == [0.5, 0.1]
    (call,) = fake.calls
    assert (call.method, call.key, call.model, call.prompt) == (
        "answer",
        "key",
        MODEL,
        PROMPT,
    )
    assert call.state == "done"


async def test_closed_answer_is_seen_in_calls():
    fake = FakeLlm(answers=[["a", asyncio.Event(), "b"]])
    answer = fake.answer("key", MODEL, PROMPT)
    assert await anext(answer) == "a"
    assert fake.calls[0].state == "running"
    await answer.aclose()
    assert fake.calls[0].state == "cancelled"


async def test_verdicts_and_errors_come_in_order():
    fake = FakeLlm(verdicts=[{"kind": "skip"}, LlmError("network")])
    assert await fake.classify("key", MODEL, "s", "u", {}) == {"kind": "skip"}
    with pytest.raises(LlmError):
        await fake.classify("key", MODEL, "s", "u", {})
    assert [c.state for c in fake.calls] == ["done", "failed"]
