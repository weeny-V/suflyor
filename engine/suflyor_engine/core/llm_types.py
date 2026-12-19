"""Language model interface shared by core and the LLM adapters. No external dependencies."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Any, Literal, Protocol

LlmErrorKind = Literal[
    "no_key",
    "bad_key",
    "no_balance",
    "rate_limit",
    "network",
    "overloaded",
    "refused",
    "bad_model",
    "rejected",
    "failed",
]

_RETRYABLE: frozenset[LlmErrorKind] = frozenset({"network", "overloaded"})
_BLOCKS_ANSWERS: frozenset[LlmErrorKind] = frozenset(
    {"no_key", "bad_key", "no_balance", "bad_model"}
)


class LlmError(Exception):
    """A model request failed. `debug` is for logs; adapters must not put the key,
    prompts, replies or provider messages in it."""

    def __init__(self, kind: LlmErrorKind, debug: str = "") -> None:
        super().__init__(f"{kind}: {debug}" if debug else kind)
        self.kind: LlmErrorKind = kind
        self.debug = debug

    @property
    def retryable(self) -> bool:
        """The same request may succeed if sent again soon."""
        return self.kind in _RETRYABLE

    @property
    def blocks_answers(self) -> bool:
        """Every request will fail until the user changes the key, balance or model."""
        return self.kind in _BLOCKS_ANSWERS


@dataclass(frozen=True)
class TextPart:
    text: str


@dataclass(frozen=True)
class ImagePart:
    media_type: Literal["image/jpeg", "image/png"]
    data: bytes


ContentPart = TextPart | ImagePart


@dataclass(frozen=True)
class Prompt:
    """`system` and `stable` repeat between requests and are cached by the provider;
    `images` and `volatile`, sent after them in this order, are new every time."""

    system: str
    stable: tuple[ContentPart, ...]
    volatile: str
    images: tuple[ImagePart, ...] = ()


@dataclass(frozen=True)
class LlmUsage:
    """Tokens of one request. `input` excludes the cached ones."""

    input: int
    cache_read: int
    cache_write: int
    output: int


@dataclass(frozen=True)
class LlmModel:
    """`thinking_off` is the request value that turns thinking off (None: cannot be
    turned off); `low_effort` - the model has levels of effort; `can_detect` - it can
    reply in a given JSON schema; `adaptive` - it can decide itself how much to think."""

    id: str
    name: str
    line: str | None
    thinking_off: Literal["disabled", "between_tools"] | None
    low_effort: bool
    can_detect: bool
    adaptive: bool


# Used until the real list has been fetched with the user's key.
DEFAULT_MODELS: tuple[LlmModel, ...] = (
    LlmModel(
        id="claude-sonnet-5-5",
        name="Claude Sonnet 5.5",
        line="sonnet",
        thinking_off="between_tools",
        low_effort=True,
        can_detect=True,
        adaptive=True,
    ),
    LlmModel(
        id="claude-opus-5-5",
        name="Claude Opus 5.5",
        line="opus",
        thinking_off=None,
        low_effort=True,
        can_detect=True,
        adaptive=True,
    ),
    LlmModel(
        id="claude-haiku-5-5",
        name="Claude Haiku 5.5",
        line="haiku",
        thinking_off="disabled",
        low_effort=True,
        can_detect=True,
        adaptive=True,
    ),
)


class LlmClient(Protocol):
    """Every method raises LlmError on failure and sends nothing twice by itself."""

    async def preload(self) -> None:
        """Get ready in advance; sends nothing. The first request does it otherwise.
        May raise anything: the requests will report what is wrong."""
        ...

    def answer(
        self, key: str, model: LlmModel, prompt: Prompt, thorough: bool = False
    ) -> AsyncGenerator[str | LlmUsage, None]:
        """Pieces of the answer text as they arrive, then one LlmUsage. Closing the
        generator or cancelling its reader drops the request. `thorough` - think first
        and answer at length: the first words may take a minute or two."""
        ...

    async def classify(
        self,
        key: str,
        model: LlmModel,
        system: str,
        user: str,
        schema: dict[str, Any],
        timeout_s: float = 2.5,
    ) -> dict[str, Any]:
        """A short reply in the given JSON schema, parsed."""
        ...

    async def warm_up(self, key: str, model: LlmModel, prompt: Prompt) -> LlmUsage:
        """Put the repeating part of `prompt` in the provider's cache."""
        ...

    async def list_models(self, key: str) -> list[LlmModel]: ...

    async def check_key(self, key: str) -> None:
        """Return normally if the key is accepted. Costs nothing."""
        ...

    async def aclose(self) -> None: ...
