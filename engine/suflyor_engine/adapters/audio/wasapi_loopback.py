"""WASAPI loopback capture of the default output device (what the other side of a call says)."""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import numpy as np

from suflyor_engine.adapters.audio.base import AudioChunk, DeviceLost, NoDevice
from suflyor_engine.adapters.audio.core_audio import default_render_name

log = logging.getLogger(__name__)

BLOCK_S = 0.1
# Until a switch is noticed the old device is captured, which is silence in the recording:
# the gap averages half this interval. One Core Audio call per poll, so 4 Hz costs nothing.
DEVICE_POLL_S = 0.25
LOOPBACK_SUFFIX = " [Loopback]"


def render_name_of(loopback_name: str) -> str:
    """PyAudioWPatch names a loopback device "<output device name> [Loopback]"."""
    return loopback_name.removesuffix(LOOPBACK_SUFFIX)


def _default_loopback(pyaudio: Any) -> dict[str, Any]:
    """Info of the loopback twin of the default output device, or NoDevice."""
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


def _import_pyaudio() -> Any:
    import pyaudiowpatch  # pyright: ignore[reportMissingImports]

    return pyaudiowpatch


class WasapiLoopbackSource:
    """Captures the default output device; DeviceLost when it changes or dies.

    Device changes are watched through Windows Core Audio, not PortAudio: while our
    stream is open PortAudio stays initialized and never re-scans devices.
    """

    def __init__(
        self,
        block_s: float = BLOCK_S,
        poll_s: float = DEVICE_POLL_S,
        *,
        pyaudio_module: Any = None,
        default_render_name: Callable[[], Awaitable[str | None]] = default_render_name,
    ) -> None:
        self._pyaudio = (
            pyaudio_module if pyaudio_module is not None else _import_pyaudio()
        )
        self._default_render_name = default_render_name
        # a fresh PyAudio here sees the current devices: no other instance is alive
        self._info = _default_loopback(
            self._pyaudio
        )  # raises NoDevice: the factory reports it
        self.device_name: str | None = str(self._info["name"])
        self._block_s = block_s
        self._poll_s = poll_s
        self._pa: Any = None
        self._stream: Any = None
        self._render_error_logged = False

    async def chunks(self) -> AsyncIterator[AudioChunk]:
        pyaudio = self._pyaudio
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

        try:
            watched = await self._watched_render_name()
            next_check = loop.time() + self._poll_s
            while True:
                try:
                    yield await asyncio.wait_for(
                        queue.get(), max(0.0, next_check - loop.time())
                    )
                except TimeoutError:
                    pass
                if loop.time() >= next_check:
                    next_check = loop.time() + self._poll_s
                    await self._check_device(watched)
        finally:
            await self.close()

    async def _current_render_name(self) -> tuple[bool, str | None]:
        """(known, name): known is False when Core Audio could not be asked."""
        try:
            return True, await self._default_render_name()
        except Exception:
            if not self._render_error_logged:
                self._render_error_logged = True
                log.warning("cannot read the default output device", exc_info=True)
            return False, None

    async def _watched_render_name(self) -> str:
        """The output device name that, once no longer the default, means DeviceLost."""
        captured = render_name_of(str(self._info["name"]))
        known, current = await self._current_render_name()
        if known and current is not None and current != captured:
            # a naming quirk or a switch in the last few ms: watch what Core Audio
            # reports now, so a mismatch can never turn into a restart loop
            log.warning(
                "default output is %r while capturing %r; watching %r",
                current,
                captured,
                current,
            )
            return current
        return captured

    async def _check_device(self, watched: str) -> None:
        stream = self._stream
        try:
            active = stream is not None and bool(stream.is_active())
        except OSError:
            active = False
        if not active:
            raise DeviceLost(f"capture stream of {watched} stopped")
        known, current = await self._current_render_name()
        if not known:
            return
        if current is None:
            raise DeviceLost("default output device disappeared")
        if current != watched:
            raise DeviceLost(f"default device changed to {current}")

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
