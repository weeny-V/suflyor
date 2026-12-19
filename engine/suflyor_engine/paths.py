"""Locations of application data under %APPDATA%\\Suflyor."""

from __future__ import annotations

import os
from pathlib import Path


def data_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    path = Path(base) / "Suflyor"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _sub(name: str) -> Path:
    path = data_dir() / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def recordings_dir() -> Path:
    return _sub("recordings")


def logs_dir() -> Path:
    return _sub("logs")


def profiles_dir() -> Path:
    return _sub("profiles")


def settings_file() -> Path:
    return data_dir() / "settings.json"
