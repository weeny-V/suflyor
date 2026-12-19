"""Helpers for putting speech and user text into prompts."""

from __future__ import annotations


def escape_tags(text: str) -> str:
    """Nothing in user, speech or file text may open or close one of our tags."""
    return text.replace("<", "&lt;")


def one_line(text: str) -> str:
    """Escaped speech or a name on a single line: nothing in it can start a new
    "me:" / "them:" line. Not for document or note text, which keep their layout."""
    return " ".join(escape_tags(text).split())
