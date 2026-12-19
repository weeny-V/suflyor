from __future__ import annotations

import asyncio
import base64
import json
import logging
import subprocess
import sys
import threading
import time
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import httpx2
import pytest

from suflyor_engine.adapters.llm import claude
from suflyor_engine.adapters.llm.claude import ClaudeClient
from suflyor_engine.core.llm_types import (
    DEFAULT_MODELS,
    ImagePart,
    LlmClient,
    LlmError,
    LlmErrorKind,
    LlmModel,
    LlmUsage,
    Prompt,
    TextPart,
)

KEY = "sk-ant-secret-key-123"
SONNET, OPUS, HAIKU = DEFAULT_MODELS
PROMPT = Prompt(
    system="SYSTEM-TEXT",
    stable=(TextPart("FILE-TEXT"), ImagePart("image/png", b"\x89PNG")),
    volatile="QUESTION-TEXT",
)
SCHEMA = {
    "type": "object",
    "properties": {"kind": {"type": "string"}},
    "required": ["kind"],
    "additionalProperties": False,
}

Event = tuple[str, dict[str, Any]]
Handler = Callable[[httpx2.Request], httpx2.Response]


class Body(httpx2.AsyncByteStream):
    """A response body: chunks, then an optional error or an endless wait."""

    def __init__(
        self, chunks: Sequence[bytes], *, error: Exception | None = None, hang=False
    ) -> None:
        self._chunks = chunks
        self._error = error
        self._hang = hang
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            yield chunk
        if self._error is not None:
            raise self._error
        if self._hang:
            await asyncio.Event().wait()

    async def aclose(self) -> None:
        self.closed = True


class Api:
    """Stands in for the Claude API: records requests, answers with `handler`."""

    def __init__(self, handler: Handler) -> None:
        self._handler = handler
        self.requests: list[httpx2.Request] = []
        self.http_clients: list[httpx2.AsyncClient] = []
        self.client = ClaudeClient(self._http_client)

    def _http_client(self) -> httpx2.AsyncClient:
        http = httpx2.AsyncClient(transport=httpx2.MockTransport(self._handle))
        self.http_clients.append(http)
        return http

    def _handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return self._handler(request)

    @property
    def body(self) -> dict[str, Any]:
        return json.loads(self.requests[-1].content)


def message(**over: Any) -> dict[str, Any]:
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-sonnet-5-5",
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": {
            "input_tokens": 7,
            "cache_read_input_tokens": 900,
            "cache_creation_input_tokens": 30,
            "output_tokens": 1,
        },
        **over,
    }


START: Event = ("message_start", {"message": message()})


def block(index: int, content: dict[str, Any], *deltas: dict[str, Any]) -> list[Event]:
    return [
        ("content_block_start", {"index": index, "content_block": content}),
        *(("content_block_delta", {"index": index, "delta": d}) for d in deltas),
        ("content_block_stop", {"index": index}),
    ]


def text_block(*texts: str, index: int = 0) -> list[Event]:
    deltas = [{"type": "text_delta", "text": t} for t in texts]
    return block(index, {"type": "text", "text": ""}, *deltas)


def ending(stop_reason: str = "end_turn") -> list[Event]:
    delta = {"stop_reason": stop_reason, "stop_sequence": None}
    return [
        ("message_delta", {"delta": delta, "usage": {"output_tokens": 42}}),
        ("message_stop", {}),
    ]


def sse(events: Sequence[Event]) -> bytes:
    return b"".join(
        f"event: {name}\ndata: {json.dumps({'type': name, **data})}\n\n".encode()
        for name, data in events
    )


def stream_response(body: Body) -> httpx2.Response:
    headers = {"content-type": "text/event-stream", "request-id": "req_42"}
    return httpx2.Response(200, headers=headers, stream=body)


def streaming(events: Sequence[Event]) -> Api:
    return Api(lambda _: stream_response(Body([sse(events)])))


def replying(payload: dict[str, Any], status: int = 200) -> Api:
    headers = {"request-id": "req_42"}
    return Api(lambda _: httpx2.Response(status, headers=headers, json=payload))


def error_body(error_type: str, code: str | None = None) -> dict[str, Any]:
    error: dict[str, Any] = {"type": error_type, "message": "SERVER-MESSAGE"}
    if code is not None:
        error["details"] = {"error_code": code}
    return {"type": "error", "error": error}


async def collect(
    client: LlmClient,
    model: LlmModel = SONNET,
    prompt: Prompt = PROMPT,
    thorough: bool = False,
) -> list[str | LlmUsage]:
    return [piece async for piece in client.answer(KEY, model, prompt, thorough)]


async def failure(client: LlmClient, thorough: bool = False) -> LlmError:
    with pytest.raises(LlmError) as info:
        await collect(client, thorough=thorough)
    return info.value


# --- the answer request ------------------------------------------------


# A spoken answer is the request whose delay matters most, so it is compared byte by
# byte with what was sent before pictures and thorough answers existed.
SPOKEN_PROMPT = Prompt(
    system="Отвечай коротко.",
    stable=(
        TextPart("резюме"),
        ImagePart("image/png", b"\x89PNG"),
        TextPart('job <"offer">'),
    ),
    volatile="Что такое ACID?\n",
)
SPOKEN_START = (
    '{"max_tokens":2048,"messages":[{"role":"user","content":['
    '{"type":"text","text":"резюме"},'
    '{"type":"image","source":'
    '{"type":"base64","media_type":"image/png","data":"iVBORw=="}},'
    '{"type":"text","text":"job <\\"offer\\">","cache_control":{"type":"ephemeral"}},'
    '{"type":"text","text":"Что такое ACID?\\n"}]}],'
)
SPOKEN_HEADERS = {
    "accept": "application/json",
    "content-type": "application/json",
    "authorization": f"Bearer {KEY}",
    "anthropic-version": "2026-10-21",
}


