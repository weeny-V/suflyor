"""Profiles over the WebSocket."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import threading
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from suflyor_engine.adapters.storage.profiles import ProfileStore
from suflyor_engine.core.llm_types import DEFAULT_MODELS, TextPart
from suflyor_engine.core.profile import ActiveProfile, Profile

from .harness import (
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

SONNET, OPUS, HAIKU = DEFAULT_MODELS
NOBODY = "0" * 32


def save(name: str = "Interview", id: str | None = None, **over: object) -> str:
    return json.dumps(
        {
            "type": "profiles.save",
            "id": id,
            "name": name,
            "note": "",
            "mode": "all",
            "names": [],
            "answer_model": None,
            **over,
        }
    )


def command(type_: str, **fields: object) -> str:
    return json.dumps({"type": f"profiles.{type_}", **fields})


def add_file(id: str, name: str, data: bytes) -> str:
    return command("add_file", id=id, name=name, data=base64.b64encode(data).decode())


def store(stt: Stt, *names: str) -> list[Profile]:
    """Profiles that are there before the engine starts."""
    return [stt.profiles.save(None, name, "", "all", (), None) for name in names]


def select_in_settings(stt: Stt, id: str) -> None:
    stt.settings_path.write_text(
        json.dumps({"stt_provider": "soniox", "active_profile": id}), encoding="utf-8"
    )


def saved_selection(stt: Stt) -> str | None:
    """The id in the settings file, or "not yet" while the engine is replacing it."""
    try:
        text = stt.settings_path.read_text("utf-8")
    except PermissionError:
        return "not yet"
    return json.loads(text)["active_profile"]


def warmed(stt: Stt) -> list[str]:
    """The text of the profile in every warm-up so far."""
    prompts = [c.prompt for c in stt.llm.calls_to("warm_up")]
    return [
        "".join(p.text for p in prompt.stable if isinstance(p, TextPart))
        for prompt in prompts
        if prompt
    ]


@pytest.fixture
def ready(stt: Stt) -> Stt:
    stt.keys.set("soniox", "s-key")
    stt.keys.set("anthropic", "a-key")
    stt.llm.default_verdict = verdict()
    return stt


class SlowStore(ProfileStore):
    """Reading a file takes as long as the test wants."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.may_parse = threading.Event()
        self.parsing = threading.Event()

    def add_file(self, id: str, name: str, data: bytes) -> Profile:
        self.parsing.set()
        self.may_parse.wait(20)
        return super().add_file(id, name, data)


