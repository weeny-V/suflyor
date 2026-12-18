"""WASAPI loopback capture of the default output device (what the other side of a call says)."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import AsyncIterator
from typing import Any

import numpy as np

from suflyor_engine.adapters.audio.base import AudioChunk, DeviceLost, NoDevice

BLOCK_S = 0.1
DEVICE_POLL_S = 2.0


def _default_loopback() -> dict[str, Any]:
    """Info of the loopback twin of the default output device, or NoDevice."""
    import pyaudiowpatch as pyaudio  # pyright: ignore[reportMissingImports]

    try:
        pa = pyaudio.PyAudio()
    except OSError as e:
        raise NoDevice(str(e)) from e
    try:
        return dict(pa.get_default_wasapi_loopback())
    except (OSError, LookupError) as e:
        raise NoDevice(str(e)) from e
    finally:
        pa.terminate()


class WasapiLoopbackSource:
    def __init__(self, block_s: float = BLOCK_S, poll_s: float = DEVICE_POLL_S) -> None:
        self._info = _default_loopback()  # raises NoDevice: the factory reports it
        self.device_name: str | None = str(self._info["name"])
        self._block_s = block_s
        self._poll_s = poll_s
        self._pa: Any = None
        self._stream: Any = None

    async def chunks(self) -> AsyncIterator[AudioChunk]:
        import pyaudiowpatch as pyaudio  # pyright: ignore[reportMissingImports]

        info = self._info
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[AudioChunk] = asyncio.Queue()
        channels = int(info["maxInputChannels"])
        rate = int(info["defaultSampleRate"])

        def on_audio(data: bytes, frames: int, t: Any, status: int) -> tuple[None, int]:
            block = np.frombuffer(data, dtype=np.float32).reshape(-1, channels).copy()
            loop.call_soon_threadsafe(queue.put_nowait, AudioChunk(block, rate))
            return None, pyaudio.paContinue

        try:
            self._pa = pyaudio.PyAudio()
            self._stream = self._pa.open(
                format=pyaudio.paFloat32,
                channels=channels,
                rate=rate,
                input=True,
                input_device_index=int(info["index"]),
                frames_per_buffer=max(1, int(rate * self._block_s)),
                stream_callback=on_audio,
            )
        except OSError as e:
            await self.close()
            raise NoDevice(str(e)) from e

        next_check = loop.time() + self._poll_s
        try:
            while True:
                try:
                    yield await asyncio.wait_for(
                        queue.get(), max(0.0, next_check - loop.time())
                    )
                except TimeoutError:
                    pass
                if loop.time() >= next_check:
                    next_check = loop.time() + self._poll_s
                    try:
                        current = await asyncio.to_thread(_default_loopback)
                    except NoDevice as e:
                        raise DeviceLost("default output device disappeared") from e
                    if current["name"] != info["name"]:
                        raise DeviceLost(f"default device changed to {current['name']}")
        finally:
            await self.close()

    async def close(self) -> None:
        stream, pa = self._stream, self._pa
        self._stream = self._pa = None
        if stream is not None:
            try:
                await asyncio.to_thread(stream.close)
            except OSError:
                pass
        if pa is not None:
            await asyncio.to_thread(pa.terminate)


async def _main(seconds: float) -> None:
    from suflyor_engine.core.audio_math import rms_dbfs

    source = WasapiLoopbackSource()
    latest: list[float | None] = [None]

    async def consume() -> None:
        async for chunk in source.chunks():
            latest[0] = rms_dbfs(chunk.samples)

    task = asyncio.create_task(consume())
    loop = asyncio.get_running_loop()
    end = loop.time() + seconds
    shown: str | None = None
    try:
        while loop.time() < end:
            await asyncio.sleep(0.2)
            if task.done():
                task.result()
            if source.device_name != shown:
                shown = source.device_name
                print(f"device: {shown}")
            db, latest[0] = latest[0], None
            print(f"{db:7.1f} dBFS" if db is not None else "   (no frames)")
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await source.close()


if __name__ == "__main__":
    asyncio.run(_main(float(sys.argv[1]) if len(sys.argv) > 1 else 3600.0))