@pytest.mark.parametrize(
    ("model", "rest", "beta"),
    [
        (
            SONNET,
            '"model":"claude-sonnet-5-5","fallbacks":"default",'
            '"output_config":{"effort":"low"},"system":"Отвечай коротко.",'
            '"thinking":{"type":"between_tools"},"stream":true}',
            {"anthropic-beta": "server-side-fallback-2026-07-01"},
        ),
        (
            OPUS,
            '"model":"claude-opus-5-5","fallbacks":"default",'
            '"output_config":{"effort":"low"},"system":"Отвечай коротко.",'
            '"stream":true}',
            {"anthropic-beta": "server-side-fallback-2026-07-01"},
        ),
        (
            HAIKU,
            '"model":"claude-haiku-5-5",'
            '"output_config":{"effort":"low"},"system":"Отвечай коротко.",'
            '"thinking":{"type":"disabled"},"stream":true}',
            {},
        ),
    ],
)
async def test_spoken_answers_are_sent_as_before(
    model: LlmModel, rest: str, beta: dict[str, str]
):
    api = streaming([START, *text_block("ok"), *ending()])
    await collect(api.client, model, SPOKEN_PROMPT)

    (request,) = api.requests
    assert (request.method, str(request.url)) == (
        "POST",
        "https://api.anthropic.com/v1/messages",
    )
    assert request.content.decode() == SPOKEN_START + rest
    ours = ("accept", "content-type", "authorization")
    headers = {
        name: value
        for name, value in request.headers.items()
        if name in ours or name.startswith("anthropic-")
    }
    assert headers == SPOKEN_HEADERS | beta
    assert request.extensions["timeout"] == {
        "connect": 3.0,
        "read": 15.0,
        "write": 15.0,
        "pool": 15.0,
    }


async def test_answer_request_shape():
    api = streaming([START, *text_block("ok"), *ending()])
    await collect(api.client)

    body = api.body
    assert body["model"] == "claude-sonnet-5-5"
    assert body["max_tokens"] == 2048
    assert body["stream"] is True
    assert body["system"] == "SYSTEM-TEXT"
    image = base64.b64encode(b"\x89PNG").decode()
    assert body["messages"] == [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "FILE-TEXT"},
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": "image/png",
                        "data": image,
                    },
                    "cache_control": {"type": "ephemeral"},
                },
                {"type": "text", "text": "QUESTION-TEXT"},
            ],
        }
    ]
    assert body["thinking"] == {"type": "between_tools"}
    assert body["output_config"] == {"effort": "low"}
    assert not {"temperature", "top_p", "top_k"} & body.keys()
    request = api.requests[0]
    assert request.url.host == "api.anthropic.com"
    assert request.headers["authorization"] == f"Bearer {KEY}"


async def test_cache_control_on_system_when_no_stable():
    api = streaming([START, *text_block("ok"), *ending()])
    await collect(api.client, prompt=Prompt("SYSTEM-TEXT", (), "QUESTION-TEXT"))

    assert api.body["system"] == [
        {
            "type": "text",
            "text": "SYSTEM-TEXT",
            "cache_control": {"type": "ephemeral"},
        }
    ]
    assert api.body["messages"] == [
        {"role": "user", "content": [{"type": "text", "text": "QUESTION-TEXT"}]}
    ]


@pytest.mark.parametrize(
    ("model", "supported"), [(SONNET, True), (OPUS, True), (HAIKU, False)]
)
async def test_fallbacks_only_for_supported_models(model: LlmModel, supported: bool):
    api = streaming([START, *text_block("ok"), *ending()])
    await collect(api.client, model)

    beta = api.requests[0].headers.get("anthropic-beta", "")
    assert ("server-side-fallback-2026-07-01" in beta) is supported
    assert api.body.get("fallbacks") == ("default" if supported else None)
    assert ("fallbacks" in api.body) is supported


async def test_thinking_and_effort_follow_the_model():
    api = streaming([START, *text_block("ok"), *ending()])
    await collect(api.client, HAIKU)
    assert api.body["thinking"] == {"type": "disabled"}
    await collect(api.client, OPUS)
    assert "thinking" not in api.body
    assert api.body["output_config"] == {"effort": "low"}
    await collect(api.client, LlmModel("old", "Old", None, None, False, False, False))
    assert not {"thinking", "output_config"} & api.body.keys()


SCREEN_PROMPT = replace(PROMPT, images=(ImagePart("image/jpeg", b"\xff\xd8JPEG"),))


@pytest.mark.parametrize("thorough", [False, True])
async def test_image_goes_after_the_cached_part(thorough: bool):
    api = streaming([START, *text_block("ok"), *ending()])
    await collect(api.client, prompt=SCREEN_PROMPT, thorough=thorough)

    picture = {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": "image/jpeg",
            "data": base64.b64encode(b"\xff\xd8JPEG").decode(),
        },
    }
    _, last_stable, image, question = api.body["messages"][0]["content"]
    assert last_stable["cache_control"] == {"type": "ephemeral"}
    assert image == picture  # new every time: no cache mark
    assert question == {"type": "text", "text": "QUESTION-TEXT"}

    await collect(api.client, prompt=replace(SCREEN_PROMPT, stable=()))
    assert api.body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert api.body["messages"][0]["content"] == [picture, question]


