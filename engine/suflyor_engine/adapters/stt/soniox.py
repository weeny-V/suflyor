"""Soniox real-time speech recognition over WebSocket, plus the API key check.

The key is sent only in the `Authorization` header. It is never logged and never put in
an exception: errors from websockets/httpx are re-raised as `SttError` with our own text.
Transcript text is never logged either.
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
# websockets logs the handshake request headers (the Bearer key) at DEBUG, so its own
# logger is pinned to WARNING: nothing it logs at a lower level can leak the key.
_ws_log = logging.getLogger(__name__ + ".ws")
_ws_log.setLevel(logging.WARNING)

SONIOX_WS_URL = "wss://stt-rt.soniox.com/transcribe-websocket"
SONIOX_API = "https://api.soniox.com/v1"
DEFAULT_LANGUAGES = ("ru", "uk", "en")


def soniox_config(languages: Sequence[str] = DEFAULT_LANGUAGES) -> dict[str, Any]:
    """The first frame of a stream, built per call."""
    return {
        "model": "stt-rt-v6",
        "audio_format": "pcm_s16le",
        "sample_rate": 16000,
        "num_channels": 1,
        "language_hints": list(languages),
        "enable_language_identification": True,
        "enable_endpoint_detection": True,
        "max_endpoint_delay_ms": 1000,
    }


OPEN_TIMEOUT_S = 10.0
CLOSE_TIMEOUT_S = 1.0
HTTP_TIMEOUT_S = 10.0
END_TOKEN = "<end>"
# Manual-finalization marker; carries no text for us.
FIN_TOKEN = "<fin>"

_ERROR_KINDS: dict[str, SttErrorKind] = {
    "unauthenticated": "bad_key",
    "permission_denied": "bad_key",
    "organization_balance_exhausted": "no_balance",
    "limit_exceeded": "rate_limit",
    "max_concurrent_connections_reached": "rate_limit",
    "request_timeout": "network",
    "max_duration_reached": "network",
    "service_unavailable": "network",
}


def _kind_for_error_type(error_type: str) -> SttErrorKind:
    if error_type.endswith("_monthly_budget_exhausted"):
        return "no_balance"
    return _ERROR_KINDS.get(error_type, "failed")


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


def _kind_for_error(error_type: str, error_code: object) -> SttErrorKind:
    """A known `error_type` decides; for an unknown one the HTTP-like `error_code` does,
    so a dead key or an empty balance is not retried forever."""
    kind = _kind_for_error_type(error_type)
    if kind != "failed":
        return kind
    if isinstance(error_code, str) and error_code.isdigit():
        error_code = int(error_code)
    if isinstance(error_code, int) and not isinstance(error_code, bool):
        return _kind_for_status(error_code)
    return "failed"


def _reject_non_ascii(key: str) -> None:
    """A non-ASCII key cannot go in a header and can never be valid. Checked before any
    I/O, so no library exception (which would carry the key) is ever raised for it."""
    if not key.isascii():
        raise SttError("bad_key", "key rejected: not ASCII")


def _updates_from_tokens(tokens: list[dict[str, Any]]) -> list[SttUpdate | SttEndpoint]:
    """Split one response at `<end>` markers into updates and endpoints.

    Non-final tokens are the whole current pending tail (Soniox resends them each time).
    `lang` is the language of the last token that has one: after a mid-phrase switch it is
    the language being spoken now. `start_ms` is the start of the earliest final token,
    else of the earliest pending one; `end_ms` the end of the last final token.
    """
    groups: list[list[dict[str, Any]]] = [[]]
    for token in tokens:
        text = token.get("text", "")
        if text == END_TOKEN:
            groups.append([])
        elif text != FIN_TOKEN:
            groups[-1].append(token)

    out: list[SttUpdate | SttEndpoint] = []
    for i, group in enumerate(groups):
        if group:
            finals = [t for t in group if t.get("is_final")]
            pendings = [t for t in group if not t.get("is_final")]
            first = (finals or pendings)[0]
            langs = [t["language"] for t in group if t.get("language")]
            out.append(
                SttUpdate(
                    final="".join(t.get("text", "") for t in finals),
                    pending="".join(t.get("text", "") for t in pendings),
                    lang=langs[-1] if langs else None,
                    end_ms=finals[-1].get("end_ms") if finals else None,
                    start_ms=first.get("start_ms"),
                )
            )
        if i < len(groups) - 1:
            out.append(SttEndpoint())
    return out


class SonioxStream:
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
                log.warning("soniox: non-JSON message ignored")
                continue
            if not isinstance(msg, dict):
                continue
            if "error_code" in msg or "error_type" in msg:
                error_type = str(msg.get("error_type", ""))
                raise SttError(
                    _kind_for_error(error_type, msg.get("error_code")),
                    f"soniox error {msg.get('error_code')} {error_type}",
                )
            for ev in _updates_from_tokens(msg.get("tokens") or []):
                yield ev
            if msg.get("finished"):
                return

    async def finish(self) -> None:
        try:
            await self._ws.send("")
        except ConnectionClosed as exc:
            raise SttError("network", f"finish failed: {type(exc).__name__}") from None

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        await self._ws.close()


async def connect_soniox(
    key: str,
    *,
    languages: Sequence[str] = DEFAULT_LANGUAGES,
    url: str = SONIOX_WS_URL,
) -> SonioxStream:
    """Open a stream and send the config. Raises SttError; the key never appears in it."""
    _reject_non_ascii(key)
    try:
        ws = await connect(
            url,
            additional_headers={"Authorization": f"Bearer {key}"},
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
    except WebSocketException as exc:  # other handshake errors; text kept ours
        raise SttError("network", f"cannot connect: {type(exc).__name__}") from None
    try:
        await ws.send(json.dumps(soniox_config(languages)))
    except BaseException:
        await ws.close()
        raise
    log.info("soniox: connected")
    return SonioxStream(ws)


async def check_soniox_key(
    key: str,
    *,
    base: str = SONIOX_API,
    transport: httpx.AsyncBaseTransport | None = None,
) -> None:
    """Return normally if the key is accepted; raise SttError otherwise."""
    _reject_non_ascii(key)
    try:
        async with httpx.AsyncClient(
            timeout=HTTP_TIMEOUT_S, transport=transport
        ) as client:
            resp = await client.get(
                f"{base}/models", headers={"Authorization": f"Bearer {key}"}
            )
    except httpx.HTTPError as exc:
        raise SttError("network", f"key check failed: {type(exc).__name__}") from None
    if resp.is_success:
        return
    raise SttError(
        _kind_for_status(resp.status_code), f"key check: HTTP {resp.status_code}"
    )
