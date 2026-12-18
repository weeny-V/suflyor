import pydantic
import pytest

from suflyor_engine.server.protocol_models import Command, ErrorEvent, Event


def test_parses_record_start_with_label():
    cmd = Command.model_validate_json('{"type":"record.start","label":"ru-en"}')
    assert cmd.root.type == "record.start" and cmd.root.label == "ru-en"


def test_rejects_unknown_type():
    with pytest.raises(pydantic.ValidationError):
        Command.model_validate_json('{"type":"nope"}')


def test_error_event_roundtrip():
    raw = '{"type":"error","code":"AUDIO_SILENCE","details":{"device":"Наушники","seconds":10},"debug":"x"}'
    ev = Event.model_validate_json(raw).root
    assert isinstance(ev, ErrorEvent) and ev.details is not None
    assert ev.details.seconds == 10