async def test_quick_request_with_an_image_is_as_fast_as_a_spoken_one():
    api = streaming([START, *text_block("ok"), *ending()])
    await collect(api.client, prompt=SCREEN_PROMPT)
    body = api.body
    assert body["max_tokens"] == 2048
    assert body["thinking"] == {"type": "between_tools"}
    assert body["output_config"] == {"effort": "low"}


@pytest.mark.parametrize("model", DEFAULT_MODELS)
async def test_thorough_request_thinks(model: LlmModel):
    api = streaming([START, *text_block("ok"), *ending()])
    await collect(api.client, model, SCREEN_PROMPT, thorough=True)
    body = api.body
    assert body["thinking"] == {"type": "adaptive"}
    assert body["output_config"] == {"effort": "high"}
    assert body["max_tokens"] == 16000
    assert body["stream"] is True
    assert ("fallbacks" in body) is (model is not HAIKU)
    # Thinking may send nothing but pings, which only the HTTP library sees: its limit
    # is the one for silence.
    assert api.requests[0].extensions["timeout"] == {
        "connect": 3.0,
        "read": 45.0,
        "write": 45.0,
        "pool": 45.0,
    }


async def test_thorough_without_adaptive_support_sends_no_thinking():
    api = streaming([START, *text_block("ok"), *ending()])
    await collect(api.client, replace(HAIKU, adaptive=False), thorough=True)
    assert "thinking" not in api.body
    assert api.body["output_config"] == {"effort": "high"}

    await collect(api.client, replace(HAIKU, low_effort=False), thorough=True)
    assert "output_config" not in api.body


async def test_environment_changes_neither_address_nor_key(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://elsewhere.example")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "env-key")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "env-token")
    monkeypatch.setenv(
        "ANTHROPIC_CUSTOM_HEADERS",
        "authorization: Bearer env-key\nx-api-key: env-key\n"
        "anthropic-version: 2023-06-01\nx-other: env",
    )
    api = streaming([START, *text_block("ok"), *ending()])
    await collect(api.client)
    request = api.requests[0]
    assert request.url.host == "api.anthropic.com"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert request.headers["anthropic-version"] == "2026-10-21"
    assert not {"x-api-key", "x-other"} & set(request.headers)
    assert not [value for value in request.headers.values() if "env" in value]


# --- the answer stream -------------------------------------------------


async def test_answer_yields_text_then_usage():
    api = streaming([START, *text_block("При", "вет"), *ending()])
    assert await collect(api.client) == [
        "При",
        "вет",
        LlmUsage(input=7, cache_read=900, cache_write=30, output=42),
    ]


async def test_empty_thinking_block_is_ignored():
    thinking = block(
        0,
        {"type": "thinking", "thinking": "", "signature": ""},
        {"type": "signature_delta", "signature": "sig"},
    )
    api = streaming([START, *thinking, *text_block("ok", index=1), *ending()])
    pieces = await collect(api.client)
    assert pieces[0] == "ok"
    assert len(pieces) == 2


async def test_thinking_is_never_yielded_as_text():
    thinking = block(
        0,
        {"type": "thinking", "thinking": "", "signature": ""},
        {"type": "thinking_delta", "thinking": "SECRET-THOUGHT"},
        {"type": "signature_delta", "signature": "sig"},
    )
    ping: Event = ("ping", {})
    events = [START, ping, *thinking, ping, *text_block("ok", index=1), *ending()]
    pieces = await collect(streaming(events).client, thorough=True)
    assert pieces == ["ok", LlmUsage(7, 900, 30, 42)]


async def test_text_continues_after_a_server_side_fallback():
    fallback = block(
        1,
        {
            "type": "fallback",
            "from": {"model": "claude-sonnet-5-5"},
            "to": {"model": "claude-sonnet-5"},
        },
    )
    events = [START, *text_block("one "), *fallback, *text_block("two", index=2)]
    pieces = await collect(streaming([*events, *ending()]).client)
    assert pieces[:2] == ["one ", "two"]


async def test_refusal_raises_refused():
    api = streaming([START, *text_block("part"), *ending("refusal")])
    pieces: list[str | LlmUsage] = []
    with pytest.raises(LlmError) as info:
        async for piece in api.client.answer(KEY, SONNET, PROMPT):
            pieces.append(piece)
    assert pieces == ["part"]
    assert info.value.kind == "refused"


async def test_max_tokens_is_a_normal_end_with_a_warning(
    caplog: pytest.LogCaptureFixture,
):
    api = streaming([START, *text_block("long"), *ending("max_tokens")])
    pieces = await collect(api.client)
    assert pieces[0] == "long"
    assert isinstance(pieces[-1], LlmUsage)
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1


# --- errors ------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "error_type", "code", "kind"),
    [
        (400, "invalid_request_error", None, "rejected"),
        (401, "authentication_error", None, "bad_key"),
        (402, "billing_error", None, "no_balance"),
        (403, "permission_error", None, "bad_key"),
        (404, "not_found_error", None, "bad_model"),
        (413, "invalid_request_error", None, "rejected"),
        (429, "rate_limit_error", None, "rate_limit"),
        (429, "rate_limit_error", "enforced_spend_limit_reached", "no_balance"),
        (429, "rate_limit_error", "contract_spend_limit_reached", "no_balance"),
        (500, "api_error", None, "network"),
        (503, "api_error", None, "network"),
        (529, "overloaded_error", None, "overloaded"),
        (418, "api_error", None, "failed"),
    ],
)
async def test_error_mapping(
    status: int, error_type: str, code: str | None, kind: LlmErrorKind
):
    api = replying(error_body(error_type, code), status)
    err = await failure(api.client)
    assert err.kind == kind
    assert len(api.requests) == 1  # no retries inside the SDK
    assert str(status) in err.debug
    assert "req_42" in err.debug


