"""One connected client: its queue of events and the sending of them.

A window that hangs stops reading, and then a send never ends by itself. It also holds
the connection's lock, so the library can neither ping such a client nor close it. The
only way out is `drop`: without it the queue would grow and the exit would wait.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable

from websockets.asyncio.server import ServerConnection
from websockets.exceptions import ConnectionClosed

log = logging.getLogger(__name__)

# For one event. A client that reads needs milliseconds even for the biggest ones.
SEND_TIMEOUT_S = 5.0
_POLL_S = 0.01


class Client:
    def __init__(self, ws: ServerConnection, send_timeout_s: float) -> None:
        self._ws = ws
        self._send_timeout_s = send_timeout_s
        self._queue: asyncio.Queue[str] = asyncio.Queue()

    def put(self, data: str) -> None:
        self._queue.put_nowait(data)

    async def send_loop(self) -> None:
        """Until the connection is closed, by the client or by `drop`."""
        try:
            while True:
                data = await self._queue.get()
                async with asyncio.timeout(self._send_timeout_s):
                    await self._ws.send(data)
                self._queue.task_done()
        except ConnectionClosed:
            pass
        except TimeoutError:
            waiting = self._queue.qsize()
            log.warning("a client takes no events, dropped (%d waiting)", waiting)
            self.drop()

    async def sent(self) -> None:
        """Wait until the system has taken every event. With something left in the
        buffer of the connection its closing could get stuck like a send."""
        await self._queue.join()
        while self._ws.transport.get_write_buffer_size():  # noqa: ASYNC110 - there is no event for it
            await asyncio.sleep(_POLL_S)

    def drop(self) -> None:
        """Close at once, without telling the client."""
        self._ws.transport.abort()


async def flush(clients: Iterable[Client], timeout_s: float) -> None:
    """The last events before the exit. Whoever does not take them in time is dropped."""
    waits = {asyncio.create_task(client.sent()): client for client in clients}
    if not waits:
        return
    _, late = await asyncio.wait(waits, timeout=timeout_s)
    for wait in late:
        wait.cancel()
        waits[wait].drop()
    if late:
        log.warning("%d clients did not take the last events in time", len(late))
