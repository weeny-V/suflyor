"""Settings file (%APPDATA%\\Suflyor\\settings.json). Never holds API keys."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

from suflyor_engine.adapters.storage.locks import retry_locked

log = logging.getLogger(__name__)

_PROVIDERS = ("soniox", "gladia")
# Canonical order: the order the languages are stored and sent to a provider in.
STT_LANGUAGES = ("ru", "uk", "en")
_OVERLAY_SIZES = ("small", "medium", "large")


@dataclass
class Settings:
    stt_provider: str = "gladia"
    stt_languages: list[str] = field(default_factory=lambda: list(STT_LANGUAGES))
    answer_model: str = "claude-sonnet-5-5"
    detector_model: str = "claude-haiku-5-5"
    overlay_size: str = "medium"
    active_profile: str | None = None  # profile id


def _can_be_sent(text: str) -> bool:
    """JSON allows half of a surrogate pair in a string, UTF-8 does not."""
    try:
        text.encode()
    except UnicodeEncodeError:
        return False
    return True


class SettingsNotSaved(Exception):
    """The file could not be written; the settings are as they were."""


class SettingsStore:
    def __init__(self, path: Path) -> None:
        self._path = path

    def load(self) -> Settings:
        try:
            raw = retry_locked(lambda: self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return Settings()
        except OSError as e:  # its text has the path, and that the user's name
            log.warning(
                "cannot read settings, using defaults: %s: %s",
                type(e).__name__,
                e.strerror,
            )
            return Settings()
        try:
            data = json.loads(raw)
        except ValueError:
            log.warning("settings file is corrupt, using defaults")
            return Settings()
        if not isinstance(data, dict):
            log.warning("settings file has unexpected shape, using defaults")
            return Settings()
        settings = Settings()
        provider = data.get("stt_provider")
        if provider in _PROVIDERS:
            settings.stt_provider = provider
        elif provider is not None:
            log.warning("unknown stt_provider in settings, using default")
        languages = data.get("stt_languages")
        if languages is not None:
            if (
                isinstance(languages, list)
                and languages
                and all(isinstance(x, str) and x in STT_LANGUAGES for x in languages)
                and len(set(languages)) == len(languages)
            ):
                settings.stt_languages = [x for x in STT_LANGUAGES if x in languages]
            else:
                log.warning("bad stt_languages in settings, using default")
        for name in ("answer_model", "detector_model", "active_profile"):
            value = data.get(name)
            if isinstance(value, str) and value and _can_be_sent(value):
                setattr(settings, name, value)
            elif value is not None:
                log.warning("bad %s in settings, using default", name)
        size = data.get("overlay_size")
        if size in _OVERLAY_SIZES:
            settings.overlay_size = size
        elif size is not None:
            log.warning("unknown overlay_size in settings, using default")
        return settings

    def save(self, s: Settings) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_name(self._path.name + ".tmp")
        tmp.write_text(json.dumps(asdict(s), indent=2), encoding="utf-8")
        retry_locked(lambda: os.replace(tmp, self._path))
