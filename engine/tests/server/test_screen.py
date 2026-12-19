"""Tasks on the screen over the WebSocket."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

import pytest

from suflyor_engine.adapters.llm.fake import AnswerStep
from suflyor_engine.core.llm_types import DEFAULT_MODELS, LlmError, LlmModel
from suflyor_engine.core.screen_types import ScreenError, ScreenRect

from .harness import (
    RecordingConnection,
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
START = "Let me start with energy."
SOLUTION = "= 10 m/s\n- **energy**\n```py\nv = 10\n```\n---\nSo it is ten.\n@@ general"
RECT = {"x": -1920, "y": 0, "width": 800, "height": 600}
SOLVE = json.dumps({"type": "screen.solve", "rect": RECT})


@pytest.fixture
def ready(stt: Stt) -> Stt:
    stt.keys.set("soniox", "s-key")
    stt.keys.set("anthropic", KEY)
    stt.llm.answers = [list[AnswerStep]([START]), list[AnswerStep]([SOLUTION])]
    stt.llm.default_verdict = verdict()
    return stt


async def card_events(c: RecordingConnection) -> list[dict[str, Any]]:
    """Every event about answers until one of them is finished."""
    events: list[dict[str, Any]] = []
    while not events or events[-1]["type"] not in ("answer.done", "answer.failed"):
        event = json.loads(await asyncio.wait_for(c.recv(), 5))
        if event["type"].startswith("answer."):
            events.append(event)
    return events


async def test_picture_to_card_without_listening(server, ready, caplog):
    caplog.set_level(logging.INFO)
    async with await open_client(server) as c:
        await snapshot(c)
        await c.send(SOLVE)
        first, *deltas, last = await card_events(c)
        id = first["id"]
        assert first == {
            "type": "answer.started",
            "id": id,
            "kind": "screen",
            "utterance_ids": [],
            "question": "",
            "lang": "other",
            "forced": False,
            "replaces": None,
        }
        parts = {"start": "", "result": "", "bullets": "", "code": "", "body": ""}
        for e in deltas:
            assert e["type"] == "answer.delta" and e["id"] == id
            parts[e["part"]] += e["text"]
        assert parts == {
            "start": START,
            "result": "10 m/s",
            "bullets": "**energy**",
            "code": "v = 10",
            "body": "So it is ten.",
        }
        sources = [{"kind": "general", "name": None}]
        assert last == {"type": "answer.done", "id": id, "sources": sources}
        async with await open_client(server) as late:  # a reconnecting UI
            history = await next_event(late, "answer.history")
        code = parts.pop("code")
        assert history["items"] == [
            {
                "id": id,
                "kind": "screen",
                "question": "",
                "lang": "other",
                **parts,
                "code_text": code,
                "check": None,
                "fix_result": "",
                "fix_why": "",
                "sources": sources,
                "state": "done",
                "code": None,
            }
        ]
    assert ready.grabber.rects == [ScreenRect(**RECT)]
    for text in (KEY, START, "energy", "ten", "PICTURE"):
        assert text not in caplog.text


async def test_quick_answer_is_checked_and_corrected(server, ready):
    ready.llm.answers = [
        list[AnswerStep](["= C. is cooking\n---\nBecause of now."]),
        list[AnswerStep](["= B. cooks\n---\nIt is every morning."]),
    ]
    async with await open_client(server) as c:
        await snapshot(c)
        await c.send(SOLVE)
        first, *_, checking, corrected, last = await card_events(c)
        id = first["id"]
        about = {"type": "answer.check", "id": id}
        assert checking == about | {"state": "checking", "result": "", "why": ""}
        assert corrected == about | {
            "state": "corrected",
            "result": "B. cooks",
            "why": "It is every morning.",
        }
        assert last == {"type": "answer.done", "id": id, "sources": []}
        async with await open_client(server) as late:
            [item] = (await next_event(late, "answer.history"))["items"]
    assert (item["result"], item["body"]) == ("C. is cooking", "Because of now.")
    assert (item["check"], item["state"]) == ("corrected", "done")
    assert (item["fix_result"], item["fix_why"]) == ("B. cooks", "It is every morning.")


async def test_failed_picture_is_told_on_the_card(server, ready):
    ready.grabber.result = ScreenError("SCREEN_BLACK")
    async with await open_client(server) as c:
        await c.send(SOLVE)
        card = await next_event(c, "answer.started", kind="screen")
        assert await next_event(c, "answer.failed") == {
            "type": "answer.failed",
            "id": card["id"],
            "code": "SCREEN_FAILED",
        }
    assert ready.llm.calls == []


async def test_without_a_key(server, ready):
    ready.keys.delete("anthropic")
    async with await open_client(server) as c:
        await c.send(SOLVE)
        await next_event(c, "answer.failed", code="LLM_NO_KEY")
    assert ready.llm.calls == []


@pytest.mark.parametrize(
    "over", [{"width": 0}, {"height": 16385}, {"x": None}, {"y": "left"}]
)
async def test_bad_rectangle(server, ready, over):
    async with await open_client(server) as c:
        await c.send(json.dumps({"type": "screen.solve", "rect": RECT | over}))
        await next_event(c, "error", code="BAD_MESSAGE")
    assert ready.grabber.rects == []


async def test_solution_goes_on_without_a_client(server, ready):
    """The overlay reconnects and finds the card; the request is not sent again."""
    go_on = asyncio.Event()
    ready.llm.answers = [[START], ["= 10 m/s\n", go_on, "---\nSo it is ten."]]
    async with await open_client(server) as c:
        await c.send(SOLVE)
        await next_event(c, "answer.delta", part="result")
    async with await open_client(server) as c:
        [item] = (await next_event(c, "answer.history"))["items"]
        assert (item["start"], item["state"]) == (START, "writing")
        go_on.set()
        await next_event(c, "answer.done", id=item["id"])
    assert len(ready.llm.calls_to("answer")) == 2


async def test_listening_started_in_the_middle_takes_the_card_away(server, ready):
    ready.llm.answers = [[START], ["= 10 m/s\n", asyncio.Event()]]
    async with await open_client(server) as c:
        await c.send(SOLVE)
        await next_event(c, "answer.delta", part="result")
        await listen(c, ready)
        await wait_for(lambda: ready.llm.calls_to("answer")[-1].state == "cancelled")
        assert not [m for m in await drain(c) if '"answer.' in m]
        async with await open_client(server) as late:
            assert (await next_event(late, "answer.history"))["items"] == []


async def test_question_while_solving(server, ready):
    go_on = asyncio.Event()
    ready.llm.default_answer[:] = ["- box\n---\nA box."]
    async with await open_client(server) as c:
        stream = await listen(c, ready)
        ready.llm.answers = [[START], [go_on, SOLUTION]]
        await c.send(SOLVE)
        task = await next_event(c, "answer.started", kind="screen")
        await next_event(c, "answer.delta", part="start")
        await wait_for(lambda: len(ready.llm.calls_to("answer")) == 2)
        say(stream, "What is Docker?")
        question = await next_event(c, "answer.started", kind="speech")
        assert question["replaces"] is None
        await next_event(c, "answer.done", id=question["id"])
        go_on.set()
        await next_event(c, "answer.done", id=task["id"])


async def test_shutdown_while_solving_is_bounded(tmp_path, ready):
    ready.llm.answers = [[START], ["= 10 m/s\n", asyncio.Event()]]
    srv = make_server(tmp_path, ready)
    task = await serving(srv)
    try:
        async with await open_client(srv) as c:
            await c.send(SOLVE)
            await next_event(c, "answer.delta", part="result")
            started = time.monotonic()
            await srv.shutdown()
            assert time.monotonic() - started < 1.0
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert ready.llm.calls_to("answer")[-1].state == "cancelled"


# --- the model ------------------------------------------------------------------


async def test_chosen_model_is_saved_and_used_only_for_the_screen(server, ready):
    async with await open_client(server) as a, await open_client(server) as b:
        await a.send(f'{{"type":"settings.set","screen_model":"{OPUS.id}"}}')
        for c in (a, b):
            state = await next_event(c, "settings.state", screen_model=OPUS.id)
            assert state["answer_model"] == SONNET.id
        saved = json.loads(ready.settings_path.read_text("utf-8"))
        assert saved["screen_model"] == OPUS.id
        await a.send(SOLVE)
        await next_event(a, "answer.done")
    assert [c.model for c in ready.llm.calls_to("answer")] == [OPUS, OPUS]


async def test_changing_the_screen_model_costs_the_answers_nothing(server, ready):
    async with await open_client(server) as c:
        await listen(c, ready)
        await wait_for(lambda: len(ready.llm.calls_to("warm_up")) == 1)
        await c.send(f'{{"type":"settings.set","screen_model":"{OPUS.id}"}}')
        await next_event(c, "settings.state", screen_model=OPUS.id)
        await drain(c, 0.1)
    assert len(ready.llm.calls_to("warm_up")) == 1


async def test_unlisted_model_is_looked_up_by_the_first_picture(ready, tmp_path):
    """The list of models is not saved, and without «Слушать» nobody asks for it."""
    ready.settings_path.write_text('{"screen_model": "claude-next"}', encoding="utf-8")
    ready.llm.models = [*DEFAULT_MODELS, NEW_MODEL]
    ready.llm.answers = []
    ready.llm.default_answer[:] = [SOLUTION]
    async with (
        running(make_server(tmp_path, ready)) as srv,
        await open_client(srv) as c,
    ):
        await snapshot(c)
        assert ready.llm.calls == []
        await c.send(SOLVE)
        await next_event(c, "models.state")
        await wait_for(lambda: srv.answers.service.history[-1].state == "done")
        await c.send(SOLVE)
        await wait_for(lambda: len(ready.llm.calls_to("answer")) == 4)
    assert ready.llm.calls_to("answer")[-1].model == NEW_MODEL
    assert len(ready.llm.calls_to("list_models")) == 1


async def test_screen_model_out_of_reach_leaves_the_answers_alone(server, ready):
    ready.llm.answers = [[LlmError("bad_model")]]
    ready.llm.default_answer[:] = ["- box\n---\nA box."]
    async with await open_client(server) as c:
        stream = await listen(c, ready)
        await c.send(SOLVE)
        await next_event(c, "answer.failed", code="LLM_BAD_MODEL")
        say(stream, "What is Docker?")
        await next_event(c, "answer.done")
