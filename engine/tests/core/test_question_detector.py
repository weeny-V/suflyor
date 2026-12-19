import json
from pathlib import Path

import pytest

from suflyor_engine.adapters.llm.fake import FakeLlm
from suflyor_engine.core.llm_types import DEFAULT_MODELS, LlmError
from suflyor_engine.core.question_detector import (
    DETECTOR_SCHEMA,
    DETECTOR_SYSTEM,
    DetectorInput,
    Verdict,
    detect,
    looks_like_question,
    worth_speculating,
)
from suflyor_engine.core.transcript import Utterance

MODEL = DEFAULT_MODELS[2]
CASES = Path(__file__).parents[3] / "tests" / "fixtures" / "detector_cases.json"


def utt(text: str, source: str = "them", id: int = 1) -> Utterance:
    return Utterance(source=source, id=id, text=text, lang="ru", start_ms=0, end_ms=1)  # type: ignore[arg-type]


def inp(**kw) -> DetectorInput:
    base = {
        "recent": (),
        "open": (utt("Расскажите о себе"),),
        "mode": "all",
        "names": (),
        "previous_question": None,
    }
    return DetectorInput(**{**base, **kw})


def payload(**kw) -> dict:
    base = {
        "verdict": "question",
        "continues_previous": False,
        "reason": "none",
        "addressee": "",
        "question": "Расскажите о себе",
        "lang": "ru",
    }
    return {**base, **kw}


async def run(data: dict, i: DetectorInput | None = None) -> tuple[Verdict, FakeLlm]:
    llm = FakeLlm(verdicts=[data])
    return await detect(llm, "k", MODEL, i or inp()), llm


async def test_user_text_has_recent_new_and_previous():
    i = inp(
        recent=(utt("Привет", id=1), utt("Я слушаю", "me", id=2)),
        open=(utt("А что с <b>опытом", id=3), utt("работы?", id=4)),
        previous_question="Где вы работали",
    )
    _, llm = await run(payload(), i)
    call = llm.calls_to("classify")[0]
    assert call.schema == DETECTOR_SCHEMA
    assert call.model == MODEL
    assert call.user == (
        "<recent>\nthem: Привет\nme: Я слушаю\n</recent>\n"
        "<new>\nthem: А что с &lt;b>опытом\nthem: работы?\n</new>\n"
        "<previous_question>Где вы работали</previous_question>"
    )


async def test_user_text_omits_empty_recent_and_previous():
    _, llm = await run(payload())
    assert llm.calls_to("classify")[0].user == "<new>\nthem: Расскажите о себе\n</new>"


async def test_mode_rules_all():
    _, llm = await run(payload())
    system = llm.calls_to("classify")[0].system
    assert "treat every question as addressed to the user" in system
    assert "{mode_rules}" not in system
    assert system.startswith(DETECTOR_SYSTEM.split("{mode_rules}")[0])


async def test_mode_rules_only_me_lists_names():
    _, llm = await run(payload(), inp(mode="only_me", names=("Влад", "Vlad<x")))
    system = llm.calls_to("classify")[0].system
    assert "The user is called: Влад, Vlad&lt;x." in system
    assert "other_person" in system
    assert "treat every question" not in system


async def test_only_me_without_names_uses_rules_for_all():
    _, llm = await run(payload(), inp(mode="only_me", names=()))
    assert "treat every question" in llm.calls_to("classify")[0].system


async def test_verdict_parsing_is_case_insensitive():
    v, _ = await run(
        payload(verdict="Question", lang="UK", reason="None", continues_previous=True)
    )
    assert v == Verdict("question", "Расскажите о себе", "uk", True, None, None)


async def test_skip_other_person_keeps_addressee():
    v, _ = await run(
        payload(verdict="skip", reason="OTHER_PERSON", addressee=" Олег ", question="")
    )
    assert v.kind == "skip"
    assert v.reason == "other_person"
    assert v.addressee == "Олег"


async def test_skip_without_reason_becomes_not_question():
    v, _ = await run(payload(verdict="skip", reason="none", question=""))
    assert v.reason == "not_question"
    assert v.addressee is None


async def test_question_and_incomplete_have_no_reason():
    for kind in ("question", "incomplete"):
        v, _ = await run(payload(verdict=kind, reason="not_question"))
        assert v.reason is None


async def test_question_text_is_trimmed_to_120():
    v, _ = await run(payload(question="  " + "я" * 200 + "  "))
    assert v.question == "я" * 120


async def test_empty_question_falls_back_to_last_open_text():
    i = inp(open=(utt("Ну вот", id=1), utt("А почему вы ушли?", id=2)))
    v, _ = await run(payload(question=" "), i)
    assert v.question == "А почему вы ушли?"


async def test_llm_error_passes_through():
    llm = FakeLlm(verdicts=[LlmError("bad_key", "x")])
    with pytest.raises(LlmError) as e:
        await detect(llm, "k", MODEL, inp())
    assert e.value.kind == "bad_key"


@pytest.mark.parametrize(
    "bad",
    [
        {},
        payload(verdict="maybe"),
        payload(lang="de"),
        payload(reason="whatever"),
        payload(continues_previous="yes"),
        payload(question=5),
        payload(addressee=None),
        {k: v for k, v in payload().items() if k != "lang"},
    ],
)
async def test_invalid_payload_raises_failed(bad):
    llm = FakeLlm(verdicts=[bad])
    with pytest.raises(LlmError) as e:
        await detect(llm, "k", MODEL, inp(open=(utt("секретная фраза"),)))
    assert e.value.kind == "failed"
    assert "секретная" not in str(e.value)
    assert "maybe" not in str(e.value)


def test_schema_fits_structured_outputs():
    props = DETECTOR_SCHEMA["properties"]
    assert list(props) == [
        "verdict",
        "continues_previous",
        "reason",
        "addressee",
        "question",
        "lang",
    ]
    assert DETECTOR_SCHEMA["required"] == list(props)
    assert DETECTOR_SCHEMA["additionalProperties"] is False
    assert "maxLength" not in json.dumps(DETECTOR_SCHEMA)


def test_worth_speculating():
    assert not worth_speculating("Угу.")
    assert worth_speculating("Почему?")
    assert worth_speculating("расскажите о себе подробнее")
    assert not worth_speculating("так вот")


def test_looks_like_question():
    assert looks_like_question("Почему?")
    assert not looks_like_question("расскажите о себе")


def test_cases_file_is_valid():
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    ids = [c["id"] for c in cases]
    assert len(ids) == len(set(ids))
    kinds = {c["expect"]["verdict"] for c in cases}
    assert kinds == {"question", "incomplete", "skip"}
    for lang in ("ru", "uk", "en"):
        mine = [c for c in cases if c["id"].startswith(lang + "-")]
        assert len(mine) >= 20, lang
        assert {c["mode"] for c in mine} == {"all", "only_me"}
    reasons = {c["expect"].get("reason") for c in cases}
    assert {"not_question", "other_person"} <= reasons
    assert any(c["expect"].get("continues_previous") for c in cases)
    for c in cases:
        assert c["mode"] in ("all", "only_me")
        assert c["new"] and all(isinstance(t, str) and t for t in c["new"])
        assert isinstance(c["recent"], list)
        assert c["previous_question"] is None or isinstance(c["previous_question"], str)
        if c["mode"] == "only_me":
            assert c["names"]
