"""Clients that do not take their events."""

from __future__ import annotations

import asyncio
import contextlib
import socket
import time

from suflyor_engine.server.app import EngineServer

from .harness import (
    TOKEN,
    frozen_client,
    make_backlog,
    make_server,
    next_event,
    open_client,
    running,
    serving,
    snapshot,
    wait_for,
)


async def fill(server: EngineServer, count: int) -> None:
    async with await open_client(server) as c:
        await make_backlog(c, count)


async def read_to_the_end(sock: socket.socket) -> None:
    loop = asyncio.get_running_loop()
    with contextlib.suppress(ConnectionError):
        while await loop.sock_recv(sock, 1 << 20):
            pass


async def test_client_that_stopped_reading_is_dropped(tmp_path, stt, caplog):
    """Its events must not pile up in memory. The others notice nothing."""
    srv = make_server(tmp_path, stt, send_timeout_s=1.0)
    async with running(srv), await open_client(srv) as healthy:
        async with frozen_client(srv.port, TOKEN) as frozen:
            await make_backlog(healthy, 40)
            await wait_for(lambda: "dropped" in caplog.text, 5)
            await asyncio.wait_for(read_to_the_end(frozen), 3)
            await healthy.send('{"type":"ping"}')
            await next_event(healthy, "pong")


async def test_exit_does_not_wait_for_a_client_with_a_backlog(tmp_path, stt):
    srv = make_server(tmp_path, stt)
    task = await serving(srv)
    try:
        async with frozen_client(srv.port, TOKEN), await open_client(srv) as healthy:
            await fill(srv, 40)
            await healthy.send('{"type":"settings.set","overlay_size":"large"}')
            await next_event(healthy, "settings.state", overlay_size="large")
            started = time.monotonic()
            await srv.shutdown()
            task.cancel()
            await asyncio.wait({task}, timeout=10)
            assert time.monotonic() - started < 1.0
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_slow_client_gets_everything(tmp_path, stt):
    """The limit is for one event, not for a client that is behind but reads."""
    srv = make_server(tmp_path, stt, send_timeout_s=1.0)
    async with running(srv), await open_client(srv) as slow:
        await snapshot(slow)
        filling = asyncio.create_task(fill(srv, 60))
        names: set[str] = set()
        async with asyncio.timeout(20):
            while len(names) < 60:
                event = await next_event(slow, "profiles.state")
                names = {p["name"] for p in event["items"]}
                await asyncio.sleep(0.02)
        await filling