class HeldStore(ProfileStore):
    """What the first `activate` has read is handed over only when the test lets it."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.has_read = threading.Event()
        self.may_return = threading.Event()

    def activate(self, id: str) -> ActiveProfile:
        active = super().activate(id)
        if not self.has_read.is_set():
            self.has_read.set()
            self.may_return.wait(20)
        return active


class FailingStore(ProfileStore):
    """The methods named in `broken` raise `failure`."""

    def __init__(self, root: Path, *broken: str) -> None:
        super().__init__(root)
        self.broken = set(broken)
        self.failure: Exception = OSError(28, "No space left on device")

    def _check(self, what: str) -> None:
        if what in self.broken:
            raise self.failure

    def load_all(self) -> list[Profile]:
        self._check("load_all")
        return super().load_all()

    def save(self, *args: Any, **kw: Any) -> Profile:
        self._check("save")
        return super().save(*args, **kw)

    def activate(self, id: str) -> ActiveProfile:
        self._check("activate")
        return super().activate(id)


# --- editing --------------------------------------------------------------------


async def test_profiles_are_created_changed_and_deleted(server, stt):
    async with await open_client(server) as a, await open_client(server) as b:
        await snapshot(a)
        await snapshot(b)
        await a.send(
            save("Work", note="n", mode="only_me", names=["Ivan"], answer_model=OPUS.id)
        )
        created = await next_event(a, "profiles.state")
        assert await next_event(b, "profiles.state") == created
        (item,) = created["items"]
        assert item == {
            "id": item["id"],
            "name": "Work",
            "note": "n",
            "mode": "only_me",
            "names": ["Ivan"],
            "answer_model": OPUS.id,
            "files": [],
            "tokens": 0,
        }
        assert created["active_id"] is None
        await a.send(save("Alpha", item["id"]))
        (changed,) = (await next_event(a, "profiles.state"))["items"]
        assert changed["id"] == item["id"]
        assert (changed["name"], changed["names"]) == ("Alpha", [])
        await a.send(command("duplicate", id=item["id"]))
        items = (await next_event(a, "profiles.state"))["items"]
        assert [p["name"] for p in items] == ["Alpha", "Alpha — копия"]
        await a.send(command("delete", id=item["id"]))
        items = (await next_event(a, "profiles.state"))["items"]
        assert [p["name"] for p in items] == ["Alpha — копия"]
        async with await open_client(server) as late:
            assert (await next_event(late, "profiles.state"))["items"] == items
    assert [p.name for p in stt.profiles.load_all()] == ["Alpha — копия"]


async def test_files_are_added_and_removed(server, stt):
    async with await open_client(server) as c:
        await snapshot(c)
        await c.send(save())
        id = (await next_event(c, "profiles.state"))["items"][0]["id"]
        await c.send(add_file(id, "cv.txt", b"I know Docker."))
        (item,) = (await next_event(c, "profiles.state"))["items"]
        (file,) = item["files"]
        assert (file["name"], file["problem"], file["images"]) == ("cv.txt", None, 0)
        assert item["tokens"] == file["tokens"] > 0
        await c.send(command("remove_file", id=id, file_id=file["id"]))
        (item,) = (await next_event(c, "profiles.state"))["items"]
        assert item["files"] == [] and item["tokens"] == 0


@pytest.mark.parametrize(
    ("name", "data", "code"),
    [
        ("scan.docx", b"garbage", "FILE_BROKEN"),
        ("empty.txt", b"", "FILE_EMPTY"),
        ("movie.mp4", b"....", "FILE_UNSUPPORTED"),
        ("book.txt", b"word " * 800_000, "PROFILE_TOO_BIG"),
    ],
)
async def test_add_file_error_goes_to_sender_with_name(
    server, caplog, name, data, code
):
    caplog.set_level(logging.INFO)
    async with await open_client(server) as a, await open_client(server) as b:
        await snapshot(a)
        await snapshot(b)
        await a.send(save())
        await next_event(b, "profiles.state")
        id = (await next_event(a, "profiles.state"))["items"][0]["id"]
        await a.send(add_file(id, name, data))
        error = await next_event(a, "error")
        assert error["code"] == code
        assert error["details"] == {"file": name}
        assert await drain(b) == []
    assert name not in caplog.text


async def test_large_file_fits_in_one_message(server):
    picture = io.BytesIO()
    Image.new("RGB", (40, 40), "red").save(picture, "JPEG")
    data = picture.getvalue().ljust(20 * 1024 * 1024, b"\0")  # 20 MB, the limit
    async with await open_client(server) as c:
        await snapshot(c)
        await c.send(save())
        id = (await next_event(c, "profiles.state"))["items"][0]["id"]
        await c.send(add_file(id, "photo.jpg", data))
        (item,) = (await next_event(c, "profiles.state", timeout=20))["items"]
        assert item["files"][0]["images"] == 1


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        (command("select", id=NOBODY), "PROFILE_NOT_FOUND"),
        (command("select", id="../evil"), "PROFILE_NOT_FOUND"),
        (command("delete", id=NOBODY), "PROFILE_NOT_FOUND"),
        (command("duplicate", id=NOBODY), "PROFILE_NOT_FOUND"),
        (command("remove_file", id=NOBODY, file_id="x"), "PROFILE_NOT_FOUND"),
        (save(id=NOBODY), "PROFILE_NOT_FOUND"),
        (save(name=""), "BAD_MESSAGE"),
        (command("add_file", id=NOBODY, name="a.txt", data="%%%"), "BAD_MESSAGE"),
        (command("add_file", id=NOBODY, name="a.txt", data="ї"), "BAD_MESSAGE"),
    ],
)
async def test_bad_profile_commands(server, raw, code):
    async with await open_client(server) as c:
        await snapshot(c)
        await c.send(raw)
        await next_event(c, "error", code=code)
        await c.send('{"type":"ping"}')
        await next_event(c, "pong")


@pytest.mark.parametrize("failure", [OSError(28, "SECRET"), RuntimeError("SECRET")])
async def test_save_failure_is_reported_without_details(tmp_path, stt, caplog, failure):
    profiles = FailingStore(tmp_path / "profiles", "save")
    profiles.failure = failure
    async with (
        running(make_server(tmp_path, stt, profiles=profiles)) as srv,
        await open_client(srv) as a,
        await open_client(srv) as b,
    ):
        await snapshot(b)
        await a.send(save("PRIVATE"))
        error = await next_event(a, "error", code="PROFILE_SAVE_FAILED")
        assert "SECRET" not in json.dumps(error)
        assert await drain(b) == []
    assert type(failure).__name__ in caplog.text  # the log says what happened
    assert "PRIVATE" not in caplog.text
    if isinstance(failure, RuntimeError):  # nobody knows what its message quotes
        assert "SECRET" not in caplog.text


async def test_slow_parse_blocks_nothing_else(tmp_path, ready):
    (profile,) = store(ready, "Work")
    profiles = SlowStore(tmp_path / "profiles")
    async with (
        running(make_server(tmp_path, ready, profiles=profiles)) as srv,
        await open_client(srv) as c,
    ):
        await snapshot(c)
        try:
            await c.send(add_file(profile.id, "a.txt", b"text"))
            await wait_for(profiles.parsing.is_set)
            await c.send('{"type":"ping"}')
            await next_event(c, "pong")
            say(await listen(c, ready), "What is Docker?")
            await next_event(c, "answer.done")
            # changes of profiles wait for their turn and are not lost
            await c.send(save("Second"))
        finally:
            profiles.may_parse.set()
        first = await next_event(c, "profiles.state")
        assert [len(p["files"]) for p in first["items"]] == [1]
        second = await next_event(c, "profiles.state")
        assert [p["name"] for p in second["items"]] == ["Second", "Work"]


async def test_change_outlives_the_client_that_asked(tmp_path, stt):
    (profile,) = store(stt, "Work")
    profiles = SlowStore(tmp_path / "profiles")
    async with (
        running(make_server(tmp_path, stt, profiles=profiles)) as srv,
        await open_client(srv) as b,
    ):
        await snapshot(b)
        async with await open_client(srv) as a:
            await a.send(add_file(profile.id, "a.txt", b"text"))
            await a.send(save("Second"))
            await a.send('{"type":"ping"}')
            await next_event(a, "pong")
            await wait_for(profiles.parsing.is_set)
        profiles.may_parse.set()
        await next_event(b, "profiles.state")
        state = await next_event(b, "profiles.state")
        assert [len(p["files"]) for p in state["items"]] == [0, 1]


# --- the active profile ---------------------------------------------------------


async def test_select_profile_while_listening_rewarms(tmp_path, ready):
    first, second = store(ready, "A", "B")
    ready.profiles.add_file(first.id, "a.txt", b"FILE-A")
    async with (
        running(make_server(tmp_path, ready)) as srv,
        await open_client(srv) as c,
    ):
        await snapshot(c)
        stream = await listen(c, ready)
        await wait_for(lambda: len(warmed(ready)) == 1)
        await c.send(command("select", id=first.id))
        await next_event(c, "profiles.state", active_id=first.id)
        await wait_for(lambda: len(warmed(ready)) == 2)
        assert "FILE-A" in warmed(ready)[1]
        assert saved_selection(ready) == first.id
        say(stream, "What is Docker?")
        await next_event(c, "answer.done")
        prompt = ready.llm.calls_to("answer")[-1].prompt
        assert prompt is not None and "FILE-A" in str(prompt.stable)

        # another profile changes: nothing to warm up
        await c.send(save("B2", second.id))
        await next_event(c, "profiles.state", active_id=first.id)
        # the same one again: the prompt stays as it was
        await c.send(command("select", id=first.id))
        await next_event(c, "profiles.state", active_id=first.id)
        await drain(c, 0.1)
        assert len(warmed(ready)) == 2

        await c.send(add_file(first.id, "b.txt", b"FILE-B"))  # the active one changes
        await next_event(c, "profiles.state")
        await wait_for(lambda: len(warmed(ready)) == 3)
        assert "FILE-A" in warmed(ready)[2] and "FILE-B" in warmed(ready)[2]
        await c.send(command("select", id=None))
        await next_event(c, "profiles.state", active_id=None)
        await wait_for(lambda: len(warmed(ready)) == 4)
        assert "FILE" not in warmed(ready)[3]
        assert saved_selection(ready) is None


async def test_selected_profile_is_active_after_a_restart(tmp_path, ready):
    (profile,) = store(ready, "Work")
    ready.profiles.add_file(profile.id, "a.txt", b"FILE-A")
    select_in_settings(ready, profile.id)
    async with (
        running(make_server(tmp_path, ready)) as srv,
        await open_client(srv) as c,
    ):
        state = await next_event(c, "profiles.state")
        assert state["active_id"] == profile.id  # from the very first snapshot
        await listen(c, ready)
        await wait_for(lambda: any("FILE-A" in text for text in warmed(ready)))


async def test_selection_of_a_lost_profile_is_dropped(tmp_path, stt):
    select_in_settings(stt, NOBODY)
    async with running(make_server(tmp_path, stt)) as srv, await open_client(srv) as c:
        assert (await next_event(c, "profiles.state"))["active_id"] is None


@pytest.mark.parametrize("what", ["select", "select none", "delete", "edit"])
async def test_command_during_the_start_is_not_undone(tmp_path, ready, what):
    """The files of the saved profile may take seconds to read. What the user does
    meanwhile wins: in the list, in the settings and in the prompts."""
    old = ready.profiles.save(None, "Old", "OLD-NOTE", "all", (), None)
    other = ready.profiles.save(None, "Other", "OTHER-NOTE", "all", (), None)
    select_in_settings(ready, old.id)
    profiles = HeldStore(tmp_path / "profiles")
    raw, selected, used = {
        "select": (command("select", id=other.id), other.id, "OTHER-NOTE"),
        "select none": (command("select", id=None), None, None),
        "delete": (command("delete", id=old.id), None, None),
        "edit": (save("Old", old.id, note="NEW-NOTE"), old.id, "NEW-NOTE"),
    }[what]
    async with (
        running(make_server(tmp_path, ready, profiles=profiles)) as srv,
        await open_client(srv) as c,
    ):
        await wait_for(profiles.has_read.is_set)
        await snapshot(c)
        await c.send(raw)
        await c.send('{"type":"ping"}')
        await next_event(c, "pong")  # the command has been taken
        await drain(c, 0.2)  # time enough for it to overtake
        profiles.may_return.set()
        states = [json.loads(m) for m in await drain(c, 0.5)]
        state = [e for e in states if e["type"] == "profiles.state"][-1]
        assert state["active_id"] == selected
        assert (old.id in [p["id"] for p in state["items"]]) == (what != "delete")
        assert saved_selection(ready) == selected
        await listen(c, ready)
        await wait_for(lambda: ready.llm.calls_to("warm_up"))
        prompt = str(ready.llm.calls_to("warm_up")[-1].prompt)
        for note in ("OLD-NOTE", "NEW-NOTE", "OTHER-NOTE"):
            assert (note in prompt) == (note == used), note


async def test_rapid_selection_ends_with_the_last(tmp_path, ready):
    profiles = store(ready, "A", "B", "C")
    for p in profiles:
        ready.profiles.add_file(p.id, "a.txt", f"FILE-{p.name}".encode())
    last = profiles[1]
    async with (
        running(make_server(tmp_path, ready)) as srv,
        await open_client(srv) as a,
        await open_client(srv) as b,
    ):
        await snapshot(b)
        stream = await listen(a, ready)
        for p in (*profiles, profiles[0], last):
            await a.send(command("select", id=p.id))
        seen = [await next_event(b, "profiles.state") for _ in range(5)]
        assert seen[-1]["active_id"] == last.id
        assert '"profiles.state"' not in "".join(await drain(b))
        say(stream, "What is Docker?")
        await next_event(a, "answer.done")
        prompt = ready.llm.calls_to("answer")[-1].prompt
        assert prompt is not None and "FILE-B" in str(prompt.stable)
        assert "FILE-B" in warmed(ready)[-1]
        assert saved_selection(ready) == last.id


@pytest.mark.parametrize("how", ["deleted", "folder lost"])
async def test_delete_active_profile_resets_selection(tmp_path, ready, how):
    profile, _ = store(ready, "A", "B")
    ready.profiles.add_file(profile.id, "a.txt", b"FILE-A")
    select_in_settings(ready, profile.id)
    async with (
        running(make_server(tmp_path, ready)) as srv,
        await open_client(srv) as c,
    ):
        await listen(c, ready)
        await wait_for(lambda: any("FILE-A" in text for text in warmed(ready)))
        if how == "deleted":
            await c.send(command("delete", id=profile.id))
        else:
            ready.profiles.delete(profile.id)
            await c.send(save("A2", profile.id))
            await next_event(c, "error", code="PROFILE_NOT_FOUND")
        state = await next_event(c, "profiles.state", active_id=None)
        assert [p["name"] for p in state["items"]] == ["B"]
        await wait_for(lambda: "FILE-A" not in warmed(ready)[-1])
        await wait_for(lambda: saved_selection(ready) is None)


async def test_profile_model_overrides_settings(tmp_path, ready):
    own = ready.profiles.save(None, "Own", "", "all", (), OPUS.id)
    unknown = ready.profiles.save(None, "Unknown", "", "all", (), "claude-gone")
    async with (
        running(make_server(tmp_path, ready)) as srv,
        await open_client(srv) as c,
    ):
        stream = await listen(c, ready)
        for profile, model in ((own, OPUS), (unknown, SONNET)):
            await c.send(command("select", id=profile.id))
            await next_event(c, "profiles.state", active_id=profile.id)
            say(stream, "What is Docker?")
            await next_event(c, "answer.done")
            assert ready.llm.calls_to("answer")[-1].model == model


async def test_damaged_file_is_shown_on_the_active_profile(tmp_path, stt):
    (profile,) = store(stt, "Work")
    stt.profiles.add_file(profile.id, "a.txt", b"FILE-A")
    folder = tmp_path / "profiles" / profile.id
    for path in (*(folder / "parsed").iterdir(), *(folder / "files").iterdir()):
        path.unlink()
    async with running(make_server(tmp_path, stt)) as srv, await open_client(srv) as c:
        await c.send(command("select", id=profile.id))
        state = await next_event(c, "profiles.state", active_id=profile.id)
        (item,) = state["items"]
        assert item["files"][0]["problem"] == "FILE_BROKEN" and item["tokens"] == 0


async def test_selection_that_cannot_be_saved_changes_nothing(tmp_path, stt):
    (profile,) = store(stt, "Work")
    async with running(make_server(tmp_path, stt)) as srv, await open_client(srv) as c:
        stt.settings_path.unlink()
        stt.settings_path.mkdir()
        await c.send(command("select", id=profile.id))
        await next_event(c, "error", code="SETTINGS_SAVE_FAILED")
        async with await open_client(srv) as late:
            assert (await next_event(late, "profiles.state"))["active_id"] is None


async def test_active_profile_that_cannot_be_read_again_is_never_stale(tmp_path, ready):
    """The change is saved, so the prompt must not go on with what was there before.
    It goes on without the files, and they are marked as unreadable."""
    (profile,) = store(ready, "Work")
    ready.profiles.add_file(profile.id, "a.txt", b"FILE-A")
    select_in_settings(ready, profile.id)
    profiles = FailingStore(tmp_path / "profiles")
    async with (
        running(make_server(tmp_path, ready, profiles=profiles)) as srv,
        await open_client(srv) as c,
    ):
        await snapshot(c)
        await listen(c, ready)
        await wait_for(lambda: any("FILE-A" in text for text in warmed(ready)))
        profiles.broken.add("activate")
        await c.send(save("Work", profile.id, note="NEW-NOTE"))
        await next_event(c, "profiles.state")
        await wait_for(lambda: "FILE-A" not in warmed(ready)[-1])
        assert "NEW-NOTE" in str(ready.llm.calls_to("warm_up")[-1].prompt)
        async with await open_client(srv) as late:
            (item,) = (await next_event(late, "profiles.state"))["items"]
            assert item["note"] == "NEW-NOTE"
            assert item["files"][0]["problem"] == "FILE_BROKEN"


async def test_profiles_that_cannot_be_listed_do_not_stop_the_engine(tmp_path, stt):
    profiles = FailingStore(tmp_path / "profiles", "load_all")
    async with (
        running(make_server(tmp_path, stt, profiles=profiles)) as srv,
        await open_client(srv) as c,
    ):
        assert (await next_event(c, "profiles.state"))["items"] == []


async def test_odd_profile_file_does_not_lock_the_clients_out(tmp_path, stt):
    """Made by a newer version or by hand."""
    (profile,) = store(stt, "Work")
    stt.profiles.add_file(profile.id, "a.txt", b"FILE-A")
    path = tmp_path / "profiles" / profile.id / "profile.json"
    data = json.loads(path.read_text("utf-8"))
    data["files"][0]["problem"] = "FILE_FROM_FUTURE"
    data["note"] = "half \ud800"
    path.write_text(json.dumps(data), "utf-8")
    async with running(make_server(tmp_path, stt)) as srv, await open_client(srv) as c:
        (item,) = (await next_event(c, "profiles.state"))["items"]
        assert item["files"][0]["problem"] == "FILE_BROKEN"
        assert item["note"] == "half ?"
        await next_event(c, "answer.history")


# --- exit and log ---------------------------------------------------------------


async def test_change_under_way_is_saved_on_shutdown(tmp_path, stt):
    (profile,) = store(stt, "Work")
    profiles = SlowStore(tmp_path / "profiles")
    srv = make_server(tmp_path, stt, profiles=profiles)
    task = await serving(srv)
    try:
        async with await open_client(srv) as c:
            await c.send(add_file(profile.id, "a.txt", b"text"))
            await c.send(save("Second"))
            await c.send('{"type":"ping"}')
            await next_event(c, "pong")
            await wait_for(profiles.parsing.is_set)
            asyncio.get_running_loop().call_later(0.1, profiles.may_parse.set)
            await srv.shutdown()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    saved = {p.name: len(p.files) for p in stt.profiles.load_all()}
    assert saved == {"Work": 1, "Second": 0}


async def test_names_and_contents_never_in_logs(tmp_path, ready, caplog):
    caplog.set_level(logging.INFO)
    async with (
        running(make_server(tmp_path, ready)) as srv,
        await open_client(srv) as c,
    ):
        await snapshot(c)
        await c.send(save("PRIVATE-1", note="PRIVATE-2", names=["PRIVATE-3"]))
        id = (await next_event(c, "profiles.state"))["items"][0]["id"]
        await c.send(command("select", id=id))
        await c.send(add_file(id, "PRIVATE-4.txt", b"PRIVATE-5"))
        await c.send(add_file(id, "PRIVATE-6.pdf", b"%PDF-PRIVATE-7"))
        await next_event(c, "error", code="FILE_BROKEN")
        say(await listen(c, ready), "PRIVATE-8?")
        await next_event(c, "answer.done")
        await c.send(command("delete", id=id))
        await next_event(c, "profiles.state", active_id=None)
    assert "answer id=" in caplog.text  # sanity: the engine did log
    assert "PRIVATE" not in caplog.text
