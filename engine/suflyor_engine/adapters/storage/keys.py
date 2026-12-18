"""API key storage: Windows Credential Manager via keyring. Key values are never logged."""

from __future__ import annotations

import keyring
from keyring.errors import PasswordDeleteError

SERVICE = "Suflyor"


class KeyringKeyStore:
    """Keys live in Credential Manager: service "Suflyor", username = provider id."""

    def get(self, provider: str) -> str | None:
        return keyring.get_password(SERVICE, provider)

    def set(self, provider: str, key: str) -> None:
        if not key:
            self.delete(provider)
            return
        keyring.set_password(SERVICE, provider, key)

    def delete(self, provider: str) -> None:
        try:
            keyring.delete_password(SERVICE, provider)
        except PasswordDeleteError:
            pass  # already absent


class MemoryKeyStore:
    """In-memory store for tests."""

    def __init__(self) -> None:
        self._keys: dict[str, str] = {}

    def get(self, provider: str) -> str | None:
        return self._keys.get(provider)

    def set(self, provider: str, key: str) -> None:
        if not key:
            self.delete(provider)
            return
        self._keys[provider] = key

    def delete(self, provider: str) -> None:
        self._keys.pop(provider, None)
