import json

import pydantic
import pytest

from suflyor_engine.server.protocol_models import (
    AnswerHistoryEvent,
    AnswerStartedEvent,
    Command,
    ErrorEvent,
    Event,
    KeysSetCommand,
    KeysStateEvent,
    ProfilesSaveCommand,
    ProfilesStateEvent,
    QuestionSkippedEvent,
    ScreenSolveCommand,
    SettingsSetCommand,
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


def test_answer_started_roundtrip():
    raw = (
        '{"type":"answer.started","id":3,"kind":"speech","utterance_ids":[4,5],"question":"Что такое ACID?",'
        '"lang":"ru","forced":false,"replaces":null}'
    )
    ev = Event.model_validate_json(raw).root
    assert isinstance(ev, AnswerStartedEvent)
    assert ev.utterance_ids == [4, 5] and ev.replaces is None and ev.lang.root == "ru"
    assert json.loads(ev.model_dump_json())["replaces"] is None


def _profiles_save(**over: object) -> str:
    cmd: dict[str, object] = {
        "type": "profiles.save",
        "id": None,
        "name": "Backend",
        "note": "",
        "mode": "all",
        "names": [],
        "answer_model": None,
    }
    return json.dumps(cmd | over)


def test_profiles_save_accepts_valid_and_null_id():
    cmd = Command.model_validate_json(_profiles_save()).root
    assert isinstance(cmd, ProfilesSaveCommand) and cmd.id is None
    Command.model_validate_json(_profiles_save(name="x" * 80, note="n" * 4000))
    Command.model_validate_json(_profiles_save(names=["n" * 40] * 10))


@pytest.mark.parametrize(
    "over",
    [
        {"name": ""},
        {"name": "x" * 81},
        {"note": "n" * 4001},
        {"names": ["a"] * 11},
        {"names": ["n" * 41]},
        {"mode": "everyone"},
    ],
)
def test_profiles_save_limits(over):
    with pytest.raises(pydantic.ValidationError):
        Command.model_validate_json(_profiles_save(**over))


def test_profiles_add_file_name_limit():
    ok = {"type": "profiles.add_file", "id": "p", "name": "a" * 255, "data": "QQ=="}
    Command.model_validate_json(json.dumps(ok))
    with pytest.raises(pydantic.ValidationError):
        Command.model_validate_json(json.dumps(ok | {"name": "a" * 256}))


def test_keys_set_accepts_anthropic():
    cmd = Command.model_validate_json(
        '{"type":"keys.set","provider":"anthropic","key":"k"}'
    ).root
    assert isinstance(cmd, KeysSetCommand) and cmd.provider.root == "anthropic"
    Command.model_validate_json('{"type":"keys.check","provider":"anthropic"}')


def test_transcript_provider_stays_stt_only():
    with pytest.raises(pydantic.ValidationError):
        Command.model_validate_json(
            '{"type":"settings.set","stt_provider":"anthropic"}'
        )


def test_settings_set_new_fields():
    cmd = Command.model_validate_json(
        '{"type":"settings.set","answer_model":"claude-sonnet-5-5",'
        '"detector_model":"claude-haiku-5-5","overlay_size":"large"}'
    ).root
    assert isinstance(cmd, SettingsSetCommand)
    assert cmd.overlay_size is not None and cmd.overlay_size.root == "large"
    with pytest.raises(pydantic.ValidationError):
        Command.model_validate_json('{"type":"settings.set","overlay_size":"huge"}')


def test_skip_reason_enum():
    ok = '{"type":"question.skipped","utterance_id":1,"reason":"%s","addressee":%s}'
    for reason in ("not_question", "other_person", "check_failed"):
        Event.model_validate_json(ok % (reason, "null"))
    named = Event.model_validate_json(ok % ("other_person", '"Анна"')).root
    assert isinstance(named, QuestionSkippedEvent) and named.addressee == "Анна"
    with pytest.raises(pydantic.ValidationError):
        Event.model_validate_json(ok % ("boring", "null"))


def test_new_error_codes_exist():
    for code in ("LLM_NO_KEY", "LLM_REJECTED", "NOTHING_TO_ANSWER", "FILE_PASSWORD"):
        ErrorEvent.model_validate({"type": "error", "code": code, "debug": ""})
    ev = ErrorEvent.model_validate(
        {
            "type": "error",
            "code": "FILE_BROKEN",
            "details": {"file": "cv.pdf", "provider": "anthropic"},
            "debug": "",
        }
    )
    assert ev.details is not None and ev.details.file == "cv.pdf"


def test_profiles_state_roundtrip():
    raw = {
        "type": "profiles.state",
        "active_id": None,
        "items": [
            {
                "id": "p1",
                "name": "Backend",
                "note": "",
                "mode": "only_me",
                "names": ["Влад"],
                "answer_model": None,
                "tokens": 120,
                "files": [
                    {
                        "id": "f1",
                        "name": "cv.pdf",
                        "tokens": 120,
                        "images": 0,
                        "problem": None,
                    },
                    {
                        "id": "f2",
                        "name": "x.pdf",
                        "tokens": 0,
                        "images": 0,
                        "problem": "FILE_PASSWORD",
                    },
                ],
            }
        ],
    }
    ev = Event.model_validate(raw).root
    assert isinstance(ev, ProfilesStateEvent)
    assert ev.items[0].files[1].problem is not None


def test_answer_history_and_state_events():
    Event.model_validate_json(
        '{"type":"answer.history","items":[{"id":1,"kind":"speech","question":"q","lang":"en","start":"",'
        '"result":"","code_text":"","bullets":"- a","body":"b","check":null,"fix_result":"","fix_why":"","sources":[{"kind":"file","name":"cv.pdf"},{"kind":"general","name":null}],'
        '"state":"failed","code":"LLM_FAILED"}]}'
    )
    Event.model_validate_json(
        '{"type":"answers.state","state":"blocked","code":"LLM_NO_KEY"}'
    )
    Event.model_validate_json('{"type":"answers.state","state":"off","code":null}')
    with pytest.raises(pydantic.ValidationError):
        Event.model_validate_json(
            '{"type":"answers.state","state":"paused","code":null}'
        )
    Event.model_validate_json(
        '{"type":"models.state","items":[{"id":"claude-haiku-5-5","name":"Haiku 5.5","line":"haiku","can_detect":true}]}'
    )


def _screen_solve(**over: object) -> str:
    rect: dict[str, object] = {"x": -1920, "y": -200, "width": 800, "height": 600}
    return json.dumps({"type": "screen.solve", "rect": rect | over})


def test_screen_solve_takes_a_rectangle_anywhere():
    cmd = Command.model_validate_json(_screen_solve()).root
    assert isinstance(cmd, ScreenSolveCommand)
    assert (cmd.rect.x, cmd.rect.y, cmd.rect.width, cmd.rect.height) == (
        -1920,
        -200,
        800,
        600,
    )
    Command.model_validate_json(_screen_solve(width=1, height=16384))


@pytest.mark.parametrize(
    "over",
    [
        {"width": 0},
        {"height": 0},
        {"width": -5},
        {"height": 16385},
        {"x": 0.5},
        {"y": None},
        {"monitor": 1},
    ],
)
def test_screen_solve_rejects_a_bad_rectangle(over):
    with pytest.raises(pydantic.ValidationError):
        Command.model_validate_json(_screen_solve(**over))
    with pytest.raises(pydantic.ValidationError):
        Command.model_validate_json('{"type":"screen.solve"}')


def test_card_of_a_task_on_the_screen():
    started = (
        '{"type":"answer.started","id":3,"kind":"screen","utterance_ids":[],'
        '"question":"","lang":"other","forced":false,"replaces":2}'
    )
    ev = Event.model_validate_json(started).root
    assert isinstance(ev, AnswerStartedEvent) and ev.kind.root == "screen"
    for part in ("start", "result", "bullets", "code", "body"):
        Event.model_validate_json(
            json.dumps({"type": "answer.delta", "id": 3, "part": part, "text": "x"})
        )
    Event.model_validate_json('{"type":"answer.failed","id":3,"code":"SCREEN_FAILED"}')
    item = (
        '{"id":3,"kind":"screen","question":"","lang":"other","start":"s","result":"r",'
        '"code_text":"x = 1","bullets":"","body":"","check":"corrected",'
        '"fix_result":"y","fix_why":"w","sources":[],"state":"failed",'
        '"code":"LLM_NETWORK"}'
    )
    history = Event.model_validate_json(
        f'{{"type":"answer.history","items":[{item}]}}'
    ).root
    assert isinstance(history, AnswerHistoryEvent)
    assert history.items[0].code_text == "x = 1"
    assert history.items[0].fix_result == "y"


def test_check_of_a_quick_answer():
    check = {"type": "answer.check", "id": 3, "result": "", "why": ""}
    for state in ("checking", "confirmed", "corrected", "failed"):
        Event.model_validate(check | {"state": state})
    with pytest.raises(pydantic.ValidationError):
        Event.model_validate(check | {"state": "right"})


def test_answer_commands_and_simple_events():
    for raw in (
        '{"type":"answer.last"}',
        '{"type":"models.refresh"}',
        '{"type":"profiles.select","id":null}',
        '{"type":"profiles.delete","id":"p"}',
        '{"type":"profiles.duplicate","id":"p"}',
        '{"type":"profiles.remove_file","id":"p","file_id":"f"}',
    ):
        Command.model_validate_json(raw)
    for raw in (
        '{"type":"session.started"}',
        '{"type":"answer.delta","id":1,"part":"bullets","text":"x"}',
        '{"type":"answer.slow","id":1}',
        '{"type":"answer.done","id":1,"sources":[]}',
        '{"type":"answer.failed","id":1,"code":"LLM_REFUSED"}',
    ):
        Event.model_validate_json(raw)
    with pytest.raises(pydantic.ValidationError):
        Event.model_validate_json(
            '{"type":"answer.delta","id":1,"part":"title","text":"x"}'
        )


def test_keys_state_carries_verdicts_and_nothing_else_about_a_key():
    present = {"soniox": False, "gladia": True, "anthropic": True}
    verdict = {"provider": "gladia", "ok": True, "at": 1766140000}
    raw = {"type": "keys.state", **present, "verdicts": [verdict]}
    ev = Event.model_validate(raw).root
    assert isinstance(ev, KeysStateEvent) and ev.changed is None
    Event.model_validate(raw | {"changed": "gladia"})
    for bad in ({"length": 40}, {"key": "k"}, {"hash": "x"}):
        with pytest.raises(pydantic.ValidationError):
            Event.model_validate(raw | {"verdicts": [verdict | bad]})
