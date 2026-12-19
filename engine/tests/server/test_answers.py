"""Answers, models and the Claude key over the WebSocket."""

from __future__ import annotations

import asyncio
import json
import logging
import time

import pytest

from suflyor_engine.adapters.storage.settings import Settings
from suflyor_engine.core.llm_types import DEFAULT_MODELS, LlmError, LlmModel
from suflyor_engine.core.stt_types import SttUpdate
from suflyor_engine.core.transcript import Utterance
from suflyor_engine.server.answers import AnswersController

from .harness import (
    SNAPSHOT,
    Stt,
    drain,
    listen,
    make_server,
    next_event,
    open_client,
    running,
    say,
    serving,
    snapshot,
    verdict,
    wait_for,
)

KEY = "sk-ant-SECRET-123"
SONNET, OPUS, HAIKU = DEFAULT_MODELS
NEW_MODEL = LlmModel("claude-next", "Claude Next", "opus", None, True, True, True)
BLIND_MODEL = LlmModel("claude-old", "Claude Old", None, None, False, False, False)
QUESTION = "What is Docker?"


@pytest.fixture
def ready(stt: Stt) -> Stt:
    """Both keys are saved, and every phrase is a question."""
    stt.keys.set("soniox", "s-key")
    stt.keys.set("anthropic", KEY)
    stt.llm.default_verdict = verdict()
    stt.llm.default_answer[:] = ["- **box**\n---\nDocker is a box.\n@@ general"]
    return stt


# --- questions and cards ------------------------------------------------------


async def test_question_to_card_over_websocket(server, ready):
    async with await open_client(server) as c:
        stream = await listen(c, ready)
        say(stream, QUESTION)
        events = []
        while not events or events[-1]["type"] != "answer.done":
            events.append(json.loads(await asyncio.wait_for(c.recv(), 5)))
        events = [
            e
            for e in events
            if e["type"].startswith("answer.") or e["type"] == "transcript.final"
        ]
        assert events[0]["type"] == "transcript.final"
        assert events[1] == {
            "type": "answer.started",
            "id": events[1]["id"],
            "kind": "speech",
            "utterance_ids": [events[0]["id"]],
            "question": QUESTION,
            "lang": "en",
            "forced": False,
            "replaces": None,
        }
        texts = {"bullets": "", "body": ""}
        for e in events[2:-1]:
            assert e["type"] == "answer.delta" and e["id"] == events[1]["id"]
            texts[e["part"]] += e["text"]
        assert texts == {"bullets": "**box**", "body": "Docker is a box."}
        sources = [{"kind": "general", "name": None}]
        assert events[-1] == {
            "type": "answer.done",
            "id": events[1]["id"],
            "sources": sources,
        }
        async with await open_client(server) as late:  # a reconnecting UI
            history = await next_event(late, "answer.history")
            assert history["items"] == [
                {
                    "id": events[1]["id"],
                    "kind": "speech",
                    "question": QUESTION,
                    "lang": "en",
                    "start": "",
                    "result": "",
                    "code_text": "",
                    "bullets": "**box**",
                    "body": "Docker is a box.",
                    "check": None,
                    "fix_result": "",
                    "fix_why": "",
                    "sources": sources,
                    "state": "done",
                    "code": None,
                }
            ]


async def test_skipped_and_failed_questions_are_explained(server, ready):
    ready.llm.verdicts = [
        verdict(),  # the warm-up
        verdict("skip", reason="other_person", addressee="Ivan"),
        verdict(),
    ]
    ready.llm.default_answer = [LlmError("refused", "x")]
    async with await open_client(server) as c:
        stream = await listen(c, ready)
        await wait_for(lambda: ready.llm.calls_to("classify"))
        say(stream, "Ivan, what do you think?")
        heard = await next_event(c, "transcript.final")
        assert await next_event(c, "question.skipped") == {
            "type": "question.skipped",
            "utterance_id": heard["id"],
            "reason": "other_person",
            "addressee": "Ivan",
        }
        say(stream, QUESTION)
        card = await next_event(c, "answer.started")
        failed = await next_event(c, "answer.failed")
        assert failed == {
            "type": "answer.failed",
            "id": card["id"],
            "code": "LLM_REFUSED",
        }


