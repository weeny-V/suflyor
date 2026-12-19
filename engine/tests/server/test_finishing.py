"""Work that outlives whoever asked for it."""

from __future__ import annotations

import asyncio
import gc
import threading

import pytest

from suflyor_engine.server.finishing import Finishing

from .harness import wait_for


async def test_a_write_keeps_its_lock_when_who_asked_is_gone():
    work = Finishing()
    lock = asyncio.Lock()
    started, may_end = threading.Event(), threading.Event()
    written: list[str] = []

    def write(what: str) -> None:
        if what == "first":
            started.set()
            may_end.wait(20)
        written.append(what)

    async def change(what: str) -> None:
        async with lock:
            await asyncio.to_thread(write, what)

    first = asyncio.create_task(work.run(change("first")))
    await wait_for(started.is_set)
    first.cancel()
    await asyncio.gather(first, return_exceptions=True)
    assert first.cancelled()
    second = asyncio.create_task(work.run(change("second")))
    await asyncio.sleep(0.05)
    assert written == []
    may_end.set()
    await second
    assert written == ["first", "second"]


async def test_the_caller_gets_the_result_or_the_error():
    work = Finishing()

    async def double(x: int) -> int:
        return x * 2

    async def fail() -> None:
        raise ValueError("no")

    assert await work.run(double(2)) == 4
    with pytest.raises(ValueError, match="no"):
        await work.run(fail())


async def test_closing_waits_for_the_work_but_not_for_ever():
    work = Finishing()
    done: list[str] = []

    async def soon() -> None:
        await asyncio.sleep(0.02)
        done.append("soon")

    work.start(soon())
    never = work.start(asyncio.Event().wait())
    async with asyncio.timeout(2):
        await work.aclose(0.2)
        await work.aclose(0.2)
    assert done == ["soon"]
    assert never.cancelled()


async def test_a_failure_nobody_waits_for_is_logged_without_its_text(caplog):
    """The text of a file error has the path, and that the name of the user."""
    work = Finishing()
    may_fail = asyncio.Event()

    async def fail() -> None:
        await may_fail.wait()
        raise PermissionError(
            13, "Permission denied", "C:/Users/Somebody/settings.json"
        )

    caller = asyncio.create_task(work.run(fail()))
    await asyncio.sleep(0)
    caller.cancel()
    await asyncio.gather(caller, return_exceptions=True)
    may_fail.set()
    await work.aclose(1)
    gc.collect()  # asyncio tells of a lost error when its task goes
    assert "PermissionError" in caplog.text
    assert "Somebody" not in caplog.text
