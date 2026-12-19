"""What every parser of this package shares."""

from __future__ import annotations

from suflyor_engine.core.profile import MAX_TOKENS

# More characters than this are over MAX_TOKENS in any language.
MAX_CHARS = MAX_TOKENS * 7 // 2


class FileError(Exception):
    """The file cannot be used. `code` is the error code of the protocol; nothing
    from the file, its name included, is in the message."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code
