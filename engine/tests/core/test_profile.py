import pytest

from suflyor_engine.core.llm_types import TextPart
from suflyor_engine.core.profile import (
    ActiveProfile,
    Document,
    Profile,
    ProfileFile,
    estimate_tokens,
    image_tokens,
)


def file(id: str, tokens: int = 10, problem: str | None = None) -> ProfileFile:
    return ProfileFile(
        id=id, name=f"{id}.txt", tokens=tokens, images=0, problem=problem
    )


def profile(*files: ProfileFile) -> Profile:
    return Profile("p", "P", "", "all", (), None, files)


def test_token_estimate_cyrillic_vs_latin():
    assert estimate_tokens("a" * 700) == 200
    assert estimate_tokens("ж" * 400) == 200
    assert estimate_tokens("") == 0
    assert estimate_tokens("a") == 1


def test_image_tokens():
    assert image_tokens(1109, 1568) == 2240
    assert image_tokens(28, 28) == 1
    assert image_tokens(29, 28) == 2


def test_profile_tokens_ignore_files_with_a_problem():
    p = profile(file("a", 100), file("b", 5, problem="FILE_BROKEN"), file("c", 50))
    assert p.tokens == 150


def test_usable_documents_leave_out_files_with_a_problem():
    docs = tuple(Document(f"{n}.txt", (TextPart(n),)) for n in "abc")
    active = ActiveProfile(
        profile(file("a"), file("b", problem="FILE_BROKEN"), file("c")), docs
    )
    assert [d.name for d in active.usable_documents] == ["a.txt", "c.txt"]


def test_documents_must_match_files():
    with pytest.raises(ValueError):
        ActiveProfile(profile(file("a")), ())
