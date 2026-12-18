import json

import pydantic
import pytest

from suflyor_engine.server.protocol_models import (
    Command,
    ErrorEvent,
    Event,
    SttStateEvent,
    TranscriptFinalEvent,
    TranscriptPartialEvent,
)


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


def test_transcript_final_roundtrip():
    raw = (
        '{"type":"transcript.final","source":"them","id":1,"text":"привет",'
        '"lang":null,"start_ms":0,"end_ms":900}'
    )
    ev = Event.model_validate_json(raw).root
    assert isinstance(ev, TranscriptFinalEvent)
    assert ev.source.root == "them" and ev.id == 1 and ev.lang is None
    assert json.loads(ev.model_dump_json())["lang"] is None


def test_keys_set_rejects_unknown_provider():
    with pytest.raises(pydantic.ValidationError):
        Command.model_validate_json(
            '{"type":"keys.set","provider":"assemblyai","key":"k"}'
        )


def test_stt_state_retry_optional():
    plain = Event.model_validate_json(
        '{"type":"stt.state","source":"them","state":"live","provider":"soniox"}'
    ).root
    retry = Event.model_validate_json(
        '{"type":"stt.state","source":"them","state":"reconnecting","provider":null,"retry_in_s":5}'
    ).root
    assert isinstance(plain, SttStateEvent) and plain.retry_in_s is None
    assert isinstance(retry, SttStateEvent) and retry.retry_in_s == 5


def test_source_me_is_valid():
    ev = Event.model_validate_json(
        '{"type":"transcript.partial","source":"me","text":"hi","lang":"en"}'
    ).root
    assert isinstance(ev, TranscriptPartialEvent) and ev.source.root == "me"
