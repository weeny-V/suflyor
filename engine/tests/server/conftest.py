from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from websockets.asyncio.client import ClientConnection

from suflyor_engine.server.app import EngineServer

from .harness import Stt, free_port, make_server, open_client


@pytest.fixture
def stt(tmp_path: Path) -> Stt:
    s = Stt(tmp_path)
    # Pinned rather than relying on the default provider (Gladia), so these
    # tests keep exercising a non-default choice; tests may overwrite it.
    s.settings_path.write_text('{"stt_provider": "soniox"}', encoding="utf-8")
    return s


@pytest.fixture
async def server(tmp_path: Path, stt: Stt) -> AsyncIterator[EngineServer]:
    srv = make_server(tmp_path, stt, check_timeout_s=0.5)
    ready = asyncio.Event()
    srv.port = free_port()
    task = asyncio.create_task(srv.serve(srv.port, on_listening=ready.set))
    await asyncio.wait_for(ready.wait(), 5)
    yield srv
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


@pytest.fixture
async def client(server: EngineServer) -> AsyncIterator[ClientConnection]:
    async with await open_client(server) as c:
        yield c
