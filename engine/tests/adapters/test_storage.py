from __future__ import annotations

import json
import logging
from pathlib import Path

import keyring
import pytest
from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError

from suflyor_engine.adapters.storage.keys import KeyringKeyStore, MemoryKeyStore
from suflyor_engine.adapters.storage.settings import Settings, SettingsStore
from suflyor_engine.paths import settings_file


class _DictBackend(KeyringBackend):
    priority = 1  # type: ignore[assignment]

    def __init__(self) -> None:
        super().__init__()
        self.data: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.data.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.data[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        if (service, username) not in self.data:
            raise PasswordDeleteError("missing")
        del self.data[(service, username)]


@pytest.fixture
def backend():
    previous = keyring.get_keyring()
    b = _DictBackend()
    keyring.set_keyring(b)
    yield b
    keyring.set_keyring(previous)


def test_memory_keystore_set_get_delete():
    s = MemoryKeyStore()
    assert s.get("soniox") is None
    s.set("soniox", "k1")
    assert s.get("soniox") == "k1"
    s.delete("soniox")
    assert s.get("soniox") is None
    s.delete("soniox")  # missing: no error


def test_keyring_store_uses_service_name(backend):
    s = KeyringKeyStore()
    s.set("soniox", "secret")
    assert keyring.get_password("Suflyor", "soniox") == "secret"
    assert s.get("soniox") == "secret"
    assert s.get("gladia") is None
    s.delete("soniox")
    assert keyring.get_password("Suflyor", "soniox") is None
    s.delete("soniox")  # missing: no error


def test_keyring_store_empty_key_deletes(backend):
    s = KeyringKeyStore()
    s.set("gladia", "x")
    s.set("gladia", "")
    assert s.get("gladia") is None


def test_settings_default_when_missing(tmp_path: Path):
    assert SettingsStore(tmp_path / "settings.json").load() == Settings()


def test_settings_default_provider_is_gladia():
    # User decision 2026-12-18: Gladia is the default until Soniox is topped up.
    assert Settings().stt_provider == "gladia"


def test_settings_roundtrip(tmp_path: Path):
    store = SettingsStore(tmp_path / "settings.json")
    store.save(Settings(stt_provider="soniox"))
    assert store.load().stt_provider == "soniox"


def test_settings_corrupt_file_falls_back_to_default(tmp_path: Path, caplog):
    path = tmp_path / "settings.json"
    path.write_text("{not json", encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        assert SettingsStore(path).load() == Settings()
    assert any(r.levelno == logging.WARNING for r in caplog.records)


def test_settings_tolerates_unknown_and_invalid_fields(tmp_path: Path):
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps({"stt_provider": "soniox", "future": 1}), encoding="utf-8"
    )
    assert SettingsStore(path).load().stt_provider == "soniox"
    path.write_text(json.dumps({"stt_provider": "nope"}), encoding="utf-8")
    assert SettingsStore(path).load() == Settings()
    path.write_text("[1, 2]", encoding="utf-8")
    assert SettingsStore(path).load() == Settings()


def test_settings_never_contains_keys(tmp_path: Path):
    keys = MemoryKeyStore()
    keys.set("soniox", "TOP-SECRET-KEY")
    path = tmp_path / "settings.json"
    SettingsStore(path).save(Settings())
    assert "TOP-SECRET-KEY" not in path.read_text(encoding="utf-8")
    assert list(tmp_path.iterdir()) == [path]  # no temp file left behind


def test_settings_file_path(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert settings_file() == tmp_path / "Suflyor" / "settings.json"
