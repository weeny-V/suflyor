"""What every parser of this package shares."""

from __future__ import annotations

from suflyor_engine.core.profile import MAX_TOKENS

# More characters than this are over MAX_TOKENS in any language.
MAX_CHARS = MAX_TOKENS * 7 // 2


# Why a file that is in a profile cannot be used.
FILE_PROBLEMS = frozenset(
    {"FILE_TOO_BIG", "FILE_UNSUPPORTED", "FILE_PASSWORD", "FILE_BROKEN", "FILE_EMPTY"}
)


class FileError(Exception):
    """The file cannot be used. `code` is the error code of the protocol; nothing
    from the file, its name included, is in the message."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code