async def test_answer_last_without_speech(server, ready):
    async with await open_client(server) as a, await open_client(server) as b:
        await snapshot(b)
        await a.send('{"type":"answer.last"}')
        await next_event(a, "error", code="NOTHING_TO_ANSWER")
        assert await drain(b) == []  # only the one who asked is told


async def test_answer_last_after_stop(server, ready):
    ready.llm.default_verdict = verdict("skip", reason="not_question")
    async with await open_client(server) as c:
        stream = await listen(c, ready)
        say(stream, "The weather is fine today.")
        await next_event(c, "question.skipped")
        await c.send('{"type":"audio.stop"}')
        await next_event(c, "answers.state", state="off")
        await c.send('{"type":"answer.last"}')
        card = await next_event(c, "answer.started")
        assert card["forced"] is True
        await next_event(c, "answer.done")


# --- the session ----------------------------------------------------------------


async def test_session_started_clears_history(server, ready):
    async with await open_client(server) as c:
        stream = await listen(c, ready)
        say(stream, QUESTION)
        await next_event(c, "answer.done")
        # pressed again while listening: the session goes on
        await c.send('{"type":"audio.start"}')
        await c.send('{"type":"ping"}')
        await next_event(c, "pong")
        async with await open_client(server) as late:
            history = await next_event(late, "transcript.history")
            assert len(history["items"]) == 1
        await c.send('{"type":"audio.stop"}')
        await next_event(c, "stt.state", state="off")
        before = len(c.frames)

        await listen(c, ready)
        types = [json.loads(m)["type"] for m in c.frames[before:]]
        assert types.count("session.started") == 1
        assert types.index("session.started") < types.index("stt.state")
        async with await open_client(server) as late:
            assert (await next_event(late, "transcript.history"))["items"] == []
            assert (await next_event(late, "answer.history"))["items"] == []
    started = [m for m in c.frames if '"session.started"' in m]
    assert len(started) == 2  # one for each session


@pytest.mark.parametrize(
    "change", ['"stt_languages":["uk","en"]', '"stt_provider":"gladia"']
)
async def test_language_change_keeps_history(server, ready, change):
    ready.keys.set("gladia", "g-key")
    async with await open_client(server) as c:
        stream = await listen(c, ready)
        say(stream, QUESTION)
        await next_event(c, "answer.done")
        before = len(c.frames)
        await c.send(f'{{"type":"settings.set",{change}}}')
        await next_event(c, "stt.state", state="live")
        assert not any('"session.started"' in m for m in c.frames[before:])
        async with await open_client(server) as late:
            assert len((await next_event(late, "transcript.history"))["items"]) == 1
            assert len((await next_event(late, "answer.history"))["items"]) == 1


async def test_last_words_after_stop_start_no_answer(server, ready):
    """The stream hands over its unfinished phrase when it is closed: by then the
    answers must be off, or «Стоп» would send one more request."""
    async with await open_client(server) as c:
        stream = await listen(c, ready)
        await wait_for(lambda: ready.llm.calls_to("warm_up"))
        stream.last_words(SttUpdate(QUESTION, "", "en", 900))
        await c.send('{"type":"audio.stop"}')
        await next_event(c, "transcript.final")
        await next_event(c, "stt.state", state="off")
        await drain(c)
    assert ready.llm.calls_to("answer") == []


# --- snapshot -------------------------------------------------------------------


async def test_snapshot_has_answers_profiles_models_settings(server, stt):
    async with await open_client(server) as c:
        events = {e["type"]: e for e in await snapshot(c)}
    assert tuple(events) == SNAPSHOT
    assert events["answers.state"] == {
        "type": "answers.state",
        "state": "off",
        "code": None,
    }
    assert events["answer.history"]["items"] == []
    assert events["profiles.state"] == {
        "type": "profiles.state",
        "items": [],
        "active_id": None,
    }
    assert events["models.state"]["items"] == [
        {"id": m.id, "name": m.name, "line": m.line, "can_detect": True}
        for m in DEFAULT_MODELS
    ]
    assert events["settings.state"] == {
        "type": "settings.state",
        "stt_provider": "soniox",
        "stt_languages": ["ru", "uk", "en"],
        "answer_model": "claude-sonnet-5-5",
        "detector_model": "claude-haiku-5-5",
        "screen_model": "claude-sonnet-5-5",
        "overlay_size": "medium",
    }