@pytest.mark.parametrize(
    ("error_type", "code", "kind"),
    [
        ("overloaded_error", None, "overloaded"),
        ("rate_limit_error", None, "rate_limit"),
        ("rate_limit_error", "enforced_spend_limit_reached", "no_balance"),
        ("rate_limit_error", "contract_spend_limit_reached", "no_balance"),
        ("billing_error", None, "no_balance"),
        ("api_error", None, "network"),
    ],
)
async def test_error_mapping_in_mid_stream(
    error_type: str, code: str | None, kind: LlmErrorKind
):
    error = ("error", error_body(error_type, code))
    events = [START, *text_block("part")[:2], error]
    api = streaming(events)
    pieces: list[str | LlmUsage] = []
    with pytest.raises(LlmError) as info:
        async for piece in api.client.answer(KEY, SONNET, PROMPT):
            pieces.append(piece)
    assert pieces == ["part"]
    assert info.value.kind == kind


@pytest.mark.parametrize(
    "error",
    [
        httpx2.ConnectError("no route"),
        httpx2.ConnectTimeout("slow"),
        httpx2.ReadError("reset"),
    ],
)
async def test_error_mapping_without_a_response(error: Exception):
    def handler(_: httpx2.Request) -> httpx2.Response:
        raise error

    assert (await failure(Api(handler).client)).kind == "network"


@pytest.mark.parametrize("error", [httpx2.ReadError("reset"), None])
async def test_error_mapping_for_a_broken_stream(error: Exception | None):
    """The connection drops, or the body ends cleanly but before the message does."""
    body = Body([sse([START, *text_block("part")])], error=error)
    api = Api(lambda _: stream_response(body))
    assert (await failure(api.client)).kind == "network"
    assert body.closed


async def test_unknown_error_is_failed_and_logged_without_its_text(
    caplog: pytest.LogCaptureFixture,
):
    garbage = b"event: message_start\ndata: {QUESTION-TEXT\n\n"
    api = Api(lambda _: stream_response(Body([garbage])))
    err = await failure(api.client)
    assert err.kind == "failed"
    assert err.debug == "answer: JSONDecodeError"
    (record,) = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert "JSONDecodeError" in record.getMessage()
    assert "claude.py" in record.getMessage()  # says where it happened
    assert "QUESTION-TEXT" not in caplog.text


@pytest.mark.parametrize("key", ["ключ", "sk-ant\n", "sk ant"])
async def test_key_that_cannot_be_sent_is_bad_key(key: str):
    api = replying({})
    with pytest.raises(LlmError) as info:
        await api.client.check_key(key)
    assert info.value.kind == "bad_key"
    assert key not in str(info.value)
    assert api.requests == []


async def test_empty_key_is_no_key():
    api = replying({})
    with pytest.raises(LlmError) as info:
        await api.client.check_key("")
    assert info.value.kind == "no_key"
    assert api.requests == []


def test_error_properties():
    assert [LlmError(k).retryable for k in ("network", "overloaded")] == [True, True]
    assert not LlmError("rate_limit").retryable
    blocking: tuple[LlmErrorKind, ...] = (
        "no_key",
        "bad_key",
        "no_balance",
        "bad_model",
    )
    assert all(LlmError(k).blocks_answers for k in blocking)
    assert not LlmError("network").blocks_answers


# --- timeouts and cancellation -----------------------------------------


async def test_first_chunk_timeout_is_network(monkeypatch: pytest.MonkeyPatch):
    """Events without text do not count: the user still sees nothing."""
    monkeypatch.setattr(claude, "FIRST_CHUNK_TIMEOUT_S", 0.05)
    body = Body([sse([START])], hang=True)
    api = Api(lambda _: stream_response(body))
    async with asyncio.timeout(5):
        err = await failure(api.client)
    assert err.kind == "network"
    assert len(api.requests) == 1
    assert body.closed


