"""Providers wrapped so that their use tells whether the key works.

The wrappers change nothing in what passes through them. Only two outcomes count: the
provider has accepted the key, or has refused it as a key (the kind "bad_key").

A key is accepted once for a session or an answer, when it begins. What comes later in
it proves nothing new: the key may have been revoked or replaced meanwhile.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from contextlib import aclosing
from typing import Any

from suflyor_engine.core.llm_types import (
    LlmClient,
    LlmError,
    LlmModel,
    LlmUsage,
    Prompt,
)
from suflyor_engine.core.model_access import PROVIDER as CLAUDE
from suflyor_engine.core.stt_types import (
    SttConnect,
    SttEndpoint,
    SttError,
    SttStream,
    SttUpdate,
)

# An `SttConnect` that also takes the call languages: `connector(key, languages=...)`.
SttConnector = Callable[..., Awaitable[SttStream]]

Used = Callable[[str, str, bool], None]  # provider, key, whether it works
Checked = Callable[[str, str, bool], Awaitable[None]]

# These may refuse the key in the first message after the connection has opened:
# only the first event proves that it works.
REFUSE_AFTER_OPENING = frozenset({"soniox"})


def watched_connect(provider: str, connect: SttConnect, used: Used) -> SttConnect:
    async def watched(key: str) -> SttStream:
        try:
            stream = await connect(key)
        except SttError as e:
            if e.kind == "bad_key":
                used(provider, key, False)
            raise
        proven = provider not in REFUSE_AFTER_OPENING
        if proven:
            used(provider, key, True)
        return _WatchedStream(stream, lambda ok: used(provider, key, ok), proven)

    return watched


class _WatchedStream:
    def __init__(
        self, stream: SttStream, used: Callable[[bool], None], proven: bool
    ) -> None:
        self._stream = stream
        self._used = used
        self._proven = proven  # it has been told that the key works

    async def send(self, pcm: bytes) -> None:
        await self._stream.send(pcm)

    async def events(self) -> AsyncIterator[SttUpdate | SttEndpoint]:
        try:
            async for event in self._stream.events():
                if not self._proven:
                    self._proven = True
                    self._used(True)
                yield event
        except SttError as e:
            if e.kind == "bad_key":
                self._used(False)
            raise

    async def finish(self) -> None:
        await self._stream.finish()

    async def close(self) -> None:
        await self._stream.close()


class WatchedLlm:
    """An `LlmClient`. `checked` is told about `check_key`, `used` about the rest."""

    def __init__(self, llm: LlmClient, used: Used, checked: Checked) -> None:
        self._llm = llm
        self._used = used
        self._checked = checked

    async def preload(self) -> None:
        await self._llm.preload()

    async def answer(
        self, key: str, model: LlmModel, prompt: Prompt, thorough: bool = False
    ) -> AsyncGenerator[str | LlmUsage, None]:
        proven = False
        try:
            async with aclosing(
                self._llm.answer(key, model, prompt, thorough)
            ) as reply:
                async for piece in reply:
                    if not proven:
                        proven = True
                        self._used(CLAUDE, key, True)
                    yield piece
        except LlmError as e:
            self._failed(key, e)
            raise

    async def classify(
        self,
        key: str,
        model: LlmModel,
        system: str,
        user: str,
        schema: dict[str, Any],
        timeout_s: float = 2.5,
    ) -> dict[str, Any]:
        return await self._watch(
            key, self._llm.classify(key, model, system, user, schema, timeout_s)
        )

    async def warm_up(self, key: str, model: LlmModel, prompt: Prompt) -> LlmUsage:
        return await self._watch(key, self._llm.warm_up(key, model, prompt))

    async def list_models(self, key: str) -> list[LlmModel]:
        return await self._watch(key, self._llm.list_models(key))

    async def check_key(self, key: str) -> None:
        try:
            await self._llm.check_key(key)
        except LlmError as e:
            if e.kind == "bad_key":
                await self._checked(CLAUDE, key, False)
            raise
        await self._checked(CLAUDE, key, True)

    async def aclose(self) -> None:
        await self._llm.aclose()

    async def _watch[T](self, key: str, request: Awaitable[T]) -> T:
        try:
            result = await request
        except LlmError as e:
            self._failed(key, e)
            raise
        self._used(CLAUDE, key, True)
        return result

    def _failed(self, key: str, error: LlmError) -> None:
        if error.kind == "bad_key":
            self._used(CLAUDE, key, False)