# --- the key ----------------------------------------------------------------------


async def test_listening_without_key_is_blocked_until_one_is_saved(server, ready):
    ready.keys.delete("anthropic")
    async with await open_client(server) as c:
        await c.send('{"type":"audio.start"}')
        blocked = await next_event(c, "answers.state", state="blocked")
        assert blocked["code"] == "LLM_NO_KEY"
        await next_event(c, "stt.state", state="live")  # recognition works anyway
        assert ready.llm.calls == []
        await c.send(
            json.dumps({"type": "keys.set", "provider": "anthropic", "key": KEY})
        )
        await next_event(c, "keys.state", anthropic=True)
        await next_event(c, "answers.state", state="ready")
        await next_event(c, "models.state")
        await wait_for(lambda: ready.llm.calls_to("warm_up"))
        await c.send('{"type":"keys.set","provider":"anthropic","key":""}')
        await next_event(c, "keys.state", anthropic=False)
        await next_event(c, "answers.state", code="LLM_NO_KEY")


async def test_check_anthropic_key(server, stt):
    check = '{"type":"keys.check","provider":"anthropic"}'
    async with await open_client(server) as a, await open_client(server) as b:
        await snapshot(b)
        await a.send(check)
        checked = await next_event(a, "keys.checked")
        assert (checked["ok"], checked["code"]) == (False, "LLM_NO_KEY")
        assert stt.llm.calls == []
        stt.keys.set("anthropic", KEY)
        await a.send(check)
        assert await next_event(a, "keys.checked") == {
            "type": "keys.checked",
            "provider": "anthropic",
            "ok": True,
        }
        assert [call.key for call in stt.llm.calls_to("check_key")] == [KEY]
        for error, code in (
            (LlmError("bad_key", "x"), "LLM_BAD_KEY"),
            (LlmError("network", "x"), "LLM_NETWORK"),
            (RuntimeError("bug"), "LLM_FAILED"),
        ):
            stt.llm.errors["check_key"] = error  # type: ignore[assignment]
            await a.send(check)
            checked = await next_event(a, "keys.checked")
            assert (checked["ok"], checked["code"]) == (False, code)
        # only what the key is worth is for everyone: accepted, then refused
        told = [json.loads(m) for m in await drain(b)]
        assert [(m["type"], m["verdicts"][0]["ok"]) for m in told] == [
            ("keys.state", True),
            ("keys.state", False),
        ]


async def test_key_never_in_events(server, ready, caplog):
    caplog.set_level(logging.INFO)
    ready.llm.errors["list_models"] = RuntimeError(f"bug with {KEY}")  # type: ignore[assignment]
    async with await open_client(server) as a, await open_client(server) as b:
        await a.send(
            json.dumps(
                {"type": "keys.set", "provider": "anthropic", "key": f" {KEY}\n"}
            )
        )
        for c in (a, b):
            await next_event(c, "keys.state", anthropic=True)
        assert ready.keys.get("anthropic") == KEY  # stored trimmed
        await a.send('{"type":"keys.check","provider":"anthropic"}')
        await next_event(a, "keys.checked", ok=True)
        await a.send('{"type":"models.refresh"}')
        await next_event(a, "error", code="LLM_FAILED")
        say(await listen(a, ready), QUESTION)
        await next_event(a, "answer.done")
        await a.send('{"type":"keys.set","provider":"anthropic","key":" "}')
        await next_event(a, "keys.state", anthropic=False)
        await drain(a)
        await drain(b)
        seen = a.frames + b.frames
    assert any('"answer.done"' in m for m in seen)
    assert all(KEY not in m for m in seen)
    assert KEY not in caplog.text
    assert QUESTION not in caplog.text and "Docker" not in caplog.text


# --- models -------------------------------------------------------------------------


