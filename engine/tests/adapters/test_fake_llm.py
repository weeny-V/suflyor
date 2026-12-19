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


async def test_empty_key_is_rejected_like_in_the_real_client():
    fake = FakeLlm(answers=[["a"]], verdicts=[{"a": 1}])
    attempts = [
        anext(fake.answer("", MODEL, PROMPT)),
        fake.classify("", MODEL, "s", "u", {}),
        fake.warm_up("", MODEL, PROMPT),
        fake.list_models(""),
        fake.check_key(""),
    ]
    for attempt in attempts:
        with pytest.raises(LlmError) as info:
            await attempt
        assert info.value.kind == "no_key"
    assert fake.calls == []  # nothing was sent
    assert len(fake.answers) == len(fake.verdicts) == 1  # and no script was used up


async def test_verdict_that_never_comes_times_out():
    pauses: list[float] = []

    async def sleep(seconds: float) -> None:
        pauses.append(seconds)

    fake = FakeLlm(verdicts=[[asyncio.Event()]], sleep=sleep)
    with pytest.raises(LlmError) as info:
        async with asyncio.timeout(5):
            await fake.classify("key", MODEL, "s", "u", {}, timeout_s=2.5)
    assert info.value.kind == "network"
    assert pauses == [2.5]
    assert fake.calls[0].state == "failed"


async def test_verdict_slower_than_the_limit_times_out():
    pauses: list[float] = []

    async def sleep(seconds: float) -> None:
        pauses.append(seconds)

    fake = FakeLlm(verdicts=[[2.0, {"a": 1}], [2.0, 1.0, {"a": 1}]], sleep=sleep)
    assert await fake.classify("key", MODEL, "s", "u", {}) == {"a": 1}
    with pytest.raises(LlmError) as info:
        await fake.classify("key", MODEL, "s", "u", {})
    assert info.value.kind == "network"
    assert pauses == [2.0, 2.0, 0.5]


async def test_verdict_released_in_time_is_returned():
    release = asyncio.Event()
    fake = FakeLlm(verdicts=[[release, {"a": 1}]])
    verdict = asyncio.create_task(fake.classify("key", MODEL, "s", "u", {}, 30))
    await asyncio.sleep(0)
    release.set()
    assert await verdict == {"a": 1}


async def test_preload_is_counted_and_can_fail():
    fake = FakeLlm()
    await fake.preload()
    assert fake.preloads == 1 and fake.calls == []
    fake.errors["preload"] = ImportError("x")
    with pytest.raises(ImportError):
        await fake.preload()
