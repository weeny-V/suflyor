"""Helpers for putting speech and user text into prompts."""

from __future__ import annotations


def escape_tags(text: str) -> str:
    """Nothing in user, speech or file text may open or close one of our tags."""
    return text.replace("<", "&lt;")
