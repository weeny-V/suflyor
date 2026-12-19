"""A picture of a screen region, prepared for the model. Nothing is written to disk.

Pillow's Windows grab sets the per-monitor DPI awareness of its own thread (see
SetThreadDpiAwarenessContext in PIL/_imaging), so the box is in physical pixels of
the virtual screen even though the engine process itself is not DPI aware."""

from __future__ import annotations

import asyncio
import io
import logging
import math
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING

from suflyor_engine.core.llm_types import ImagePart
from suflyor_engine.core.profile import image_tokens
from suflyor_engine.core.screen_types import ScreenError, ScreenRect

if TYPE_CHECKING:  # loaded on first use: the engine must start fast
    from PIL import Image

log = logging.getLogger(__name__)

MAX_EDGE = 2576  # Claude's limit for the long side
MAX_TOKENS = 4784  # and for ceil(w/28) * ceil(h/28)
MAX_PNG_BYTES = 5 * 1024 * 1024
JPEG_QUALITY = 92
GRAB_TIMEOUT_S = 3.0
_PNG_LEVEL = 3  # compression of the full screen must not take long


def fit_size(width: int, height: int) -> tuple[int, int]:
    """The size to send: the picture shrunk, never enlarged, to fit both limits."""
    scale = min(1.0, MAX_EDGE / max(width, height))
    while True:
        new = (max(1, math.floor(width * scale)), max(1, math.floor(height * scale)))
        if max(new) <= MAX_EDGE and image_tokens(*new) <= MAX_TOKENS:
            return new
        scale *= 0.99


def _in_daemon_thread[T](func: Callable[[], T]) -> asyncio.Future[T]:
    """Like to_thread, but a call that hangs cannot hold up the exit of the engine."""
    loop = asyncio.get_running_loop()
    future: asyncio.Future[T] = loop.create_future()

    def deliver(value: T | None, error: BaseException | None) -> None:
        if future.done():  # nobody waits any more
            return
        if error is not None:
            future.set_exception(error)
        else:
            future.set_result(value)  # type: ignore[arg-type]

    def run() -> None:
        try:
            value, error = func(), None
        except BaseException as e:  # handed over to the waiting task
            value, error = None, e
        try:
            loop.call_soon_threadsafe(deliver, value, error)
        except RuntimeError:  # the loop is closed already
            pass

    threading.Thread(target=run, name="screen-grab", daemon=True).start()
    return future


def _default_take(rect: ScreenRect) -> Image.Image:
    from PIL import ImageGrab

    bbox = (rect.x, rect.y, rect.x + rect.width, rect.y + rect.height)
    return ImageGrab.grab(bbox, all_screens=True)


class PillowGrabber:
    def __init__(
        self,
        take: Callable[[ScreenRect], Image.Image] | None = None,
        timeout_s: float = GRAB_TIMEOUT_S,
    ) -> None:
        self._take = take or _default_take
        self._timeout_s = timeout_s

    async def grab(self, rect: ScreenRect) -> ImagePart:
        if rect.width <= 0 or rect.height <= 0:
            raise ScreenError("SCREEN_BAD_RECT")
        started = asyncio.get_running_loop().time()
        job = _in_daemon_thread(lambda: self._take_and_encode(rect))
        try:
            part = await asyncio.wait_for(job, self._timeout_s)
        except TimeoutError:
            log.warning("a screen grab did not finish in %.1f s", self._timeout_s)
            raise ScreenError("SCREEN_TIMEOUT") from None
        log.info(
            "screen grab %dx%d: %d bytes, %.0f ms",
            rect.width,
            rect.height,
            len(part.data),
            (asyncio.get_running_loop().time() - started) * 1000,
        )
        return part

    def _take_and_encode(self, rect: ScreenRect) -> ImagePart:
        from PIL import Image

        try:
            with self._take(rect) as taken:
                image = taken.convert("RGB")
            with image:
                # all pixels (0, 0, 0): protected content, or a screen that is off
                if image.getextrema() == ((0, 0), (0, 0), (0, 0)):
                    log.warning("the screen picture is entirely black")
                    raise ScreenError("SCREEN_BLACK")
                size = fit_size(*image.size)
                if size != image.size:
                    image = image.resize(size, Image.Resampling.LANCZOS)
                return _encode(image)
        except ScreenError:
            raise
        except Exception as e:  # OS, driver, memory or encoder: nothing of it is shown
            log.warning("cannot take a screen picture: %s", type(e).__name__)
            raise ScreenError("SCREEN_GRAB_FAILED") from None


def _encode(image: Image.Image) -> ImagePart:
    out = io.BytesIO()
    image.save(out, "PNG", compress_level=_PNG_LEVEL)
    if out.tell() <= MAX_PNG_BYTES:
        return ImagePart("image/png", out.getvalue())
    out = io.BytesIO()
    image.save(out, "JPEG", quality=JPEG_QUALITY)
    return ImagePart("image/jpeg", out.getvalue())