async def test_silence_between_chunks_is_network(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(claude, "NEXT_CHUNK_TIMEOUT_S", 0.05)
    body = Body([sse([START, *text_block("part")[:2]])], hang=True)
    api = Api(lambda _: stream_response(body))
    async with asyncio.timeout(5):
        err = await failure(api.client)
    assert err.kind == "network"
    assert body.closed


async def test_closing_generator_closes_http_stream():
    body = Body([sse([START, *text_block("part")[:2]])], hang=True)
    api = Api(lambda _: stream_response(body))
    answer = api.client.answer(KEY, SONNET, PROMPT)
    assert await anext(answer) == "part"
    assert not body.closed
    await answer.aclose()
    assert body.closed


async def test_cancelling_the_reader_closes_http_stream():
    body = Body([sse([START, *text_block("part")[:2]])], hang=True)
    api = Api(lambda _: stream_response(body))
    got_text = asyncio.Event()

    async def read() -> None:
        async for _ in api.client.answer(KEY, SONNET, PROMPT):
            got_text.set()

    task = asyncio.create_task(read())
    async with asyncio.timeout(30):
        await got_text.wait()
        await asyncio.sleep(0)  # let the reader wait for the next chunk
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert body.closed


# --- classify ----------------------------------------------------------


def classified(text: str, stop_reason: str = "end_turn") -> Api:
    content = [{"type": "text", "text": text}]
    return replying(message(content=content, stop_reason=stop_reason))


async def test_classify_returns_dict_and_sends_schema():
    api = classified('{"kind": "question"}')
    verdict = await api.client.classify(KEY, HAIKU, "DETECT", "PHRASE", SCHEMA)
    assert verdict == {"kind": "question"}

    body = api.body
    assert body["model"] == "claude-haiku-5-5"
    assert body["max_tokens"] == 1024
    assert body["system"] == "DETECT"
    assert body["messages"] == [{"role": "user", "content": "PHRASE"}]
    assert body["thinking"] == {"type": "disabled"}
    assert body["output_config"] == {
        "format": {"type": "json_schema", "schema": SCHEMA},
        "effort": "low",
    }
    assert not body.get("stream")


@pytest.mark.parametrize(
    ("text", "stop_reason", "kind"),
    [
        ('{"kind": "REPLY', "max_tokens", "failed"),
        ('["REPLY"]', "end_turn", "failed"),
        ("", "refusal", "refused"),
    ],
)
async def test_classify_unusable_reply(text: str, stop_reason: str, kind: LlmErrorKind):
    api = classified(text, stop_reason)
    with pytest.raises(LlmError) as info:
        await api.client.classify(KEY, HAIKU, "DETECT", "PHRASE", SCHEMA)
    assert info.value.kind == kind
    assert "REPLY" not in info.value.debug


async def test_classify_timeout_is_network():
    body = Body([], hang=True)
    api = Api(lambda _: httpx2.Response(200, stream=body))
    with pytest.raises(LlmError) as info:
        async with asyncio.timeout(5):
            await api.client.classify(
                KEY, HAIKU, "DETECT", "PHRASE", SCHEMA, timeout_s=0.05
            )
    assert info.value.kind == "network"
    assert len(api.requests) == 1
    assert body.closed


# --- warm-up, models, key check ----------------------------------------


async def test_warm_up_sends_max_tokens_zero_with_same_thinking():
    api = streaming([START, *text_block("ok"), *ending()])
    await collect(api.client)
    answer_body = api.body

    api = replying(message(stop_reason="max_tokens"))
    usage = await api.client.warm_up(KEY, SONNET, PROMPT)
    assert usage == LlmUsage(input=7, cache_read=900, cache_write=30, output=1)
    body = api.body
    assert body["max_tokens"] == 0
    assert not body.get("stream")
    for field in ("model", "system", "messages", "thinking", "output_config"):
        assert body[field] == answer_body[field]


async def test_warm_up_never_sends_an_empty_text_block():
    """The API rejects empty text; a warm-up has no question yet."""
    api = replying(message(stop_reason="max_tokens"))
    await api.client.warm_up(KEY, SONNET, Prompt("SYSTEM-TEXT", (), ""))
    (part,) = api.body["messages"][0]["content"]
    assert part["text"].strip()
    assert "cache_control" not in part


def model_info(
    model_id: str,
    *,
    lifecycle: str = "active",
    line: str | None = None,
    thinking: Sequence[str] = (),
    supported: Sequence[str] = (),
) -> dict[str, Any]:
    def flag(value: bool) -> dict[str, bool]:
        return {"supported": value}

    thinking_types = ("adaptive", "between_tools", "disabled", "enabled")
    return {
        "type": "model",
        "id": model_id,
        "display_name": model_id.title(),
        "created_at": "2026-10-01T00:00:00Z",
        "lifecycle": lifecycle,
        "line": line,
        "capabilities": {
            "thinking": {
                "supported": True,
                "types": {t: flag(t in thinking) for t in thinking_types},
            },
            "effort": {"supported": True, "low": flag("effort" in supported)},
            "structured_outputs": flag("schema" in supported),
        },
    }


async def test_list_models_reads_capabilities():
    both = ("effort", "schema")
    pages = [
        {
            "data": [
                model_info(
                    "s",
                    line="sonnet",
                    thinking=["between_tools", "adaptive"],
                    supported=both,
                ),
                model_info("gone", lifecycle="deprecated"),
                model_info("o", line="opus", supported=both),
            ],
            "has_more": True,
            "first_id": "s",
            "last_id": "o",
        },
        {
            "data": [
                model_info("h", line="haiku", thinking=["disabled"], supported=both),
                model_info("plain"),
                {**model_info("bare"), "capabilities": None},
            ],
            "has_more": False,
            "first_id": "h",
            "last_id": "bare",
        },
    ]
    api = Api(
        lambda r: httpx2.Response(200, json=pages["after_id" in r.url.params]),
    )
    assert await api.client.list_models(KEY) == [
        LlmModel("s", "S", "sonnet", "between_tools", True, True, True),
        LlmModel("o", "O", "opus", None, True, True, False),
        LlmModel("h", "H", "haiku", "disabled", True, True, False),
        LlmModel("plain", "Plain", None, None, False, False, False),
        LlmModel("bare", "Bare", None, None, False, False, False),
    ]


async def test_check_key_asks_for_one_model():
    api = replying({"data": [], "has_more": False, "first_id": None, "last_id": None})
    await api.client.check_key(KEY)
    (request,) = api.requests
    assert request.method == "GET"
    assert request.url.path == "/v1/models"
    assert request.url.params["limit"] == "1"


async def test_check_key_rejected():
    api = replying(error_body("authentication_error"), 401)
    with pytest.raises(LlmError) as info:
        await api.client.check_key(KEY)
    assert info.value.kind == "bad_key"


# --- clients -----------------------------------------------------------


async def test_one_sdk_client_per_key_and_aclose_closes_them():
    api = replying({"data": [], "has_more": False, "first_id": None, "last_id": None})
    await asyncio.gather(*(api.client.check_key(KEY) for _ in range(3)))
    assert len(api.http_clients) == 1
    await api.client.check_key("sk-ant-other")
    assert len(api.http_clients) == 2
    await api.client.aclose()
    assert all(http.is_closed for http in api.http_clients)


async def test_client_created_during_aclose_is_closed():
    may_finish = threading.Event()
    api = replying({})

    def slow_factory() -> httpx2.AsyncClient:
        may_finish.wait(30)
        return api._http_client()

    client = ClaudeClient(slow_factory)
    check = asyncio.create_task(client.check_key(KEY))
    await asyncio.sleep(0.05)  # let the worker thread start
    await client.aclose()  # does not wait for the thread
    may_finish.set()
    with pytest.raises(LlmError):
        await check
    assert [http.is_closed for http in api.http_clients] == [True]
    assert api.requests == []
    with pytest.raises(LlmError):
        await client.check_key(KEY)


async def test_client_that_cannot_be_created_is_failed(
    caplog: pytest.LogCaptureFixture,
):
    def broken() -> httpx2.AsyncClient:
        raise ImportError("no module")

    with pytest.raises(LlmError) as info:
        await ClaudeClient(broken).check_key(KEY)
    assert info.value.kind == "failed"
    assert "no module" in caplog.text


async def test_preload_imports_the_sdk():
    await ClaudeClient().preload()
    assert "anthropic" in sys.modules


async def test_sdk_that_never_gets_ready_fails_the_request(
    monkeypatch: pytest.MonkeyPatch,
):
    """A question of the first seconds waits for the SDK import, but not forever, and
    however many have waited and gone, one thread is busy with it."""
    release = threading.Event()
    imports: list[None] = []

    def stuck() -> None:
        imports.append(None)
        release.wait(30)

    monkeypatch.setattr(claude, "_load_sdk", stuck)
    monkeypatch.setattr(claude, "SDK_TIMEOUT_S", 0.05)
    api = replying({"data": [], "has_more": False})
    preload = asyncio.create_task(api.client.preload())
    try:
        for _ in range(3):
            with pytest.raises(LlmError) as info:
                await api.client.classify(KEY, HAIKU, "s", "u", SCHEMA)
            assert info.value.kind == "failed"
        dropped = asyncio.create_task(api.client.check_key(KEY))
        await asyncio.sleep(0.01)
        dropped.cancel()  # the next phrase replaced the question
        with pytest.raises(asyncio.CancelledError):
            await dropped
        with pytest.raises(LlmError):
            await preload
        assert len(imports) == 1
    finally:
        release.set()
    monkeypatch.setattr(claude, "SDK_TIMEOUT_S", 5)
    await api.client.check_key(KEY)  # it got ready after all
    assert len(imports) == 1


async def test_failed_sdk_import_is_tried_again(monkeypatch: pytest.MonkeyPatch):
    outcomes = [ImportError("locked"), ImportError("still locked"), None]

    def load() -> None:
        if (error := outcomes.pop(0)) is not None:
            raise error

    monkeypatch.setattr(claude, "_load_sdk", load)
    api = replying({"data": [], "has_more": False})
    with pytest.raises(ImportError):
        await api.client.preload()
    with pytest.raises(LlmError) as info:
        await api.client.check_key(KEY)
    assert info.value.kind == "failed"
    await api.client.check_key(KEY)


# --- connections (a real HTTP client against a local server) -------------


class SkippingClock:
    """The clock of the running event loop, and with it of every timeout on it."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        loop = asyncio.get_running_loop()
        real = loop.time
        self._skipped = 0.0
        monkeypatch.setattr(loop, "time", lambda: real() + self._skipped)

    async def skip(self, seconds: float) -> None:
        await asyncio.sleep(0.05)  # let the client read what it was sent, and wait
        self._skipped += seconds
        await asyncio.sleep(0.05)  # let the timeouts act


class LocalServer:
    """HTTP/1.1 with keep-alive: which connection did every request come on?
    With `script` it answers with these events, each after a pause on `clock`, and
    then stays silent; `dropped` is set when the client closes the connection."""

    def __init__(self) -> None:
        self.clock: SkippingClock | None = None
        self.script: list[tuple[float, list[Event]]] = []
        self.played = asyncio.Event()
        self.dropped = asyncio.Event()
        self.connections = 0
        self.requests: list[int] = []
        self.writers: list[asyncio.StreamWriter] = []
        self.hang_up_on_request = False
        self.end_body = True

    async def handle(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self.connections += 1
        number = self.connections
        self.writers.append(writer)
        try:
            while True:
                head = (await reader.readuntil(b"\r\n\r\n")).lower()
                length = int(head.split(b"content-length:")[1].split(b"\r\n")[0])
                body = json.loads(await reader.readexactly(length))
                self.requests.append(number)
                if self.hang_up_on_request:
                    return
                if self.script:
                    await self._play(reader, writer)
                    return
                await self._reply(writer, streaming=bool(body.get("stream")))
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()

    async def _play(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        assert self.clock is not None
        writer.write(b"HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\n")
        writer.write(b"transfer-encoding: chunked\r\n\r\n")
        try:
            for pause_s, events in self.script:
                await self.clock.skip(pause_s)
                if events:
                    data = sse(events)
                    writer.write(b"%x\r\n%s\r\n" % (len(data), data))
                    await writer.drain()
            self.played.set()
            await reader.read()  # returns when the client hangs up
        finally:
            self.dropped.set()

    async def _reply(self, writer: asyncio.StreamWriter, streaming: bool) -> None:
        writer.write(b"HTTP/1.1 200 OK\r\n")
        if not streaming:
            data = json.dumps(message(stop_reason="max_tokens")).encode()
            writer.write(b"content-type: application/json\r\n")
            writer.write(b"content-length: %d\r\n\r\n%s" % (len(data), data))
            await writer.drain()
            return
        data = sse([START, *text_block("ok"), *ending()])
        writer.write(b"content-type: text/event-stream\r\n")
        writer.write(b"transfer-encoding: chunked\r\n\r\n")
        writer.write(b"%x\r\n%s\r\n" % (len(data), data))
        await writer.drain()
        await asyncio.sleep(0.02)  # the body ends a little after message_stop
        if self.end_body:
            writer.write(b"0\r\n\r\n")
            await writer.drain()


@asynccontextmanager
async def local_api(
    monkeypatch: pytest.MonkeyPatch, limit_s: float = 60
) -> AsyncIterator[tuple[LocalServer, ClaudeClient]]:
    local = LocalServer()
    server = await asyncio.start_server(local.handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    monkeypatch.setattr(claude, "API_URL", f"http://127.0.0.1:{port}")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    client = ClaudeClient()
    try:
        async with asyncio.timeout(limit_s):
            yield local, client
    finally:
        await client.aclose()
        server.close()


async def test_warm_up_and_answers_share_one_connection(
    monkeypatch: pytest.MonkeyPatch,
):
    async with local_api(monkeypatch) as (server, client):
        await client.warm_up(KEY, SONNET, PROMPT)
        for _ in range(3):
            assert (await collect(client))[0] == "ok"
        assert server.requests == [1, 1, 1, 1]


@pytest.mark.parametrize(("pause_s", "connections"), [(290, 1), (310, 2)])
async def test_connection_outlives_the_pause_between_questions(
    monkeypatch: pytest.MonkeyPatch, pause_s: float, connections: int
):
    skipped = 0.0
    clock = SimpleNamespace(monotonic=lambda: time.monotonic() + skipped)
    async with local_api(monkeypatch) as (server, client):
        await collect(client)
        monkeypatch.setattr("httpcore2._async.http11.time", clock)
        await collect(client)
        skipped = pause_s
        await collect(client)
        assert server.connections == connections


async def test_body_that_never_ends_does_not_hold_the_answer(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(claude, "BODY_END_TIMEOUT_S", 0.05)
    async with local_api(monkeypatch) as (server, client):
        server.end_body = False
        pieces = await collect(client)
        assert pieces[0] == "ok"
        assert isinstance(pieces[-1], LlmUsage)


async def test_connection_closed_by_the_server_while_idle_is_reopened(
    monkeypatch: pytest.MonkeyPatch,
):
    async with local_api(monkeypatch) as (server, client):
        await collect(client)
        server.writers[0].close()
        await server.writers[0].wait_closed()
        assert (await collect(client))[0] == "ok"
        assert server.requests == [1, 2]


async def test_connection_lost_as_it_is_reused_is_network(
    monkeypatch: pytest.MonkeyPatch,
):
    async with local_api(monkeypatch) as (server, client):
        await collect(client)
        server.hang_up_on_request = True
        err = await failure(client)
        assert err.kind == "network"
        assert err.retryable
        assert server.requests == [1, 1]
        server.hang_up_on_request = False
        assert (await collect(client))[0] == "ok"  # the retry gets a new connection
        assert server.requests == [1, 1, 2]


# --- how long a thorough answer may take (the same server, a skipping clock) ---

PING: list[Event] = [("ping", {})]
THINKING: list[Event] = block(
    0,
    {"type": "thinking", "thinking": "", "signature": ""},
    {"type": "signature_delta", "signature": "sig"},
)
SOLUTION = text_block("ok", index=1)


@asynccontextmanager
async def slow_api(
    monkeypatch: pytest.MonkeyPatch, *script: tuple[float, list[Event]]
) -> AsyncIterator[tuple[LocalServer, ClaudeClient]]:
    async with local_api(monkeypatch, limit_s=1000) as (server, client):
        await client.preload()  # its time limit is on the same clock
        server.clock = SkippingClock(monkeypatch)
        server.script = list(script)
        yield server, client


async def test_long_thinking_does_not_time_out(monkeypatch: pytest.MonkeyPatch):
    """The text of the thinking is not sent: a minute of it is an empty block and
    pings, which the SDK swallows."""
    async with slow_api(
        monkeypatch,
        (0, [START, *THINKING[:1]]),
        (20, PING),
        (40, PING),
        (40, [*THINKING[1:], *SOLUTION, *ending()]),
    ) as (_, client):
        assert (await collect(client, thorough=True))[0] == "ok"


async def test_pause_in_a_thorough_answer_does_not_time_out(
    monkeypatch: pytest.MonkeyPatch,
):
    async with slow_api(
        monkeypatch,
        (0, [START, *THINKING, *SOLUTION[:2]]),
        (40, PING),
        (40, [*SOLUTION[1:], *ending()]),
    ) as (_, client):
        assert (await collect(client, thorough=True))[:2] == ["ok", "ok"]


@pytest.mark.parametrize("sent", [[START], [START, *THINKING, *SOLUTION[:2]]])
async def test_silence_of_45_s_is_a_network_error(
    monkeypatch: pytest.MonkeyPatch, sent: list[Event]
):
    async with slow_api(monkeypatch, (0, sent), (46, [])) as (server, client):
        now = asyncio.get_running_loop().time
        start = now()
        err = await failure(client, thorough=True)
        assert 45 <= now() - start < 55
        assert err.kind == "network"
        assert err.debug == "answer: APITimeoutError"
        await server.dropped.wait()


async def test_pings_without_words_end_after_120_s(monkeypatch: pytest.MonkeyPatch):
    pings = [(40.0, PING)] * 2
    async with slow_api(monkeypatch, (0, [START]), *pings, (41, PING)) as (
        server,
        client,
    ):
        now = asyncio.get_running_loop().time
        start = now()
        err = await failure(client, thorough=True)
        assert err.kind == "network"
        assert err.debug == "answer: TimeoutError"
        assert 120 <= now() - start < 130
        await server.dropped.wait()


async def test_cancelling_a_thorough_request_drops_the_connection(
    monkeypatch: pytest.MonkeyPatch,
):
    async with slow_api(monkeypatch, (0, [START, *THINKING[:1]]), (20, PING)) as (
        server,
        client,
    ):
        reading = asyncio.create_task(collect(client, thorough=True))
        await server.played.wait()
        assert not server.dropped.is_set()
        reading.cancel()
        with pytest.raises(asyncio.CancelledError):
            await reading
        await server.dropped.wait()


# --- secrets -----------------------------------------------------------


async def test_key_and_texts_not_in_logs(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
):
    caplog.set_level(logging.DEBUG)
    secrets = (
        KEY,
        "SYSTEM-TEXT",
        "FILE-TEXT",
        "QUESTION-TEXT",
        "ANSWER-TEXT",
        "DETECT-TEXT",
        "PHRASE-TEXT",
        "VERDICT-TEXT",
        "SERVER-MESSAGE",
        "THINKING-TEXT",
        "PICTURE-OF-THE-SCREEN",
        base64.b64encode(b"PICTURE-OF-THE-SCREEN").decode(),
    )
    await collect(streaming([START, *text_block("ANSWER-TEXT"), *ending()]).client)
    verdict = classified('{"kind": "VERDICT-TEXT"}').client
    await verdict.classify(KEY, HAIKU, "DETECT-TEXT", "PHRASE-TEXT", SCHEMA)
    await replying(message()).client.warm_up(KEY, SONNET, PROMPT)
    picture = ImagePart("image/png", b"PICTURE-OF-THE-SCREEN")
    task = replace(PROMPT, images=(picture,))
    thoughts = block(
        0,
        {"type": "thinking", "thinking": "", "signature": ""},
        {"type": "thinking_delta", "thinking": "THINKING-TEXT"},
    )
    words = text_block("ANSWER-TEXT", index=1)
    solved = streaming([START, *thoughts, *words, *ending()])
    await collect(solved.client, prompt=task, thorough=True)
    cut = streaming([START, *thoughts, ("error", error_body("overloaded_error"))])
    with pytest.raises(LlmError) as unsolved:
        await collect(cut.client, prompt=task, thorough=True)
    encoded = base64.b64encode(picture.data).decode()
    for api in (solved, cut):  # they were really there
        assert encoded in api.requests[0].content.decode()

    errors = [
        unsolved.value,
        await failure(replying(error_body("invalid_request_error"), 400).client),
        await failure(
            streaming([START, ("error", error_body("overloaded_error"))]).client
        ),
        await failure(
            streaming([START, *text_block("ANSWER-TEXT"), *ending("refusal")]).client
        ),
    ]
    # no literals in these lines: a traceback quotes the source
    detector = classified('{"kind": "VERDICT-TEXT').client
    system, phrase = "DETECT-TEXT", "PHRASE-TEXT"
    with pytest.raises(LlmError) as info:
        await detector.classify(KEY, HAIKU, system, phrase, SCHEMA)
    errors.append(info.value)
    for err in errors:
        logging.getLogger("test").error("%s", err.debug, exc_info=err)

    assert "req_42" in caplog.text  # the log is useful...
    for secret in secrets:  # ...and says nothing it must not
        assert secret not in caplog.text


def test_importing_adapter_does_not_import_sdk():
    code = (
        "import sys; import suflyor_engine.adapters.llm.claude; "
        "print([m for m in ('anthropic', 'httpx2') if m in sys.modules])"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == "[]"
