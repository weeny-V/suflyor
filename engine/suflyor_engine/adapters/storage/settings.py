"""Settings file (%APPDATA%\\Suflyor\\settings.json). Never holds API keys."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

_PROVIDERS = ("soniox", "gladia")
# Canonical order: the order the languages are stored and sent to a provider in.
STT_LANGUAGES = ("ru", "uk", "en")


@dataclass
class Settings:
    stt_provider: str = "gladia"
    stt_languages: list[str] = field(default_factory=lambda: list(STT_LANGUAGES))


class SettingsStore:
    def __init__(self, path: Path) -> None:
        self._path = path

    def load(self) -> Settings:
        try:
            raw = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return Settings()
        except OSError as e:
            log.warning("cannot read settings, using defaults: %s", e)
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
        return settings

    def save(self, s: Settings) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_name(self._path.name + ".tmp")
        tmp.write_text(json.dumps(asdict(s), indent=2), encoding="utf-8")
        os.replace(tmp, self._path)
