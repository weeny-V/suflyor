"""Gladia real-time speech recognition (init over HTTP, audio over WebSocket), plus key check.

The API key goes only in the `x-gladia-key` header of the init request. The WebSocket URL
returned by init carries a session token and is treated as a secret too. Neither is logged
or put in an exception: errors from websockets/httpx are re-raised as `SttError` with our
own text. Transcript text is never logged either.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator, Sequence
from typing import Any

import httpx
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import (
    ConnectionClosed,
    ConnectionClosedOK,
    InvalidStatus,
    WebSocketException,
)

from suflyor_engine.core.stt_types import SttEndpoint, SttError, SttErrorKind, SttUpdate

log = logging.getLogger(__name__)
# Pinned to WARNING so nothing websockets logs at a lower level (handshake URL with the
# session token) can reach the log.
_ws_log = logging.getLogger(__name__ + ".ws")
_ws_log.setLevel(logging.WARNING)

GLADIA_API = "https://api.gladia.io/v2"
DEFAULT_LANGUAGES = ("ru", "uk", "en")


def gladia_init_body(languages: Sequence[str] = DEFAULT_LANGUAGES) -> dict[str, Any]:
    """The init request body, built per call; code switching only makes sense for 2+."""
    return {
        "encoding": "wav/pcm",
        "bit_depth": 16,
        "sample_rate": 16000,
        "channels": 1,
        "language_config": {
            "languages": list(languages),
            "code_switching": len(languages) > 1,
        },
        "endpointing": 0.5,
        "messages_config": {"receive_partial_transcripts": True},
    }


HTTP_TIMEOUT_S = 10.0
OPEN_TIMEOUT_S = 10.0
CLOSE_TIMEOUT_S = 1.0


def _kind_for_status(status: int) -> SttErrorKind:
    if status in (401, 403):
        return "bad_key"
    if status == 402:
        return "no_balance"
    if status == 429:
        return "rate_limit"
    if status >= 500:
        return "network"
    return "failed"


def _reject_non_ascii(key: str) -> None:
    """A non-ASCII key cannot go in a header and can never be valid. Checked before any
    I/O, so no library exception (which would carry the key) is ever raised for it."""
    if not key.isascii():
        raise SttError("bad_key", "key rejected: not ASCII")


def _events_from_message(msg: dict[str, Any]) -> list[SttUpdate | SttEndpoint]:
    if msg.get("type") != "transcript":
        return []
    data = msg.get("data")
    utterance = data.get("utterance") if isinstance(data, dict) else None
    if not isinstance(data, dict) or not isinstance(utterance, dict):
        return []
    text = str(utterance.get("text", ""))
    lang = utterance.get("language")
    start = utterance.get("start")
    end = utterance.get("end")
    start_ms = round(start * 1000) if isinstance(start, int | float) else None
    end_ms = round(end * 1000) if isinstance(end, int | float) else None
    lang = lang if isinstance(lang, str) and lang else None
    if data.get("is_final"):
        return [
            SttUpdate(
                final=text, pending="", lang=lang, end_ms=end_ms, start_ms=start_ms
            ),
            SttEndpoint(),
        ]
    return [
        SttUpdate(final="", pending=text, lang=lang, end_ms=None, start_ms=start_ms)
    ]


class GladiaStream:
    def __init__(self, ws: ClientConnection) -> None:
        self._ws = ws
        self._closed = False

    async def send(self, pcm: bytes) -> None:
        try:
            await self._ws.send(pcm)
        except ConnectionClosed as exc:
            raise SttError("network", f"send failed: {type(exc).__name__}") from None

    async def events(self) -> AsyncIterator[SttUpdate | SttEndpoint]:
        while True:
            try:
                raw = await self._ws.recv()
            except ConnectionClosedOK:
                return
            except ConnectionClosed as exc:
                raise SttError(
                    "network", f"connection closed: {type(exc).__name__}"
                ) from None
            try:
                msg = json.loads(raw)
            except ValueError:
                log.warning("gladia: non-JSON message ignored")
                continue
            if not isinstance(msg, dict):
                continue
            kind = msg.get("type")
            if kind == "error":
                raise SttError("failed", "gladia reported an error")
            if kind == "end_session":
                return
            for ev in _events_from_message(msg):
                yield ev

    async def finish(self) -> None:
        try:
            await self._ws.send(json.dumps({"type": "stop_recording"}))
        except ConnectionClosed as exc:
            raise SttError("network", f"finish failed: {type(exc).__name__}") from None

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        await self._ws.close()


async def _init_session(
    key: str,
    api: str,
    transport: httpx.AsyncBaseTransport | None,
    languages: Sequence[str] = DEFAULT_LANGUAGES,
) -> str:
    """POST /live and return the WebSocket URL (a secret: never log it)."""
    try:
        async with httpx.AsyncClient(
            timeout=HTTP_TIMEOUT_S, transport=transport
        ) as client:
            resp = await client.post(
                f"{api}/live",
                headers={"x-gladia-key": key},
                json=gladia_init_body(languages),
            )
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise SttError("network", f"init failed: {type(exc).__name__}") from None
    if not resp.is_success:
        raise SttError(
            _kind_for_status(resp.status_code), f"init: HTTP {resp.status_code}"
        )
    try:
        body = resp.json()
    except ValueError:
        raise SttError("failed", "init: response is not JSON") from None
    url = body.get("url") if isinstance(body, dict) else None
    if not isinstance(url, str) or not url:
        raise SttError("failed", "init: response has no url")
    log.info("gladia: session created")
    return url


async def connect_gladia(
    key: str,
    *,
    languages: Sequence[str] = DEFAULT_LANGUAGES,
    api: str = GLADIA_API,
    transport: httpx.AsyncBaseTransport | None = None,
) -> GladiaStream:
    """Create a session and open its socket. Raises SttError; no secret appears in it."""
    _reject_non_ascii(key)
    url = await _init_session(key, api, transport, languages)
    try:
        ws = await connect(
            url,
            open_timeout=OPEN_TIMEOUT_S,
            close_timeout=CLOSE_TIMEOUT_S,
            max_size=None,
            logger=_ws_log,
        )
    except InvalidStatus as exc:
        status = exc.response.status_code
        raise SttError(
            _kind_for_status(status), f"handshake rejected: HTTP {status}"
        ) from None
    except (OSError, TimeoutError) as exc:
        raise SttError("network", f"cannot connect: {type(exc).__name__}") from None
    except WebSocketException as exc:
        raise SttError("network", f"cannot connect: {type(exc).__name__}") from None
    except ValueError as exc:  # e.g. a malformed URL; its text may echo the URL
        raise SttError("failed", f"bad session url: {type(exc).__name__}") from None
    log.info("gladia: connected")
    return GladiaStream(ws)


async def check_gladia_key(
    key: str,
    *,
    api: str = GLADIA_API,
    transport: httpx.AsyncBaseTransport | None = None,
) -> None:
    """Return normally if init accepts the key (socket is not opened); raise SttError."""
    _reject_non_ascii(key)
    await _init_session(key, api, transport)
