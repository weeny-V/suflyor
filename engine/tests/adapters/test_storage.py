from __future__ import annotations

import json
import logging
import msvcrt
import threading
import time
from pathlib import Path

import keyring
import pytest
from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError

from suflyor_engine.adapters.storage.keys import KeyringKeyStore, MemoryKeyStore
from suflyor_engine.adapters.storage.settings import (
    KeyVerdict,
    Settings,
    SettingsFileDamaged,
    SettingsStore,
)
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


def test_settings_default_languages_are_all_three():
    assert Settings().stt_languages == ["ru", "uk", "en"]


def test_settings_default_languages_are_not_shared_between_instances():
    a, b = Settings(), Settings()
    a.stt_languages.remove("ru")
    assert b.stt_languages == ["ru", "uk", "en"]


def test_settings_languages_roundtrip(tmp_path: Path):
    store = SettingsStore(tmp_path / "settings.json")
    store.save(Settings(stt_languages=["uk", "en"]))
    assert store.load().stt_languages == ["uk", "en"]


def test_settings_old_file_without_languages_gets_default(tmp_path: Path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"stt_provider": "soniox"}), encoding="utf-8")
    loaded = SettingsStore(path).load()
    assert loaded.stt_provider == "soniox"
    assert loaded.stt_languages == ["ru", "uk", "en"]


def test_settings_languages_are_stored_in_canonical_order(tmp_path: Path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"stt_languages": ["en", "uk"]}), encoding="utf-8")
    assert SettingsStore(path).load().stt_languages == ["uk", "en"]


@pytest.mark.parametrize(
    "bad", [[], ["de"], ["uk", "uk"], ["uk", 1], "uk", {"uk": 1}, 5, ["ru", "fr"]]
)
def test_settings_bad_languages_fall_back_to_default(
    tmp_path: Path, caplog, bad: object
):
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps({"stt_provider": "soniox", "stt_languages": bad}), encoding="utf-8"
    )
    with caplog.at_level(logging.WARNING):
        loaded = SettingsStore(path).load()
    assert loaded.stt_languages == ["ru", "uk", "en"]
    assert loaded.stt_provider == "soniox"  # the rest of the file still counts
    assert any(r.levelno == logging.WARNING for r in caplog.records)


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


def test_settings_old_file_loads_with_defaults(tmp_path: Path):
    """A file saved before stage 3 has none of the new fields."""
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps({"stt_provider": "soniox", "stt_languages": ["uk"]}),
        encoding="utf-8",
    )
    assert SettingsStore(path).load() == Settings(
        stt_provider="soniox",
        stt_languages=["uk"],
        answer_model="claude-sonnet-5-5",
        detector_model="claude-haiku-5-5",
        overlay_size="medium",
        active_profile=None,
    )


def test_settings_without_screen_model_use_sonnet(tmp_path: Path):
    """A file saved before stage 4; the model of the answers does not matter."""
    path = tmp_path / "settings.json"
    path.write_text('{"answer_model": "claude-haiku-5-5"}', encoding="utf-8")
    assert SettingsStore(path).load().screen_model == "claude-sonnet-5-5"


def test_settings_stage3_roundtrip(tmp_path: Path):
    store = SettingsStore(tmp_path / "settings.json")
    settings = Settings(
        answer_model="claude-opus-5-5",
        detector_model="claude-sonnet-5-5",
        screen_model="claude-opus-5-5",
        overlay_size="large",
        active_profile="0" * 32,
    )
    store.save(settings)
    assert store.load() == settings


@pytest.mark.parametrize(
    "bad",
    [
        {"answer_model": 5},
        {"answer_model": ""},
        {"detector_model": None},
        {"overlay_size": "huge"},
        {"overlay_size": ["large"]},
        {"active_profile": 1},
        {"answer_model": "\ud800"},  # cannot be sent to the clients
        {"detector_model": "x\udc00"},
        {"screen_model": 5},
        {"screen_model": "\ud800"},
        {"active_profile": "\ud800"},
    ],
)
def test_settings_bad_stage3_fields_fall_back_to_default(
    tmp_path: Path, bad: dict[str, object]
):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"stt_provider": "soniox", **bad}), encoding="utf-8")
    assert SettingsStore(path).load() == Settings(stt_provider="soniox")


# --- a settings file held by another program --------------------------------


