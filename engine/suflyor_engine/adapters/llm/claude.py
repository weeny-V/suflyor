"""Claude through the official SDK.

`import anthropic` takes seconds, so the SDK is imported on first use (or by `preload`)
in a worker thread and must never be imported at the top of a module.

The key, prompts and replies are never logged and never put in an exception: SDK errors
(whose text can quote the request) are re-raised as `LlmError` with our own text.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import traceback
from collections.abc import AsyncGenerator, Callable, Iterator
from contextlib import AsyncExitStack, contextmanager
from dataclasses import replace
from functools import cache
from typing import TYPE_CHECKING, Any

from suflyor_engine.core.llm_types import (
    DEFAULT_MODELS,
    ContentPart,
    LlmError,
    LlmErrorKind,
    LlmModel,
    LlmUsage,
    Prompt,
    TextPart,
)

if TYPE_CHECKING:
    import httpx2
    from anthropic import APIStatusError, AsyncAnthropic
    from anthropic.lib.streaming import BetaAsyncMessageStream
    from anthropic.types import ModelInfo

log = logging.getLogger(__name__)

# Passed explicitly, so that ANTHROPIC_BASE_URL cannot send the key elsewhere.
API_URL = "https://api.anthropic.com"

CONNECT_TIMEOUT_S = 3.0
FIRST_CHUNK_TIMEOUT_S = 12.0
NEXT_CHUNK_TIMEOUT_S = 10.0
REQUEST_TIMEOUT_S = 15.0
# A thorough answer. Thinking sends no text and for long stretches nothing but pings,
# which the SDK swallows. So silence is measured by the HTTP library, where every byte
# counts, and our own deadline only limits the wait for words, the first or the next.
THOROUGH_WORDS_TIMEOUT_S = 120.0
THOROUGH_SILENCE_TIMEOUT_S = 45.0
# The import takes about 4 s, and several times that on a cold disk.
SDK_TIMEOUT_S = 30.0
# How long to wait for the end of the HTTP body once the answer is complete.
BODY_END_TIMEOUT_S = 0.5
# Questions come a minute or two apart; a new connection costs each of them a TCP and
# TLS setup. The library's own limit is 5 s.
KEEPALIVE_EXPIRY_S = 300.0

ANSWER_MAX_TOKENS = 2048
THOROUGH_MAX_TOKENS = 16000  # includes the thinking
CLASSIFY_MAX_TOKENS = 1024

# If one of these models declines, the server continues with another one in the same
# stream. Other models reject the field.
FALLBACK_MODELS = frozenset({"claude-sonnet-5-5", "claude-opus-5-5"})
FALLBACK_BETA = "server-side-fallback-2026-07-01"

_CACHED = {"cache_control": {"type": "ephemeral"}}
# The API rejects empty text, and a warm-up has no question yet. Never answered.
_WARM_UP_TEXT = "warm-up"


# --- requests -------------------------------------------------------------


def _content_block(part: ContentPart) -> dict[str, Any]:
    if isinstance(part, TextPart):
        return {"type": "text", "text": part.text}
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": part.media_type,
            "data": base64.b64encode(part.data).decode("ascii"),
        },
    }


def _prompt_fields(prompt: Prompt) -> dict[str, Any]:
    """`system` and `messages`, with the cache mark on the last part that repeats."""
    content = [_content_block(part) for part in prompt.stable]
    system: str | list[dict[str, Any]] = prompt.system
    if content:
        content[-1] |= _CACHED
    else:
        system = [{"type": "text", "text": prompt.system, **_CACHED}]
    content += [_content_block(image) for image in prompt.images]
    content.append({"type": "text", "text": prompt.volatile})
    return {"system": system, "messages": [{"role": "user", "content": content}]}


def _model_fields(
    model: LlmModel, output_format: dict[str, Any] | None = None
) -> dict[str, Any]:
    """The model and the settings that make it start replying as soon as it can."""
    fields: dict[str, Any] = {"model": model.id}
    if model.thinking_off is not None:
        fields["thinking"] = {"type": model.thinking_off}
    output_config: dict[str, Any] = {}
    if output_format is not None:
        output_config["format"] = output_format
    if model.low_effort:
        output_config["effort"] = "low"
    if output_config:
        fields["output_config"] = output_config
    return fields


def _thorough_fields(model: LlmModel) -> dict[str, Any]:
    """The model and the settings that make it think before it replies."""
    fields: dict[str, Any] = {"model": model.id}
    if model.adaptive:
        fields["thinking"] = {"type": "adaptive"}
    if model.low_effort:
        fields["output_config"] = {"effort": "high"}
    return fields


# --- replies --------------------------------------------------------------


def _usage(usage: Any) -> LlmUsage:
    return LlmUsage(
        input=usage.input_tokens,
        cache_read=usage.cache_read_input_tokens or 0,
        cache_write=usage.cache_creation_input_tokens or 0,
        output=usage.output_tokens,
    )


def _model(info: ModelInfo) -> LlmModel:
    caps = info.capabilities
    thinking_off = None
    if caps is not None:
        if caps.thinking.types.disabled.supported:
            thinking_off = "disabled"
        elif caps.thinking.types.between_tools.supported:
            thinking_off = "between_tools"
    return LlmModel(
        id=info.id,
        name=info.display_name,
        line=info.line,
        thinking_off=thinking_off,
        low_effort=caps is not None and caps.effort.low.supported,
        can_detect=caps is not None and caps.structured_outputs.supported,
        adaptive=caps is not None and caps.thinking.types.adaptive.supported,
    )


# --- errors ---------------------------------------------------------------


_SPEND_LIMIT_CODES = frozenset(
    {"enforced_spend_limit_reached", "contract_spend_limit_reached"}
)


def _kind_for_status_error(exc: APIStatusError) -> LlmErrorKind:
    import anthropic

    if exc.error_code in _SPEND_LIMIT_CODES:  # otherwise looks like a rate limit
        return "no_balance"
    if exc.status_code < 400:  # reported inside a stream that had started well
        kinds: dict[str | None, LlmErrorKind] = {
            "overloaded_error": "overloaded",
            "rate_limit_error": "rate_limit",
            "billing_error": "no_balance",
        }
        return kinds.get(exc.type, "network")
    match exc:  # narrow classes before the ones they extend
        case anthropic.AuthenticationError() | anthropic.PermissionDeniedError():
            return "bad_key"
        case anthropic.PaymentRequiredError():
            return "no_balance"
        case anthropic.RateLimitError():
            return "rate_limit"
        case anthropic.NotFoundError():
            return "bad_model"
        case anthropic.BadRequestError() | anthropic.ContentTooLargeError():
            return "rejected"
        case anthropic.OverloadedError():
            return "overloaded"
        case anthropic.InternalServerError():
            return "network"
    return "failed"


def _to_llm_error(exc: Exception, action: str) -> LlmError:
    import anthropic
    import httpx2

    name = type(exc).__name__
    if isinstance(exc, anthropic.APIStatusError):
        return LlmError(
            _kind_for_status_error(exc),
            f"{action}: HTTP {exc.status_code} {name} type={exc.type} "
            f"code={exc.error_code} request={exc.request_id}",
        )
    if isinstance(
        exc, anthropic.APIConnectionError | httpx2.TransportError | TimeoutError
    ):
        return LlmError("network", f"{action}: {name}")
    # Unexpected. Its message may quote a prompt or a reply, so only the type and the
    # place are logged.
    where = "".join(traceback.format_tb(exc.__traceback__))
    log.error("claude: %s: unexpected %s at\n%s", action, name, where)
    return LlmError("failed", f"{action}: {name}")


@contextmanager
def _llm_errors(action: str) -> Iterator[None]:
    """Turn whatever fails inside into LlmError. Cancellation passes through."""
    try:
        yield
    except LlmError:
        raise
    except Exception as exc:
        raise _to_llm_error(exc, action) from None


def _reject_unusable_key(key: str) -> None:
    """Checked before any I/O: the HTTP library quotes a header it cannot send, and
    with it the key."""
    if not key:
        raise LlmError("no_key", "empty key")
    if not (key.isascii() and key.isprintable()) or " " in key:
        raise LlmError("bad_key", "key rejected: not printable ASCII")


# --- client ---------------------------------------------------------------


@cache
def _load_sdk() -> None:
    """Import the SDK and get it ready. Slow: call in a worker thread."""
    import anthropic  # noqa: F401  (imported for its side effect: later imports are instant)

    # At DEBUG the SDK logs whole requests, and ANTHROPIC_LOG can switch that on.
    for name in ("anthropic", "httpx2", "httpcore2"):
        logging.getLogger(name).setLevel(logging.WARNING)
    try:
        _rehearse()
    except Exception:
        log.exception("claude: rehearsal failed; the first answer will be slower")


def _rehearse() -> None:
    """Run one answer and one plain request against canned replies, without a network.

    The SDK builds its request and response types on first use, which would otherwise
    block the event loop during the first real answer.
    """
    import anthropic
    import httpx2

    message = {
        "id": "",
        "type": "message",
        "role": "assistant",
        "model": "",
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": {"input_tokens": 0, "output_tokens": 0},
    }
    events: list[dict[str, Any]] = [
        {"type": "message_start", "message": message},
        {
            "type": "content_block_start",
            "index": 0,
            "content_block": {"type": "text", "text": ""},
        },
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "text_delta", "text": "-"},
        },
        {"type": "content_block_stop", "index": 0},
        {
            "type": "message_delta",
            "delta": {"stop_reason": "end_turn", "stop_sequence": None},
            "usage": {"output_tokens": 0},
        },
        {"type": "message_stop"},
    ]
    stream = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)

    def reply(request: httpx2.Request) -> httpx2.Response:
        if json.loads(request.content).get("stream"):
            headers = {"content-type": "text/event-stream"}
            return httpx2.Response(200, headers=headers, text=stream)
        return httpx2.Response(200, json=message)

    request: dict[str, Any] = {
        "max_tokens": 1,
        **_prompt_fields(Prompt("-", (TextPart("-"),), "-")),
        **_model_fields(DEFAULT_MODELS[0]),
    }
    http_client = httpx2.Client(transport=httpx2.MockTransport(reply))
    with anthropic.Anthropic(
        api_key="-", base_url=API_URL, http_client=http_client, open_telemetry=False
    ) as client:
        with client.beta.messages.stream(**request) as answer:
            answer.until_done()
        client.messages.create(**request)


def _http_client() -> httpx2.AsyncClient:
    """The SDK's own HTTP client, except that idle connections live longer."""
    import anthropic

    limits = replace(
        anthropic.DEFAULT_CONNECTION_LIMITS, keepalive_expiry=KEEPALIVE_EXPIRY_S
    )
    return anthropic.DefaultAsyncHttpxClient(limits=limits)