async def test_models_refresh_is_told_to_everyone(server, ready):
    ready.llm.models = [NEW_MODEL, HAIKU]
    async with await open_client(server) as a, await open_client(server) as b:
        await snapshot(a)
        await snapshot(b)
        await a.send('{"type":"models.refresh"}')
        for c in (a, b):
            state = await next_event(c, "models.state")
            assert [m["id"] for m in state["items"]] == ["claude-next", HAIKU.id]


async def test_models_fall_back_to_defaults(server, ready):
    ready.llm.errors["list_models"] = LlmError("network", "x")
    async with await open_client(server) as a, await open_client(server) as b:
        await snapshot(a)
        await snapshot(b)
        await a.send('{"type":"keys.set","provider":"anthropic","key":"sk-ant-2"}')
        await next_event(a, "keys.state", anthropic=True)
        await wait_for(lambda: ready.llm.calls_to("list_models"))
        await a.send('{"type":"models.refresh"}')
        await next_event(a, "error", code="LLM_NETWORK")
        ready.llm.errors.clear()
        ready.llm.models = []  # an answer without models is no list either
        await a.send('{"type":"models.refresh"}')
        await next_event(a, "error", code="LLM_FAILED")
        types = [json.loads(m)["type"] for m in await drain(b)]
        # the new key, then that Claude has accepted it: no models.state
        assert types == ["keys.state", "keys.state"]
        async with await open_client(server) as late:
            items = (await next_event(late, "models.state"))["items"]
            assert [m["id"] for m in items] == [m.id for m in DEFAULT_MODELS]


async def test_chosen_models_and_size_are_saved_and_used(server, ready):
    async with await open_client(server) as a, await open_client(server) as b:
        await a.send(
            json.dumps(
                {
                    "type": "settings.set",
                    "answer_model": OPUS.id,
                    "detector_model": SONNET.id,
                    "overlay_size": "large",
                }
            )
        )
        for c in (a, b):
            state = await next_event(c, "settings.state", overlay_size="large")
            assert state["answer_model"] == OPUS.id
            assert state["detector_model"] == SONNET.id
            assert state["stt_provider"] == "soniox"
        saved = json.loads(ready.settings_path.read_text("utf-8"))
        assert saved["answer_model"] == OPUS.id and saved["overlay_size"] == "large"
        say(await listen(a, ready), QUESTION)
        await next_event(a, "answer.done")
    assert {call.model for call in ready.llm.calls_to("answer")} == {OPUS}
    assert {call.model for call in ready.llm.calls_to("classify")} == {SONNET}


async def test_changing_the_model_while_listening_warms_it_up(server, ready):
    async with await open_client(server) as c:
        await listen(c, ready)
        await wait_for(lambda: len(ready.llm.calls_to("warm_up")) == 1)
        await c.send('{"type":"settings.set","overlay_size":"small"}')
        await c.send(f'{{"type":"settings.set","answer_model":"{OPUS.id}"}}')
        await wait_for(lambda: len(ready.llm.calls_to("warm_up")) == 2)
        assert ready.llm.calls_to("warm_up")[-1].model == OPUS
        assert ready.connectors["soniox"].connects == 1


@pytest.mark.parametrize(
    "change",
    [
        '"answer_model":"nobody"',
        '"detector_model":"claude-old"',
        '"answer_model":""',
        '"screen_model":"nobody"',
        '"screen_model":""',
    ],
)
async def test_unusable_model_is_refused(server, ready, change):
    ready.llm.models = [*DEFAULT_MODELS, BLIND_MODEL]
    async with await open_client(server) as c:
        await snapshot(c)
        await c.send('{"type":"models.refresh"}')
        await next_event(c, "models.state")
        await c.send(f'{{"type":"settings.set",{change}}}')
        await next_event(c, "error", code="BAD_MESSAGE")
        await c.send('{"type":"ping"}')
        await next_event(c, "pong")
        assert not any('"settings.state"' in m for m in c.frames[len(SNAPSHOT) :])


