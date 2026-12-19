"""The answer service of a test, closed and checked for leftovers at its end."""

import asyncio
import gc
from collections.abc import AsyncIterator, Callable, Iterable, Sequence
from typing import Any

import pytest
from answer_rig import (
    ANSWER,
    KEY,
    Clock,
    MakeRig,
    Rig,
    settle,
    verdict,
)

from suflyor_engine.adapters.llm.fake import AnswerStep, FakeLlm, VerdictStep


@pytest.fixture
async def make() -> AsyncIterator[MakeRig]:
    """Builds rigs; afterwards closes them and checks that nothing was left behind."""
    rigs: list[Rig] = []
    problems: list[dict[str, Any]] = []
    loop = asyncio.get_running_loop()
    loop.set_exception_handler(lambda _loop, context: problems.append(context))
    before = asyncio.all_tasks()

    def build(
        answers: Iterable[Sequence[AnswerStep]] = (),
        verdicts: Iterable[VerdictStep | Sequence[VerdictStep]] = (),
        *,
        key: str | None = KEY,
        llm: Callable[..., FakeLlm] = FakeLlm,
    ) -> Rig:
        clock = Clock()
        fake = llm(
            answers,
            verdicts,
            default_answer=(ANSWER,),
            default_verdict=verdict(),
            sleep=clock.sleep,
        )
        rig = Rig(fake, clock, key)
        rigs.append(rig)
        return rig

    yield build

    for rig in rigs:
        await rig.svc.aclose()
    await settle()
    assert asyncio.all_tasks() - before - {asyncio.current_task()} == set()
    assert [c for r in rigs for c in r.llm.calls if c.state == "running"] == []
    gc.collect()
    await settle()
    loop.set_exception_handler(None)
    assert problems == []