def test_settings_save_waits_out_a_short_lock(tmp_path: Path):
    path = tmp_path / "settings.json"
    store = SettingsStore(path)
    store.save(Settings(overlay_size="small"))
    handle = path.open("rb")  # an open file cannot be replaced
    timer = threading.Timer(0.1, handle.close)
    timer.start()
    try:
        store.save(Settings(overlay_size="large"))
    finally:
        timer.join()
    assert store.load().overlay_size == "large"
    assert list(tmp_path.iterdir()) == [path]


def test_settings_load_waits_out_a_short_lock(tmp_path: Path):
    path = tmp_path / "settings.json"
    store = SettingsStore(path)
    store.save(Settings(overlay_size="large"))
    handle = path.open("rb+")
    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)  # nobody else can read it
    timer = threading.Timer(0.1, handle.close)
    timer.start()
    try:
        assert store.load().overlay_size == "large"
    finally:
        timer.join()


def test_missing_settings_are_not_waited_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    pauses: list[float] = []
    monkeypatch.setattr(time, "sleep", pauses.append)
    assert SettingsStore(tmp_path / "settings.json").load() == Settings()
    assert pauses == []


def test_unreadable_settings_are_logged_without_the_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog
):
    """The path holds the name of the Windows user."""
    pauses: list[float] = []
    monkeypatch.setattr(time, "sleep", pauses.append)
    path = tmp_path / "settings.json"
    path.mkdir()  # reading it is refused for good
    assert SettingsStore(path).load() == Settings()
    assert 0 < sum(pauses) < 1
    assert "PermissionError: Permission denied" in caplog.text
    assert tmp_path.name not in caplog.text


# --- what the providers said about the keys --------------------------------

GOOD = KeyVerdict(ok=True, at=1766140000)
REFUSED = KeyVerdict(ok=False, at=1766150000)


def test_key_verdicts_roundtrip(tmp_path: Path):
    store = SettingsStore(tmp_path / "settings.json")
    settings = Settings(key_verdicts={"gladia": GOOD, "anthropic": REFUSED})
    store.save(settings)
    assert store.load() == settings


@pytest.mark.parametrize(
    "bad",
    [
        {"ok": "yes", "at": 1766140000},
        {"ok": 1, "at": 1766140000},
        {"ok": True},
        {"ok": True, "at": "today"},
        {"ok": True, "at": True},
        {"ok": True, "at": -1},
        {"ok": True, "at": 10**15},
        {"ok": True, "at": 1.5},
        None,
        [],
    ],
)
def test_a_damaged_key_verdict_is_ignored_alone(tmp_path: Path, bad: object):
    path = tmp_path / "settings.json"
    verdicts = {"soniox": bad, "gladia": {"ok": True, "at": 1766140000}, "x": {}}
    path.write_text(
        json.dumps({"stt_provider": "soniox", "key_verdicts": verdicts}), "utf-8"
    )
    assert SettingsStore(path).load() == Settings(
        stt_provider="soniox", key_verdicts={"gladia": GOOD}
    )


@pytest.mark.parametrize("bad", [5, "x", [], None])
def test_damaged_key_verdicts_do_not_cost_the_settings(tmp_path: Path, bad: object):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"overlay_size": "large", "key_verdicts": bad}), "utf-8")
    assert SettingsStore(path).load() == Settings(overlay_size="large")


def test_saving_key_verdicts_leaves_the_rest_of_the_file_alone(tmp_path: Path):
    path = tmp_path / "settings.json"
    path.write_text('{"overlay_size": "large", "future": 1}', encoding="utf-8")
    store = SettingsStore(path)
    store.save_key_verdicts({"gladia": GOOD})
    assert json.loads(path.read_text("utf-8")) == {
        "overlay_size": "large",
        "future": 1,
        "key_verdicts": {"gladia": {"ok": True, "at": 1766140000}},
    }
    store.save_key_verdicts({})
    assert store.load() == Settings(overlay_size="large")
    assert list(tmp_path.iterdir()) == [path]


def test_key_verdicts_are_saved_without_a_settings_file(tmp_path: Path):
    store = SettingsStore(tmp_path / "Suflyor" / "settings.json")
    store.save_key_verdicts({"gladia": GOOD})
    assert store.load() == Settings(key_verdicts={"gladia": GOOD})


@pytest.mark.parametrize("damaged", [b"{not json", b"[1]", b"\xff\xfe{"])
def test_saving_key_verdicts_never_replaces_a_damaged_file(
    tmp_path: Path, damaged: bytes
):
    """The engine does it by itself: what the user might still rescue must stay."""
    path = tmp_path / "settings.json"
    path.write_bytes(damaged)
    with pytest.raises(SettingsFileDamaged):
        SettingsStore(path).save_key_verdicts({"gladia": GOOD})
    assert path.read_bytes() == damaged
