"""What every part of the server needs to talk to the clients."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, RootModel, ValidationError

from suflyor_engine.core.transcript import Utterance
from suflyor_engine.server.protocol_models import (
    ErrorCode,
    ErrorDetails,
    ErrorEvent,
    TranscriptFinalEvent,
)

# Sends an event to every client, or only to the one whose command is being handled.
Send = Callable[[BaseModel], None]


def _plain(value: Any) -> Any:
    """JSON-ready data: optional fields that are None are omitted, required
    nullable ones (audio.state `device`, stt.state `provider`, `lang`) stay null."""
    if isinstance(value, RootModel):
        return _plain(value.root)
    if isinstance(value, BaseModel):
        out: dict[str, Any] = {}
        for name, info in type(value).model_fields.items():
            v = getattr(value, name)
            if v is None and not info.is_required():
                continue
            out[name] = _plain(v)
        return out
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


def dump(event: BaseModel) -> str:
    return json.dumps(_plain(event), ensure_ascii=False)


def make_error(code: str, debug: str, details: dict | None = None) -> ErrorEvent:
    return ErrorEvent(
        type="error",
        code=ErrorCode(code),  # type: ignore[arg-type]
        details=ErrorDetails.model_validate(details) if details else None,
        debug=debug,
    )


def validation_debug(e: ValidationError) -> str:
    """Where and why a command is invalid, without echoing its values (a key, say)."""
    parts = [
        f"{'.'.join(str(x) for x in err['loc']) or 'message'}: {err['msg']}"
        for err in e.errors(include_input=False, include_url=False)
    ]
    return f"invalid message: {'; '.join(parts)}"[:300]


def final_event(u: Utterance) -> TranscriptFinalEvent:
    return TranscriptFinalEvent.model_validate(
        {
            "type": "transcript.final",
            "source": u.source,
            "id": u.id,
            "text": u.text,
            "lang": u.lang,
            "start_ms": u.start_ms,
            "end_ms": u.end_ms,
        }
    )
