"""The screen is never read here: pictures come in through the `take` input."""

from __future__ import annotations

import asyncio
import io
import math
import os
import threading

import pytest
from PIL import Image

from suflyor_engine.adapters.screen.fake import FakeGrabber
from suflyor_engine.adapters.screen.grab import (
    MAX_EDGE,
    MAX_PNG_BYTES,
    MAX_TOKENS,
    PillowGrabber,
    fit_size,
)
from suflyor_engine.core.llm_types import ImagePart
from suflyor_engine.core.screen_types import ScreenError, ScreenRect

RECT = ScreenRect(10, 20, 64, 48)
# Claude takes 10 MB of base64 per image: 7.5 MB of raw bytes
MAX_RAW_BYTES = 7_500_000


def tokens(w: int, h: int) -> int:
    return math.ceil(w / 28) * math.ceil(h / 28)


def colorful(size: tuple[int, int]) -> Image.Image:
    img = Image.new("RGB", size)
    img.putdata(
        [
            (x * 7 % 256, y * 13 % 256, (x + y) % 256)
            for y in range(size[1])
            for x in range(size[0])
        ]
    )
    return img


@pytest.mark.parametrize("size", [(1920, 1080), (1000, 1000), (1, 1)])
def test_fit_size_keeps_a_fitting_picture(size: tuple[int, int]) -> None:
    assert fit_size(*size) == size


@pytest.mark.parametrize(
    "size", [(3840, 2160), (5120, 1440), (2000, 2576), (9000, 9000)]
)
def test_fit_size_obeys_both_limits(size: tuple[int, int]) -> None:
    w, h = fit_size(*size)
    assert max(w, h) <= MAX_EDGE
    assert tokens(w, h) <= MAX_TOKENS
    assert abs(w / h - size[0] / size[1]) / (size[0] / size[1]) < 0.01


async def test_small_region_is_png_pixel_for_pixel() -> None:
    source = colorful((64, 48))
    seen: list[ScreenRect] = []

    def take(rect: ScreenRect) -> Image.Image:
        seen.append(rect)
        return source.copy()

    part = await PillowGrabber(take).grab(RECT)
    assert part.media_type == "image/png"
    with Image.open(io.BytesIO(part.data)) as out:
        assert out.size == (64, 48)
        assert out.convert("RGB").tobytes() == source.tobytes()
    assert seen == [RECT]


async def test_big_picture_is_shrunk_to_the_limits() -> None:
    part = await PillowGrabber(
        lambda r: Image.new("RGB", (3840, 2160), (9, 9, 9))
    ).grab(ScreenRect(0, 0, 3840, 2160))
    with Image.open(io.BytesIO(part.data)) as out:
        assert out.size == fit_size(3840, 2160)


async def test_heavy_picture_becomes_jpeg() -> None:
    noise = Image.frombytes("RGB", (2000, 1500), os.urandom(2000 * 1500 * 3))
    part = await PillowGrabber(lambda r: noise).grab(ScreenRect(0, 0, 2000, 1500))
    assert part.media_type == "image/jpeg"
    assert len(part.data) <= MAX_RAW_BYTES
    with Image.open(io.BytesIO(part.data)) as out:
        assert out.format == "JPEG"


async def test_negative_coordinates_reach_the_grabber() -> None:
    seen: list[ScreenRect] = []

    def take(rect: ScreenRect) -> Image.Image:
        seen.append(rect)
        return colorful((rect.width, rect.height))

    rect = ScreenRect(-1920, -300, 40, 30)
    await PillowGrabber(take).grab(rect)
    assert seen == [rect]


@pytest.mark.parametrize("rect", [ScreenRect(0, 0, 0, 10), ScreenRect(0, 0, 10, -1)])
async def test_empty_rect_is_an_error(rect: ScreenRect) -> None:
    with pytest.raises(ScreenError):
        await PillowGrabber(lambda r: colorful((4, 4))).grab(rect)


