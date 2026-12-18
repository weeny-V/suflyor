"""WasapiLoopbackSource against a fake pyaudiowpatch and a fake Core Audio default device."""

import asyncio
from collections.abc import Callable
from typing import Any

import numpy as np
import pytest

from suflyor_engine.adapters.audio.base import AudioChunk, DeviceLost, NoDevice
from suflyor_engine.adapters.audio.wasapi_loopback import (
    WasapiLoopbackSource,
    render_name_of,
)

SPEAKERS = "Динамики (Realtek(R) Audio)"
HEADPHONES = "Наушники (Bluetooth)"
POLL_S = 0.01


class FakeStream:
    def __init__(self, callback: Callable[..., Any]) -> None:
        self.callback = callback
        self.active = True
        self.closed = False

    def is_active(self) -> bool:
        return self.active

    def close(self) -> None:
        self.closed = True

    def push(self, frames: int = 480, channels: int = 2) -> None:
        data = np.full((frames, channels), 0.1, np.float32).tobytes()
        self.callback(data, frames, None, 0)


class FakePyAudio:
    def __init__(self, module: "FakePyAudioModule") -> None:
        self._module = module

    def get_default_wasapi_loopback(self) -> dict[str, Any]:
        if self._module.loopback is None:
            raise LookupError("no loopback device")
        return dict(self._module.loopback)

    def open(self, **kwargs: Any) -> FakeStream:
        stream = FakeStream(kwargs["stream_callback"])
        self._module.streams.append(stream)
        return stream

    def terminate(self) -> None:
        self._module.terminated += 1


class FakePyAudioModule:
    """Just enough of pyaudiowpatch for the adapter."""

    paFloat32 = 1
    paContinue = 0

    def __init__(self, render_name: str | None = SPEAKERS) -> None:
        self.loopback: dict[str, Any] | None = (
            None
            if render_name is None
            else {
                "name": f"{render_name} [Loopback]",
                "index": 7,
                "maxInputChannels": 2,
                "defaultSampleRate": 48000.0,
            }
        )
        self.streams: list[FakeStream] = []
        self.terminated = 0

    def PyAudio(self) -> FakePyAudio:  # mirrors the real module
        return FakePyAudio(self)


class FakeDefaultRender:
    """Scriptable `default_render_name` provider: what Core Audio reports now."""

    def __init__(self, name: str | None = SPEAKERS) -> None:
        self.name = name
        self.error: Exception | None = None
        self.calls = 0

    async def __call__(self) -> str | None:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.name


def make_source(
    pa: FakePyAudioModule, render: FakeDefaultRender
) -> WasapiLoopbackSource:
    return WasapiLoopbackSource(
        poll_s=POLL_S, pyaudio_module=pa, default_render_name=render
    )


async def until(cond: Callable[[], bool], timeout: float = 2.0) -> None:  # noqa: ASYNC109 - test helper, the value feeds wait_for
    async def loop() -> None:
        while not cond():  # noqa: ASYNC110 - polls a plain callable, there is no event to await
            await asyncio.sleep(0.001)

    await asyncio.wait_for(loop(), timeout)


def consume(source: WasapiLoopbackSource, got: list[AudioChunk]) -> asyncio.Task[None]:
    async def run() -> None:
        async for chunk in source.chunks():
            got.append(chunk)

    return asyncio.create_task(run())


def test_render_name_of_strips_loopback_suffix() -> None:
    assert render_name_of(f"{SPEAKERS} [Loopback]") == SPEAKERS
    assert render_name_of(SPEAKERS) == SPEAKERS


def test_constructor_reports_no_device() -> None:
    with pytest.raises(NoDevice):
        make_source(FakePyAudioModule(render_name=None), FakeDefaultRender())


async def test_default_output_change_raises_device_lost() -> None:
    pa, render = FakePyAudioModule(), FakeDefaultRender()
    source = make_source(pa, render)
    task = consume(source, [])
    await until(lambda: render.calls >= 2)  # watching, nothing changed yet
    assert not task.done()
    render.name = HEADPHONES
    with pytest.raises(DeviceLost, match="Наушники"):
        await asyncio.wait_for(task, 2)
    assert pa.streams[0].closed
    assert pa.terminated >= 1


async def test_default_output_gone_raises_device_lost() -> None:
    pa, render = FakePyAudioModule(), FakeDefaultRender()
    task = consume(make_source(pa, render), [])
    await until(lambda: render.calls >= 1)
    render.name = None
    with pytest.raises(DeviceLost):
        await asyncio.wait_for(task, 2)


async def test_inactive_stream_raises_device_lost() -> None:
    pa, render = FakePyAudioModule(), FakeDefaultRender()
    task = consume(make_source(pa, render), [])
    await until(lambda: bool(pa.streams))
    pa.streams[0].active = False  # PortAudio stopped it: the device was invalidated
    with pytest.raises(DeviceLost):
        await asyncio.wait_for(task, 2)


async def test_unchanged_device_keeps_streaming() -> None:
    pa, render = FakePyAudioModule(), FakeDefaultRender()
    source = make_source(pa, render)
    got: list[AudioChunk] = []
    task = consume(source, got)
    await until(lambda: bool(pa.streams))
    for _ in range(5):
        pa.streams[0].push()
        await asyncio.sleep(POLL_S * 2)
    await until(lambda: len(got) == 5)
    assert render.calls >= 5  # polled across several intervals
    assert not task.done()
    assert got[0].rate == 48000 and got[0].samples.shape == (480, 2)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert pa.streams[0].closed


async def test_core_audio_failure_keeps_streaming() -> None:
    pa, render = FakePyAudioModule(), FakeDefaultRender()
    render.error = OSError("COM is unhappy")
    task = consume(make_source(pa, render), [])
    await until(lambda: render.calls >= 3)
    assert not task.done()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def test_name_mismatch_at_start_watches_start_time_device() -> None:
    """A naming quirk between PortAudio and Core Audio must not cause a restart loop."""
    pa, render = FakePyAudioModule(), FakeDefaultRender("Speakers (other spelling)")
    task = consume(make_source(pa, render), [])
    await until(lambda: render.calls >= 3)
    assert not task.done()
    render.name = HEADPHONES  # a real change from there is still caught
    with pytest.raises(DeviceLost):
        await asyncio.wait_for(task, 2)
