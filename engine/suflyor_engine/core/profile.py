"""Profile model: what the user keeps for the call (files, note, mode). No external dependencies."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

from suflyor_engine.core.llm_types import ContentPart

Mode = Literal["all", "only_me"]

WARN_TOKENS = 150_000
MAX_TOKENS = 500_000


@dataclass(frozen=True)
class ProfileFile:
    """`problem` is an error code when the file could not be read; such a file is
    kept in the list but never reaches the prompt."""

    id: str
    name: str
    tokens: int
    images: int
    problem: str | None


@dataclass(frozen=True)
class Profile:
    id: str
    name: str
    note: str
    mode: Mode
    names: tuple[str, ...]
    answer_model: str | None
    files: tuple[ProfileFile, ...]

    @property
    def tokens(self) -> int:
        """Tokens the files add to every prompt (files with a problem add none)."""
        return sum(f.tokens for f in self.files if f.problem is None)


@dataclass(frozen=True)
class Document:
    name: str
    parts: tuple[ContentPart, ...]


@dataclass(frozen=True)
class ActiveProfile:
    """A profile with its parsed files. `documents[i]` belongs to `profile.files[i]`."""

    profile: Profile
    documents: tuple[Document, ...]

    def __post_init__(self) -> None:
        if len(self.documents) != len(self.profile.files):
            raise ValueError("documents must match profile.files one to one")

    @property
    def usable_documents(self) -> tuple[Document, ...]:
        """Documents that go into the prompt. The answer's source number N (from 1)
        is `usable_documents[N - 1]`."""
        return tuple(
            d
            for d, f in zip(self.documents, self.profile.files, strict=True)
            if f.problem is None
        )


def estimate_tokens(text: str) -> int:
    """About 3.5 ASCII characters or 2 other characters per token (rounded up)."""
    ascii_chars = sum(1 for c in text if ord(c) < 128)
    other = len(text) - ascii_chars
    # ceil(ascii / 3.5 + other / 2) in whole numbers
    return -(-(4 * ascii_chars + 7 * other) // 14)


def image_tokens(w: int, h: int) -> int:
    """Tokens of an image of w x h pixels: 28 x 28 pixel tiles."""
    return math.ceil(w / 28) * math.ceil(h / 28)