async def test_os_error_becomes_screen_error() -> None:
    def take(rect: ScreenRect) -> Image.Image:
        raise OSError("screen grab failed C:\\Users\\someone\\secret.png")

    with pytest.raises(ScreenError) as info:
        await PillowGrabber(take).grab(RECT)
    assert "someone" not in str(info.value)
    assert "secret" not in str(info.value)
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__


async def test_slow_grab_becomes_screen_error() -> None:
    release = threading.Event()

    def take(rect: ScreenRect) -> Image.Image:
        release.wait(5)
        return colorful((4, 4))

    try:
        loop = asyncio.get_running_loop()
        started = loop.time()
        with pytest.raises(ScreenError) as info:
            await PillowGrabber(take, timeout_s=0.05).grab(RECT)
        assert loop.time() - started < 1
        assert "\\" not in str(info.value)
    finally:
        release.set()


async def test_hung_grab_does_not_hold_the_exit() -> None:
    """The grab thread is a daemon: the interpreter does not wait for it."""
    release = threading.Event()

    def take(rect: ScreenRect) -> Image.Image:
        release.wait(5)
        return colorful((4, 4))

    try:
        with pytest.raises(ScreenError):
            await PillowGrabber(take, timeout_s=0.05).grab(RECT)
        grab_threads = [t for t in threading.enumerate() if t.name == "screen-grab"]
        assert grab_threads
        assert all(t.daemon for t in grab_threads)
    finally:
        release.set()


async def test_black_frame_is_an_error() -> None:
    with pytest.raises(ScreenError):
        await PillowGrabber(lambda r: Image.new("RGB", (64, 48), (0, 0, 0))).grab(RECT)


async def test_nearly_black_frame_is_a_picture() -> None:
    img = Image.new("RGB", (64, 48), (0, 0, 0))
    img.putpixel((3, 3), (0, 0, 1))
    part = await PillowGrabber(lambda r: img).grab(RECT)
    assert part.media_type == "image/png"


async def test_fake_grabber_records_and_fails_on_demand() -> None:
    ok = FakeGrabber(ImagePart("image/png", b"x"))
    assert (await ok.grab(RECT)).data == b"x"
    assert ok.rects == [RECT]
    with pytest.raises(ScreenError):
        await FakeGrabber(ScreenError("SCREEN_BLACK")).grab(RECT)


async def test_worst_case_noise_at_the_largest_size_fits_claudes_limit() -> None:
    # the largest size fit_size allows, incompressible: JPEG q92 stays near 3.6 MB,
    # so no second, lower-quality step is needed
    w, h = fit_size(9000, 9000)
    noise = Image.frombytes("RGB", (w, h), os.urandom(w * h * 3))
    part = await PillowGrabber(lambda r: noise).grab(ScreenRect(0, 0, 9000, 9000))
    assert len(part.data) <= MAX_RAW_BYTES


async def test_failure_after_the_grab_becomes_screen_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def save(self: Image.Image, *args: object, **kwargs: object) -> None:
        raise OSError("cannot write C:\\Users\\someone\\secret.png")

    monkeypatch.setattr(Image.Image, "save", save)
    with pytest.raises(ScreenError) as info:
        await PillowGrabber(lambda r: colorful((64, 48))).grab(RECT)
    assert "someone" not in str(info.value)
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__


async def test_resize_failure_becomes_screen_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def resize(self: Image.Image, *args: object, **kwargs: object) -> Image.Image:
        raise MemoryError("out of memory at C:\\secret")

    monkeypatch.setattr(Image.Image, "resize", resize)
    with pytest.raises(ScreenError) as info:
        await PillowGrabber(lambda r: Image.new("RGB", (3840, 2160), (9, 9, 9))).grab(
            ScreenRect(0, 0, 3840, 2160)
        )
    assert "secret" not in str(info.value)