async def test_model_chosen_earlier_is_found_after_a_restart(stt, ready, tmp_path):
    """The list of models is not saved, so a model outside the defaults has to be
    looked up, or the engine would silently use another one."""
    ready.settings_path.write_text(
        '{"stt_provider": "soniox", "answer_model": "claude-next"}', encoding="utf-8"
    )
    ready.llm.models = [*DEFAULT_MODELS, NEW_MODEL]
    async with (
        running(make_server(tmp_path, stt)) as srv,
        await open_client(srv) as c,
    ):
        settings = await next_event(c, "settings.state")
        assert settings["answer_model"] == "claude-next"
        assert ready.llm.calls == []  # no request before «Слушать»
        await listen(c, ready)
        await wait_for(
            lambda: NEW_MODEL in [x.model for x in ready.llm.calls_to("warm_up")]
        )
        assert len(ready.llm.calls_to("list_models")) == 1


async def test_unlisted_model_already_chosen_is_no_reason_to_refuse(ready, tmp_path):
    ready.settings_path.write_text('{"answer_model": "claude-next"}', encoding="utf-8")
    async with (
        running(make_server(tmp_path, ready)) as srv,
        await open_client(srv) as c,
    ):
        await c.send(
            '{"type":"settings.set","answer_model":"claude-next","overlay_size":"large"}'
        )
        state = await next_event(c, "settings.state", overlay_size="large")
        assert state["answer_model"] == "claude-next"


# --- settings file ------------------------------------------------------------------


async def test_settings_write_failure_code(server, stt, caplog):
    stt.settings_path.unlink()
    stt.settings_path.mkdir()  # the file cannot be replaced
    async with await open_client(server) as a, await open_client(server) as b:
        await snapshot(b)
        await a.send('{"type":"settings.set","overlay_size":"large"}')
        await next_event(a, "error", code="SETTINGS_SAVE_FAILED")
        assert await drain(b) == []
        async with await open_client(server) as late:
            state = await next_event(late, "settings.state")
            assert state["overlay_size"] == "medium"
    assert "cannot save settings: PermissionError: " in caplog.text
    assert stt.tmp_path.name not in caplog.text  # a path holds the user's name


# --- start and exit -------------------------------------------------------------------


async def test_failed_preload_is_logged_and_the_engine_goes_on(tmp_path, ready, caplog):
    ready.llm.errors["preload"] = ImportError("no module")  # type: ignore[assignment]
    async with running(make_server(tmp_path, ready)) as srv:
        async with await open_client(srv) as c:
            await wait_for(lambda: "no module" in caplog.text)
            say(await listen(c, ready), QUESTION)
            await next_event(c, "answer.done")
    assert "never retrieved" not in caplog.text


async def test_shutdown_with_hanging_answer_is_bounded(tmp_path, ready):
    ready.llm.default_answer = ["- a", asyncio.Event()]  # never ends
    srv = make_server(tmp_path, ready)
    task = await serving(srv)
    try:
        async with await open_client(srv) as c:
            say(await listen(c, ready), QUESTION)
            await next_event(c, "answer.delta")
            started = time.monotonic()
            await srv.shutdown()
            assert time.monotonic() - started < 1.0
            await next_event(c, "stt.state", state="off")
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    (call,) = ready.llm.calls_to("answer")
    assert call.state == "cancelled"
    assert ready.llm.closed


async def test_question_heard_during_shutdown_is_not_asked(tmp_path, ready):
    srv = make_server(tmp_path, ready)
    async with running(srv), await open_client(srv) as c:
        stream = await listen(c, ready)
        await wait_for(lambda: ready.llm.calls_to("warm_up"))
        stream.last_words(SttUpdate(QUESTION, "", "en", 900))
        await srv.shutdown()
        await next_event(c, "transcript.final")
    assert ready.llm.calls_to("answer") == []


async def test_broken_llm_client_does_not_hold_the_exit(stt):
    class Stuck(type(stt.llm)):
        async def aclose(self) -> None:
            await asyncio.Event().wait()

    answers = AnswersController(
        Stuck(),
        stt.keys,
        lambda: Settings(),
        lambda: None,
        lambda e: None,
        stt.grabber,
    )
    await asyncio.wait_for(answers.aclose(), 1)
    answers.service.final(Utterance("them", 1, QUESTION, "en", 0, 1), 0)  # ignored
