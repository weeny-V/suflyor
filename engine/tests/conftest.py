from __future__ import annotations

import os
from pathlib import Path

import pytest

# No test may read or write the user's real keys, not even one that forgot to replace
# the key store. Engines started as a subprocess inherit this.
os.environ["PYTHON_KEYRING_BACKEND"] = "keyring.backends.null.Keyring"


@pytest.fixture(autouse=True)
def _own_data_folder(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Nor the user's real data folder."""
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
