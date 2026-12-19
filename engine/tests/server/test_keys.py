"""What is known about the saved keys: the last verdict of each provider."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from websockets.asyncio.client import ClientConnection

from suflyor_engine.adapters.llm.fake import FakeLlm
from suflyor_engine.adapters.storage.keys import MemoryKeyStore
from suflyor_engine.adapters.storage.settings import (
    KeyVerdict,
    Settings,
    SettingsStore,
)
from suflyor_engine.adapters.stt.fake import FakeSttConnector, FakeSttStream
from suflyor_engine.core.llm_types import (
    DEFAULT_MODELS,
    LlmError,
    LlmModel,
    Prompt,
)
from suflyor_engine.core.stt_types import SttError, SttUpdate
from suflyor_engine.server.key_watch import WatchedLlm
from suflyor_engine.server.keys import KeysController
from suflyor_engine.server.protocol_models import KeysStateEvent

from .harness import (
    Stt,
    drain,
    listen,
    make_server,
    next_event,
    open_client,
    running,
    say,
    snapshot,
    verdict,
    wait_for,
)

KEY = "SECRET-key-123"
BAD_STT = SttError("bad_key", "HTTP 401")
BAD_LLM = LlmError("bad_key", "HTTP 401")


def saved(stt: Stt) -> dict[str, bool]:
    """provider -> verdict in the settings file."""
    if not stt.settings_path.exists():
        return {}
    data = json.loads(stt.settings_path.read_text("utf-8"))
    return {p: v["ok"] for p, v in data.get("key_verdicts", {}).items()}


def verdicts(event: dict) -> dict[str, bool]:
    return {v["provider"]: v["ok"] for v in event["verdicts"]}


async def next_verdicts(c: ClientConnection, **expected: bool) -> dict:
    """The next keys.state that says this; it may also say more."""
    while True:
        event = await next_event(c, "keys.state")
        if expected.items() <= verdicts(event).items():
            return event


async def check(c: ClientConnection, provider: str) -> dict:
    await c.send(json.dumps({"type": "keys.check", "provider": provider}))
    return await next_event(c, "keys.checked", provider=provider)


async def set_key(c: ClientConnection, provider: str, key: str) -> dict:
    await c.send(json.dumps({"type": "keys.set", "provider": provider, "key": key}))
    return await next_event(c, "keys.state", changed=provider)


@pytest.fixture
def keys(stt: Stt) -> Stt:
    for provider in ("soniox", "gladia", "anthropic"):
        stt.keys.set(provider, f"{provider}-key")
    stt.llm.default_verdict = verdict()
    return stt


# --- checks -------------------------------------------------------------------


async def test_a_check_is_told_to_everyone_and_outlives_a_restart(tmp_path, keys):
    keys.check_outcome["gladia"] = BAD_STT
    before = int(time.time())
    async with (
        running(make_server(tmp_path, keys)) as srv,
        await open_client(srv) as a,
        await open_client(srv) as b,
    ):
        assert verdicts((await snapshot(b))[4]) == {}
        for provider, ok in (("soniox", True), ("gladia", False), ("anthropic", True)):
            assert (await check(a, provider))["ok"] is ok
        for c in (a, b):  # with the date, and before the answer to who asked
            seen = [json.loads(m) for m in c.frames]
            if c is b:
                seen = [await next_event(b, "keys.state") for _ in range(3)]
            last = [m for m in seen if m["type"] == "keys.state"][-1]
            assert verdicts(last) == {
                "soniox": True,
                "gladia": False,
                "anthropic": True,
            }
            assert all(before <= v["at"] <= time.time() for v in last["verdicts"])
            assert "changed" not in last
        told = [json.loads(m)["type"] for m in a.frames]
        assert told[-2:] == ["keys.state", "keys.checked"]
    async with running(make_server(tmp_path, keys)) as srv, await open_client(srv) as c:
        (state,) = [e for e in await snapshot(c) if e["type"] == "keys.state"]
        assert state["verdicts"] == last["verdicts"]


@pytest.mark.parametrize(
    "outcome",
    [
        SttError("no_balance", "HTTP 402"),
        SttError("rate_limit", "HTTP 429"),
        SttError("network", "ConnectError"),
        SttError("failed", "HTTP 500"),
        RuntimeError("bug"),
    ],
)
async def test_no_definite_answer_leaves_the_old_verdict(server, keys, outcome):
    async with await open_client(server) as c:
        await check(c, "gladia")
        old = [m for m in map(json.loads, c.frames) if m["type"] == "keys.state"][-1]
        file = keys.settings_path.read_text("utf-8")
        keys.check_outcome["gladia"] = outcome
        assert (await check(c, "gladia"))["ok"] is False
        assert all('"keys.state"' not in m for m in await drain(c))
        async with await open_client(server) as again:
            assert (await snapshot(again))[4]["verdicts"] == old["verdicts"]
        assert keys.settings_path.read_text("utf-8") == file


@pytest.mark.parametrize("kind", ["no_balance", "network", "overloaded", "failed"])
async def test_the_same_for_claude(server, keys, kind):
    keys.llm.errors["check_key"] = LlmError(kind, "x")
    async with await open_client(server) as c:
        assert (await check(c, "anthropic"))["ok"] is False
    assert saved(keys) == {}


# --- another key ----------------------------------------------------------------


@pytest.mark.parametrize("new", ["another", "", "gladia-key"])
async def test_saving_or_deleting_a_key_forgets_the_verdict(server, keys, new):
    async with await open_client(server) as c:
        await check(c, "gladia")
        await check(c, "soniox")
        assert saved(keys) == {"gladia": True, "soniox": True}
        event = await set_key(c, "gladia", new)
        assert verdicts(event) == {"soniox": True}  # in the very same event
        assert event["gladia"] is (new != "")
        assert saved(keys) == {"soniox": True}


@pytest.mark.parametrize("outcome", [None, BAD_STT])
async def test_a_check_of_the_old_key_does_not_mark_the_new_one(server, keys, outcome):
    keys.check_gate = asyncio.Event()
    keys.check_outcome["gladia"] = outcome
    async with await open_client(server) as c:
        await c.send('{"type":"keys.check","provider":"gladia"}')
        await wait_for(lambda: keys.checked_keys == ["gladia-key"])
        await set_key(c, "gladia", "another")
        keys.check_gate.set()
        await next_event(c, "keys.checked")
        assert all('"keys.state"' not in m for m in await drain(c))
        assert saved(keys) == {}


async def test_a_key_that_could_not_be_saved_leaves_the_old_one_unchecked(
    tmp_path, keys
):
    class Full(MemoryKeyStore):
        def set(self, provider: str, key: str) -> None:
            raise RuntimeError("no room")

    store = Full()
    store._keys["gladia"] = "gladia-key"
    server = make_server(tmp_path, keys, key_store=store)
    async with running(server) as srv, await open_client(srv) as c:
        await check(c, "gladia")
        await c.send('{"type":"keys.set","provider":"gladia","key":"another"}')
        state = await next_event(c, "keys.state", gladia=True, verdicts=[])
        assert "changed" not in state  # no key was saved
        await next_event(c, "error", code="KEY_SAVE_FAILED")
        assert saved(keys) == {}


async def test_the_verdict_is_forgotten_before_the_key_is_replaced(tmp_path, keys):
    """The engine may be killed between the two."""
    in_file: list[dict[str, bool]] = []

    class Watched(MemoryKeyStore):
        def set(self, provider: str, key: str) -> None:
            in_file.append(saved(keys))
            super().set(provider, key)

        def delete(self, provider: str) -> None:
            in_file.append(saved(keys))
            super().delete(provider)

    store = Watched()
    store._keys["gladia"] = "gladia-key"
    server = make_server(tmp_path, keys, key_store=store)
    async with running(server) as srv, await open_client(srv) as c:
        for new in ("another", ""):
            await check(c, "gladia")
            assert saved(keys) == {"gladia": True}
            await set_key(c, "gladia", new)
    assert in_file == [{}, {}]


@pytest.mark.parametrize("then", ["a check", "a setting", "nothing"])
async def test_a_new_key_is_never_shown_with_the_verdict_of_the_old_one(
    tmp_path, keys, then
):
    """The file could not be written when the key was replaced."""

    class Locked(SettingsStore):
        locked = False

        def _write(self, data: dict[str, Any]) -> None:
            if self.locked:
                raise PermissionError(13, "Permission denied")
            super()._write(data)

    store = Locked(keys.settings_path)
    async with (
        running(make_server(tmp_path, keys, settings_store=store)) as srv,
        await open_client(srv) as c,
    ):
        await check(c, "gladia")
        store.locked = True
        event = await set_key(c, "gladia", "another")
        assert event["gladia"] and event["verdicts"] == []
        assert keys.keys.get("gladia") == "another"
        assert saved(keys) == {"gladia": True}
        store.locked = False
        if then == "a check":
            await check(c, "soniox")
            assert saved(keys) == {"soniox": True}
        elif then == "a setting":
            await c.send('{"type":"settings.set","overlay_size":"large"}')
            await next_event(c, "settings.state", overlay_size="large")
            assert saved(keys) == {}
    assert "gladia" not in saved(keys)


# --- real use -------------------------------------------------------------------


async def test_a_session_that_opens_means_that_the_key_works(server, keys):
    async with await open_client(server) as c:
        await c.send('{"type":"settings.set","stt_provider":"gladia"}')
        await c.send('{"type":"audio.start"}')
        await next_verdicts(c, gladia=True)
        await wait_for(lambda: saved(keys)["gladia"])


async def test_soniox_may_refuse_the_key_after_the_session_has_opened(server, keys):
    async with await open_client(server) as c:
        stream = await listen(c, keys)  # with Soniox
        assert all('"soniox", "ok"' not in m for m in await drain(c))
        say(stream, "hello")
        await next_verdicts(c, soniox=True)
        stream.fail(BAD_STT)
        await next_verdicts(c, soniox=False)
        await wait_for(lambda: saved(keys)["soniox"] is False)


@pytest.mark.parametrize("provider", ["gladia", "soniox"])
async def test_an_open_session_does_not_undo_a_refusal(server, keys, provider):
    """The key was revoked during the call: the check knows better."""
    async with await open_client(server) as c:
        await c.send(json.dumps({"type": "settings.set", "stt_provider": provider}))
        stream = await listen(c, keys)
        say(stream, "hello")
        await next_verdicts(c, **{provider: True})
        keys.check_outcome[provider] = BAD_STT
        await check(c, provider)
        say(stream, "are you there")
        assert all('"keys.state"' not in m for m in await drain(c))
        assert saved(keys)[provider] is False


async def test_words_do_not_read_the_key_store(tmp_path, keys):
    """Not even in a session that was opened with a key that is replaced by now."""
    reads: list[str] = []

    class Counting(MemoryKeyStore):
        def get(self, provider: str) -> str | None:
            reads.append(provider)
            return super().get(provider)

    store = Counting()
    store._keys["soniox"] = "soniox-key"
    server = make_server(tmp_path, keys, key_store=store)
    async with running(server) as srv, await open_client(srv) as c:
        stream = await listen(c, keys)
        say(stream, "hello")
        await next_verdicts(c, soniox=True)
        await set_key(c, "soniox", "another")
        await drain(c)
        reads.clear()
        for i in range(50):
            stream.push(SttUpdate(final="", pending=f"w{i}", lang="en", end_ms=None))
            await asyncio.sleep(0)
        await next_event(c, "transcript.partial", text="w49")
        await drain(c)
        assert reads == []


async def test_an_answer_is_one_proof_however_long_it_is():
    told: list[tuple[str, str, bool]] = []

    async def checked(provider: str, key: str, ok: bool) -> None:
        raise AssertionError("nobody has asked for a check")

    fake = FakeLlm()
    fake.answers.append(["one ", "two ", "three"])
    llm = WatchedLlm(fake, lambda *a: told.append(a), checked)
    model = LlmModel("s", "S", "sonnet", None, True, True, True)
    pieces = [x async for x in llm.answer(KEY, model, Prompt("system", (), "question"))]
    assert "".join(x for x in pieces if isinstance(x, str)) == "one two three"
    assert told == [("anthropic", KEY, True)]


async def test_a_watched_answer_stays_quick_or_thorough():
    async def checked(provider: str, key: str, ok: bool) -> None:
        raise AssertionError("nobody has asked for a check")

    fake = FakeLlm()
    llm = WatchedLlm(fake, lambda *a: None, checked)
    prompt = Prompt("system", (), "question")
    async for _ in llm.answer(KEY, DEFAULT_MODELS[0], prompt):
        pass
    async for _ in llm.answer(KEY, DEFAULT_MODELS[0], prompt, thorough=True):
        pass
    assert [call.thorough for call in fake.calls] == [False, True]


async def test_a_session_refused_because_of_the_key(server, keys):
    keys.connectors["soniox"]._outcomes.append(BAD_STT)
    async with await open_client(server) as c:
        await c.send('{"type":"audio.start"}')
        await next_verdicts(c, soniox=False)


async def test_other_session_failures_say_nothing_about_the_key(tmp_path, keys):
    keys.connectors["soniox"] = FakeSttConnector(
        [SttError("no_balance", "x"), FakeSttStream([SttError("no_balance", "x")])]
    )
    async with running(make_server(tmp_path, keys)) as srv, await open_client(srv) as c:
        for _ in range(2):
            await c.send('{"type":"audio.start"}')
            await next_event(c, "stt.state", state="stopped")
            await c.send('{"type":"audio.stop"}')
            await next_event(c, "stt.state", state="off")
        assert all('"soniox", "ok"' not in m for m in c.frames)


async def test_an_answer_refused_because_of_the_key_and_one_that_arrives(server, keys):
    async with await open_client(server) as c:
        await check(c, "anthropic")
        stream = await listen(c, keys)
        keys.llm.answers.append([BAD_LLM])
        say(stream, "What is Docker?")
        await next_verdicts(c, anthropic=False, soniox=True)
        keys.llm.answers.append(["- box\n---\nA box.\n@@ general"])
        await c.send('{"type":"answer.last"}')
        await next_event(c, "answer.done")
        await wait_for(lambda: saved(keys) == {"anthropic": True, "soniox": True})


@pytest.mark.parametrize("kind", ["no_balance", "rate_limit", "network", "rejected"])
async def test_other_answer_failures_say_nothing_about_the_key(server, keys, kind):
    async with await open_client(server) as c:
        await check(c, "anthropic")
        stream = await listen(c, keys)
        keys.llm.default_answer[:] = [LlmError(kind, "x")]
        before = len(c.frames)
        say(stream, "What is Docker?")
        await wait_for(lambda: any(x.state == "failed" for x in keys.llm.calls))
        await drain(c)
        told = [m for m in map(json.loads, c.frames[before:]) if "verdicts" in m]
        assert all(verdicts(m)["anthropic"] for m in told)
        assert saved(keys)["anthropic"] is True


async def test_the_file_is_not_written_on_every_phrase(tmp_path, keys):
    class Counting(SettingsStore):
        writes = 0

        def save_key_verdicts(self, verdicts: Mapping[str, KeyVerdict]) -> None:
            self.writes += 1
            super().save_key_verdicts(verdicts)

    store = Counting(keys.settings_path)
    async with (
        running(make_server(tmp_path, keys, settings_store=store)) as srv,
        await open_client(srv) as c,
    ):
        stream = await listen(c, keys)
        for i in range(4):
            say(stream, f"What is Docker {i}?")
            await next_event(c, "answer.done")
        await wait_for(lambda: saved(keys) == {"soniox": True, "anthropic": True})
        assert store.writes == 2  # one for each key


async def test_an_answer_does_not_wait_for_the_file(tmp_path, keys):
    class Stuck(SettingsStore):
        may_write = threading.Event()

        def save_key_verdicts(self, verdicts: Mapping[str, KeyVerdict]) -> None:
            self.may_write.wait(20)
            super().save_key_verdicts(verdicts)

    store = Stuck(keys.settings_path)
    async with (
        running(make_server(tmp_path, keys, settings_store=store)) as srv,
        await open_client(srv) as c,
    ):
        try:
            say(await listen(c, keys), "What is Docker?")
            await next_event(c, "answer.done")
            assert saved(keys) == {}
        finally:
            store.may_write.set()
        await wait_for(lambda: len(saved(keys)) == 2)


# --- the settings file -----------------------------------------------------------


class SlowStore(SettingsStore):
    """Settings are being written until the test lets them."""

    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.saving = threading.Event()
        self.may_save = threading.Event()

    def save(self, s: Settings) -> None:
        self.saving.set()
        self.may_save.wait(20)
        super().save(s)


async def test_settings_and_a_verdict_saved_at_once_keep_both(tmp_path, keys):
    store = SlowStore(keys.settings_path)
    async with (
        running(make_server(tmp_path, keys, settings_store=store)) as srv,
        await open_client(srv) as a,
        await open_client(srv) as b,
    ):
        await a.send('{"type":"settings.set","overlay_size":"large"}')
        await wait_for(store.saving.is_set)
        await b.send('{"type":"keys.check","provider":"gladia"}')
        await wait_for(lambda: keys.checked_keys == ["gladia-key"])
        await drain(b, 0.1)  # the verdict is there, and waits for the file
        store.may_save.set()
        await next_event(b, "keys.checked")
        await next_event(a, "settings.state", overlay_size="large")
        assert saved(keys) == {"gladia": True}
        # and the next change of the settings keeps the verdict as well
        await a.send('{"type":"settings.set","overlay_size":"small"}')
        await next_event(a, "settings.state", overlay_size="small")
    loaded = SettingsStore(keys.settings_path).load()
    assert (loaded.overlay_size, loaded.stt_provider) == ("small", "soniox")
    assert loaded.key_verdicts.keys() == {"gladia"}


class HeldStore(SettingsStore):
    """The first write after `hold` is set ends only when the test lets it."""

    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.hold = False
        self.writing = threading.Event()
        self.may_write = threading.Event()

    def _write(self, data: dict[str, Any]) -> None:
        if self.hold:
            self.hold = False
            self.writing.set()
            self.may_write.wait(20)
        super()._write(data)


async def test_a_client_that_leaves_during_the_write_of_a_verdict(tmp_path, keys):
    """The write it has caused must not end after a later one and undo it."""
    store = HeldStore(keys.settings_path)
    async with (
        running(make_server(tmp_path, keys, settings_store=store)) as srv,
        await open_client(srv) as a,
    ):
        try:
            store.hold = True
            async with await open_client(srv) as b:
                await b.send('{"type":"keys.check","provider":"gladia"}')
                await wait_for(store.writing.is_set)
            await drain(a, 0.1)
            await a.send('{"type":"settings.set","overlay_size":"large"}')
            early = [m for m in await drain(a) if '"settings.state"' in m]
        finally:
            store.may_write.set()
        assert early == []
        await next_event(a, "settings.state", overlay_size="large")
        async with await open_client(srv) as again:  # it was told, and it is true
            assert verdicts((await snapshot(again))[4]) == {"gladia": True}
    assert SettingsStore(keys.settings_path).load().overlay_size == "large"
    assert saved(keys) == {"gladia": True}


async def test_the_exit_waits_for_settings_that_are_being_written(tmp_path, keys):
    store = HeldStore(keys.settings_path)
    async with (
        running(make_server(tmp_path, keys, settings_store=store)) as srv,
        await open_client(srv) as c,
    ):
        store.hold = True
        await c.send('{"type":"settings.set","overlay_size":"large"}')
        await wait_for(store.writing.is_set)
        asyncio.get_running_loop().call_later(0.2, store.may_write.set)
    assert SettingsStore(keys.settings_path).load().overlay_size == "large"


async def test_a_damaged_file_is_not_reset_by_a_verdict(tmp_path, keys, caplog):
    keys.settings_path.write_text('{"overlay_size": "large",', encoding="utf-8")
    async with running(make_server(tmp_path, keys)) as srv, await open_client(srv) as c:
        await check(c, "gladia")
        async with await open_client(srv) as again:  # known until the engine stops
            assert verdicts((await snapshot(again))[4]) == {"gladia": True}
    assert keys.settings_path.read_text("utf-8") == '{"overlay_size": "large",'
    assert "cannot save what is known about the keys" in caplog.text
    assert tmp_path.name not in caplog.text


# --- secrets ----------------------------------------------------------------------


async def test_a_saved_key_is_nowhere_but_in_the_key_store(tmp_path, stt, caplog):
    caplog.set_level(logging.INFO)
    stt.llm.default_verdict = verdict()
    async with running(make_server(tmp_path, stt)) as srv, await open_client(srv) as c:
        for provider in ("soniox", "gladia", "anthropic"):
            await set_key(c, provider, KEY)
            await check(c, provider)
        say(await listen(c, stt), "What is Docker?")
        await next_event(c, "answer.done")
        stt.check_outcome["gladia"] = BAD_STT
        await check(c, "gladia")
        await c.send('{"type":"settings.set","overlay_size":"large"}')
        await next_event(c, "settings.state")
        await drain(c)
        frames = c.frames
    assert {stt.keys.get(p) for p in ("soniox", "gladia", "anthropic")} == {KEY}
    files = [p.read_bytes().decode() for p in tmp_path.rglob("*") if p.is_file()]
    assert any('"key_verdicts"' in text for text in files)
    assert any('"keys.checked"' in text for text in frames)
    assert caplog.records
    for text in (*frames, *files, caplog.text):
        assert KEY not in text
        assert KEY[:6] not in text and KEY[-7:] not in text


# --- the controller alone ------------------------------------------------------------


class Rig:
    def __init__(self) -> None:
        self.now = 1000.0
        self.store = MemoryKeyStore()
        self.store.set("gladia", "g-key")
        self.events: list[KeysStateEvent] = []
        self.saved: list[dict[str, KeyVerdict]] = []
        self.keys = KeysController(
            self.store,
            {},
            lambda e: self.events.append(e),  # type: ignore[arg-type]
            self.save,
            clock=lambda: self.now,
        )

    async def save(self) -> None:
        self.saved.append(dict(self.keys.verdicts))


async def test_a_check_renews_the_date_and_real_use_does_not():
    rig = Rig()
    await rig.keys.checked("gladia", "g-key", True)
    rig.now = 2000.0
    rig.keys.used("gladia", "g-key", True)
    await rig.keys.aclose()
    assert rig.keys.verdicts == {"gladia": KeyVerdict(True, 1000)}
    await rig.keys.checked("gladia", "g-key", True)
    assert rig.keys.verdicts == {"gladia": KeyVerdict(True, 2000)}
    assert len(rig.saved) == len(rig.events) == 2


async def test_what_is_learned_just_before_the_exit_is_saved():
    rig = Rig()
    rig.keys.used("gladia", "g-key", False)
    await rig.keys.aclose()
    assert rig.saved == [{"gladia": KeyVerdict(False, 1000)}]


async def test_use_of_a_key_that_is_no_longer_saved_says_nothing():
    rig = Rig()
    await rig.keys.save("gladia", "new")
    rig.keys.used("gladia", "g-key", False)
    await rig.keys.aclose()
    await rig.keys.save("gladia", "")
    await rig.keys.checked("gladia", "new", True)
    assert rig.keys.verdicts == {}


async def test_a_hanging_file_does_not_hold_the_exit():
    rig = Rig()

    async def never() -> None:
        await asyncio.Event().wait()

    rig.keys = KeysController(rig.store, {}, lambda e: None, never)
    rig.keys.used("gladia", "g-key", True)
    async with asyncio.timeout(2):
        await rig.keys.aclose()


async def test_a_file_that_stays_locked_is_tried_once_at_the_exit():
    rig = Rig()
    tries = 0

    async def locked() -> None:
        nonlocal tries
        tries += 1
        raise PermissionError(13, "Permission denied")

    rig.keys = KeysController(rig.store, {}, lambda e: None, locked)
    await rig.keys.save("gladia", "new")
    assert tries == 1
    await rig.keys.aclose()
    await rig.keys.aclose()
    assert tries == 2
    assert rig.store.get("gladia") == "new"


async def test_a_key_saved_just_before_the_exit_does_not_wait_for_a_held_file():
    rig = Rig()

    async def held() -> None:
        await asyncio.sleep(1.2)

    rig.keys = KeysController(rig.store, {}, lambda e: None, held)
    saving = asyncio.create_task(rig.keys.save("gladia", "new"))
    await asyncio.sleep(0)
    await rig.keys.aclose()
    await asyncio.gather(saving, return_exceptions=True)
    assert rig.store.get("gladia") == "new"


async def test_forgetting_that_fails_during_the_exit_is_repeated():
    rig = Rig()
    tries = 0

    async def held_once() -> None:
        nonlocal tries
        tries += 1
        if tries == 1:
            await asyncio.sleep(0.3)
            raise PermissionError(13, "Permission denied")

    rig.keys = KeysController(rig.store, {}, lambda e: None, held_once)
    await rig.keys.save("gladia", "new")  # goes on without the file
    await rig.keys.aclose()
    assert tries == 2