async def _read_to_end(stream: BetaAsyncMessageStream[Any]) -> None:
    """Read what follows a complete message. A connection can be used again only if its
    last response was read to the end; otherwise closing the stream closes it."""
    try:
        async with asyncio.timeout(BODY_END_TIMEOUT_S):
            while await anext(stream, None) is not None:
                pass
    except Exception as exc:  # the answer is already complete: nothing to report
        log.info("claude: connection not kept: %s", type(exc).__name__)


class ClaudeClient:
    """`LlmClient` over the Claude API. `http_client_factory` makes the
    `httpx2.AsyncClient` to send requests with (tests)."""

    def __init__(self, http_client_factory: Callable[[], Any] | None = None) -> None:
        self._http_client_factory = http_client_factory or _http_client
        # A client stays until aclose() even if its key is no longer used: there is no
        # telling a replaced key from one that was only checked.
        self._clients: dict[str, AsyncAnthropic] = {}
        self._creating = asyncio.Lock()
        self._loading: asyncio.Task[None] | None = None  # the SDK import
        self._closed = False

    async def preload(self) -> None:
        """Get the SDK ready in advance, so that the first request does not wait."""
        await self._sdk_loaded()

    async def answer(
        self, key: str, model: LlmModel, prompt: Prompt, thorough: bool = False
    ) -> AsyncGenerator[str | LlmUsage, None]:
        fallback: dict[str, Any] = {}
        if model.id in FALLBACK_MODELS:
            fallback = {"betas": [FALLBACK_BETA], "fallbacks": "default"}
        client = await self._client(key)
        if thorough:
            import anthropic

            first_s = next_s = THOROUGH_WORDS_TIMEOUT_S
            settings = {
                "max_tokens": THOROUGH_MAX_TOKENS,
                "timeout": anthropic.Timeout(
                    THOROUGH_SILENCE_TIMEOUT_S, connect=CONNECT_TIMEOUT_S
                ),
                **_thorough_fields(model),
            }
        else:
            first_s, next_s = FIRST_CHUNK_TIMEOUT_S, NEXT_CHUNK_TIMEOUT_S
            settings = {"max_tokens": ANSWER_MAX_TOKENS, **_model_fields(model)}
        loop = asyncio.get_running_loop()
        deadline = loop.time() + first_s
        with _llm_errors("answer"):
            async with AsyncExitStack() as stack:
                async with asyncio.timeout_at(deadline):
                    stream = await stack.enter_async_context(
                        client.beta.messages.stream(
                            **_prompt_fields(prompt), **settings, **fallback
                        )
                    )
                reply = None
                while reply is None:
                    # Only text moves the deadline: the user sees nothing else.
                    async with asyncio.timeout_at(deadline):
                        event = await anext(stream, None)
                    if event is None:
                        raise LlmError(
                            "network",
                            f"answer: stream ended early request={stream.request_id}",
                        )
                    if event.type == "text" and event.text:
                        yield event.text
                        deadline = loop.time() + next_s
                    elif event.type == "message_stop":
                        reply = event.message
                request_id = stream.request_id
                await _read_to_end(stream)
            if reply.stop_reason == "refusal":
                raise LlmError("refused", f"answer: refused request={request_id}")
            if reply.stop_reason == "max_tokens":
                log.warning("claude: answer cut at max_tokens request=%s", request_id)
            log.info("claude: answer done model=%s request=%s", model.id, request_id)
            yield _usage(reply.usage)

    async def classify(
        self,
        key: str,
        model: LlmModel,
        system: str,
        user: str,
        schema: dict[str, Any],
        timeout_s: float = 2.5,
    ) -> dict[str, Any]:
        client = await self._client(key)
        with _llm_errors("classify"):
            async with asyncio.timeout(timeout_s):
                reply = await client.messages.create(
                    max_tokens=CLASSIFY_MAX_TOKENS,
                    system=system,
                    messages=[{"role": "user", "content": user}],
                    **_model_fields(model, {"type": "json_schema", "schema": schema}),
                )
            about = f"stop={reply.stop_reason} request={reply._request_id}"
            if reply.stop_reason == "refusal":
                raise LlmError("refused", f"classify: refused {about}")
            text = "".join(b.text for b in reply.content if b.type == "text")
            try:
                verdict = json.loads(text)
            except ValueError:
                raise LlmError("failed", f"classify: not JSON {about}") from None
            if not isinstance(verdict, dict):
                raise LlmError("failed", f"classify: not an object {about}")
            return verdict

    async def warm_up(self, key: str, model: LlmModel, prompt: Prompt) -> LlmUsage:
        if not prompt.volatile.strip():
            prompt = replace(prompt, volatile=_WARM_UP_TEXT)
        client = await self._client(key)
        with _llm_errors("warm_up"):
            async with asyncio.timeout(REQUEST_TIMEOUT_S):
                reply = await client.messages.create(
                    max_tokens=0, **_prompt_fields(prompt), **_model_fields(model)
                )
            return _usage(reply.usage)

    async def list_models(self, key: str) -> list[LlmModel]:
        client = await self._client(key)
        with _llm_errors("list_models"):
            async with asyncio.timeout(REQUEST_TIMEOUT_S):
                infos = [info async for info in client.models.list()]
            return [_model(info) for info in infos if info.lifecycle == "active"]

    async def check_key(self, key: str) -> None:
        client = await self._client(key)
        with _llm_errors("check_key"):
            async with asyncio.timeout(REQUEST_TIMEOUT_S):
                await client.models.list(limit=1)

    async def aclose(self) -> None:
        self._closed = True  # a client being created now is closed by its creator
        clients = list(self._clients.values())
        self._clients.clear()
        for client in clients:
            await client.close()

    async def _sdk_loaded(self) -> None:
        """Wait for the import of the SDK, one for everybody: requests may come and go
        meanwhile. If it has failed, try again."""
        loading = self._loading
        if loading is None or (
            loading.done() and (loading.cancelled() or loading.exception())
        ):
            loading = asyncio.create_task(asyncio.to_thread(_load_sdk))
            self._loading = loading
        try:
            async with asyncio.timeout(SDK_TIMEOUT_S):
                await asyncio.shield(loading)
        except TimeoutError:
            raise LlmError("failed", "the SDK is not loaded yet") from None

    async def _client(self, key: str) -> AsyncAnthropic:
        """The client for this key. Waits for the SDK import, which has a time limit of
        its own: those of the requests start after it."""
        _reject_unusable_key(key)
        try:
            await self._sdk_loaded()
        except LlmError:
            raise
        except Exception as exc:
            log.exception("claude: cannot load the SDK")
            raise LlmError("failed", f"SDK: {type(exc).__name__}") from None
        async with self._creating:
            if self._closed:
                raise LlmError("failed", "client is closed")
            client = self._clients.get(key)
            if client is None:
                try:
                    # in a thread: the TLS setup blocks
                    client = await asyncio.to_thread(self._create_client, key)
                except Exception as exc:
                    log.exception("claude: cannot create the SDK client")
                    raise LlmError(
                        "failed", f"SDK client: {type(exc).__name__}"
                    ) from None
                if self._closed:
                    await client.close()
                    raise LlmError("failed", "client is closed")
                self._clients[key] = client
            return client

    def _create_client(self, key: str) -> AsyncAnthropic:
        import anthropic

        # The SDK adds the headers in this variable to every request, over the key and
        # the API version, and has no option to ignore it.
        os.environ.pop("ANTHROPIC_CUSTOM_HEADERS", None)
        return anthropic.AsyncAnthropic(
            api_key=key,
            base_url=API_URL,
            max_retries=0,  # AnswerService decides what to repeat
            timeout=anthropic.Timeout(REQUEST_TIMEOUT_S, connect=CONNECT_TIMEOUT_S),
            http_client=self._http_client_factory(),
            open_telemetry=False,
        )
