from __future__ import annotations

import errno
import io
import json
import logging
import os
import shutil
import subprocess
import threading
from pathlib import Path

import pytest
from PIL import Image

from suflyor_engine.adapters.files.errors import FILE_PROBLEMS
from suflyor_engine.adapters.files.parse import FileError
from suflyor_engine.adapters.storage.profiles import (
    ProfileNotFound,
    ProfileStore,
    ProfileTooBig,
)
from suflyor_engine.core.llm_types import ImagePart, TextPart
from suflyor_engine.core.profile import Profile, estimate_tokens, image_tokens
from suflyor_engine.paths import profiles_dir
from suflyor_engine.server.protocol_models import ErrorCode


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return tmp_path / "profiles"


@pytest.fixture
def store(root: Path) -> ProfileStore:
    return ProfileStore(root)


def create(store: ProfileStore, name: str = "Собеседование") -> Profile:
    return store.save(None, name, "на «ты»", "only_me", ("Ваня", "Ivan"), None)


def picture() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (280, 560), (200, 0, 0)).save(out, "PNG")
    return out.getvalue()


def files_in(folder: Path) -> list[str]:
    return sorted(x.name for x in folder.rglob("*") if x.is_file())


def junction(link: Path, target: Path) -> None:
    subprocess.run(["cmd", "/c", "mklink", "/J", link, target], check=True)


def fail_replace(monkeypatch: pytest.MonkeyPatch, place: str) -> None:
    """The disk gets full when something is written to this file or folder."""
    real = os.replace

    def replace(src, dst) -> None:
        if f"{os.sep}{place}" in str(dst):
            raise OSError(errno.ENOSPC, "No space left on device")
        real(src, dst)

    monkeypatch.setattr(os, "replace", replace)


# --- settings of a profile -------------------------------------------------


def test_save_load_roundtrip(store: ProfileStore, root: Path):
    made = create(store)
    assert made.files == ()
    edited = store.save(made.id, "Экзамен", "", "all", (), "claude-opus-5-5")
    assert edited == Profile(
        id=made.id,
        name="Экзамен",
        note="",
        mode="all",
        names=(),
        answer_model="claude-opus-5-5",
        files=(),
    )
    with_file = store.add_file(made.id, "cv.txt", b"text")
    assert ProfileStore(root).load_all() == [with_file]


def test_nothing_saved_yet(store: ProfileStore):
    assert store.load_all() == []


def test_profiles_are_sorted_by_name(store: ProfileStore):
    for name in ("яблоко", "Арбуз", "банан"):
        create(store, name)
    assert [x.name for x in store.load_all()] == ["Арбуз", "банан", "яблоко"]


def test_editing_keeps_files(store: ProfileStore):
    made = create(store)
    with_file = store.add_file(made.id, "cv.txt", b"text")
    edited = store.save(made.id, "Другое", "", "all", (), None)
    assert edited.files == with_file.files


def test_duplicate_is_independent(store: ProfileStore, root: Path):
    made = create(store)
    source = store.add_file(made.id, "a.png", picture())
    copy = store.duplicate(made.id)
    assert copy.id != made.id
    assert copy.name == "Собеседование — копия"
    assert (copy.note, copy.mode, copy.names) == (made.note, made.mode, made.names)
    assert [f.name for f in copy.files] == ["a.png"]
    assert store.activate(copy.id).documents == store.activate(made.id).documents
    store.remove_file(copy.id, copy.files[0].id)
    store.delete(copy.id)
    assert store.load_all() == [source]
    assert store.activate(made.id).profile == source
    assert len(list(root.iterdir())) == 1


def test_duplicate_name_fits_the_limit(store: ProfileStore):
    copy = store.duplicate(create(store, "я" * 80).id)
    assert len(copy.name) == 80
    assert copy.name.endswith("я — копия")


def test_duplicate_of_a_damaged_profile(store: ProfileStore, root: Path):
    made = create(store)
    lost = store.add_file(made.id, "a.txt", b"one").files[0]
    store.add_file(made.id, "b.txt", b"two")
    for path in list((root / made.id).rglob(f"{lost.id}*")):
        path.unlink()
    copy = store.activate(store.duplicate(made.id).id)
    assert [f.problem for f in copy.profile.files] == ["FILE_BROKEN", None]


def test_delete_removes_folder_only_inside_root(store: ProfileStore, root: Path):
    made = create(store)
    neighbour = root.parent / "x"
    neighbour.mkdir()
    shutil.copy(root / made.id / "profile.json", neighbour)
    for bad in ("..\\x", "../x", "", ".", str(neighbour), made.id + "\\..\\..\\x"):
        with pytest.raises(ProfileNotFound):
            store.delete(bad)
    assert (neighbour / "profile.json").exists()
    store.delete(made.id)
    assert list(root.iterdir()) == []


def test_unknown_profile(store: ProfileStore):
    for missing in ("0" * 32, "..\\x"):
        for call in (
            lambda m=missing: store.save(m, "a", "", "all", (), None),
            lambda m=missing: store.duplicate(m),
            lambda m=missing: store.delete(m),
            lambda m=missing: store.add_file(m, "a.txt", b"text"),
            lambda m=missing: store.remove_file(m, "0" * 32),
            lambda m=missing: store.activate(m),
        ):
            with pytest.raises(ProfileNotFound):
                call()


# --- files -----------------------------------------------------------------


def test_add_file_counts_tokens_and_hides_names(store: ProfileStore, root: Path):
    made = create(store)
    store.add_file(made.id, "cv.txt", "Привет".encode())
    text, image = store.add_file(made.id, "..\\..\\evil.png", picture()).files
    assert (text.name, text.tokens, text.images) == ("cv.txt", 3, 0)
    assert image.name == "..\\..\\evil.png"
    assert (image.tokens, image.images) == (image_tokens(280, 560), 1)
    assert files_in(root.parent) == sorted(
        [
            "profile.json",
            f"{text.id}.txt",
            f"{text.id}.json",
            f"{image.id}.png",
            f"{image.id}.json",
            f"{image.id}.0.jpg",
        ]
    )


def test_bad_file_does_not_break_profile(store: ProfileStore, root: Path):
    made = create(store)
    good = store.add_file(made.id, "cv.txt", b"good text")
    before = files_in(root)
    for data, code in (
        (b"", "FILE_EMPTY"),
        (b"%PDF-1.7 junk", "FILE_BROKEN"),
        (bytes(20 * 1024 * 1024 + 1), "FILE_TOO_BIG"),
        (b"MZ\x00", "FILE_UNSUPPORTED"),
    ):
        with pytest.raises(FileError) as e:
            store.add_file(made.id, "bad", data)
        assert e.value.code == code
    assert files_in(root) == before
    assert store.load_all() == [good]
    after = store.add_file(made.id, "more.txt", b"more")
    texts = [d.parts for d in store.activate(made.id).usable_documents]
    assert texts == [(TextPart("good text"),), (TextPart("more"),)]
    assert [f.problem for f in after.files] == [None, None]


def test_profile_over_limit_is_refused(store: ProfileStore, root: Path):
    made = create(store)
    half = b"word " * 200_000  # 285 715 tokens
    full = store.add_file(made.id, "a.txt", half)
    before = files_in(root)
    with pytest.raises(ProfileTooBig):
        store.add_file(made.id, "b.txt", half)
    with pytest.raises(ProfileTooBig):  # too big on its own
        store.add_file(made.id, "c.txt", half * 2)
    assert store.load_all() == [full]
    assert files_in(root) == before


def test_remove_file(store: ProfileStore, root: Path):
    made = create(store)
    store.add_file(made.id, "a.png", picture())
    profile = store.add_file(made.id, "b.txt", b"text")
    left = store.remove_file(made.id, profile.files[0].id)
    assert left.files == profile.files[1:]
    assert store.remove_file(made.id, profile.files[0].id) == left  # a second click
    kept = profile.files[1].id
    assert files_in(root) == sorted(["profile.json", f"{kept}.txt", f"{kept}.json"])


# --- the parsed copy -------------------------------------------------------


def test_activate_uses_parsed_copy(store: ProfileStore, root: Path):
    made = create(store)
    store.add_file(made.id, "a.txt", b"text")
    profile = store.add_file(made.id, "a.png", picture())
    shutil.rmtree(root / made.id / "files")
    active = store.activate(made.id)
    assert active.profile == profile
    text, image = active.documents
    assert (text.name, text.parts) == ("a.txt", (TextPart("text"),))
    (part,) = image.parts
    assert isinstance(part, ImagePart)
    assert Image.open(io.BytesIO(part.data)).size == (280, 560)


@pytest.mark.parametrize("damage", ["missing", "cut", "zeros", "nested"])
@pytest.mark.parametrize("suffix", [".json", ".0.jpg"])
def test_damaged_parsed_copy_is_made_again(
    store: ProfileStore, root: Path, suffix: str, damage: str
):
    made = create(store)
    file = store.add_file(made.id, "a.png", picture()).files[0]
    expected = store.activate(made.id)
    path = root / made.id / "parsed" / (file.id + suffix)
    data = path.read_bytes()
    if damage == "missing":
        path.unlink()
    else:
        damaged = {
            "cut": data[: len(data) // 2],
            "zeros": bytes(len(data)),
            "nested": b"[" * 100_000,
        }
        path.write_bytes(damaged[damage])
    assert store.activate(made.id) == expected
    assert path.read_bytes() == data  # the next time it is ready again


def test_one_lost_file_does_not_stop_the_others(store: ProfileStore, root: Path):
    made = create(store)
    lost = store.add_file(made.id, "lost.txt", b"lost").files[0]
    store.add_file(made.id, "kept.txt", b"kept")
    (root / made.id / "parsed" / f"{lost.id}.json").write_bytes(b"{")
    (root / made.id / "files" / f"{lost.id}.txt").unlink()
    active = store.activate(made.id)
    assert [f.problem for f in active.profile.files] == ["FILE_BROKEN", None]
    assert active.documents[0].parts == ()
    assert [d.name for d in active.usable_documents] == ["kept.txt"]
    assert active.profile.tokens == estimate_tokens("kept")


def test_activate_works_when_the_disk_is_full(
    store: ProfileStore, root: Path, monkeypatch: pytest.MonkeyPatch
):
    made = create(store)
    file = store.add_file(made.id, "a.txt", b"text").files[0]
    (root / made.id / "parsed" / f"{file.id}.json").unlink()
    fail_replace(monkeypatch, "parsed")
    assert store.activate(made.id).documents[0].parts == (TextPart("text"),)


# --- damage, crashes, full disk --------------------------------------------

NO_ID = {"name": "a", "note": "", "mode": "all", "names": [], "answer_model": None}
GOOD = {**NO_ID, "id": "0" * 32}
FILE = {"id": "0" * 32, "name": "a.txt", "tokens": 1, "images": 0, "problem": None}


def test_profile_file_format(store: ProfileStore, root: Path):
    """The samples below are damaged in one place only."""
    made = create(store)
    content = json.dumps({**GOOD, "files": [FILE]})
    (root / made.id / "profile.json").write_text(content, encoding="utf-8")
    (profile,) = store.load_all()
    assert profile.name == "a"
    assert profile.files[0].name == "a.txt"


@pytest.mark.parametrize(
    "content",
    [
        "{not json",
        "",
        "\0" * 100,
        "[" * 100_000,
        "[1]",
        "{}",
        json.dumps({**GOOD, "files": 5}),
        json.dumps({**GOOD, "name": 5, "files": []}),
        json.dumps({**GOOD, "mode": "some", "files": []}),
        json.dumps({**GOOD, "names": [1], "files": []}),
        json.dumps({**GOOD, "files": [{**FILE, "id": "..\\x"}]}),
        json.dumps({**GOOD, "files": [{**FILE, "tokens": "1"}]}),
    ],
)
def test_corrupt_profile_is_skipped(
    store: ProfileStore, root: Path, caplog, content: str
):
    good, bad = create(store, "good"), create(store, "SecretName")
    (root / bad.id / "profile.json").write_text(content, encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        assert store.load_all() == [good]
    assert bad.id in caplog.text
    assert "SecretName" not in caplog.text
    assert (root / bad.id / "profile.json").exists()
    with pytest.raises(ProfileNotFound):
        store.activate(bad.id)


def test_profile_from_a_newer_version_is_read(store: ProfileStore, root: Path):
    made = create(store)
    path = root / made.id / "profile.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**data, "future": 1}), encoding="utf-8")
    assert store.load_all() == [made]


def test_odd_values_are_made_usable(store: ProfileStore, root: Path):
    """They would not fit into an event for the clients."""
    made = store.add_file(create(store).id, "a.txt", b"hello")
    folder = root / made.id
    data = json.loads((folder / "profile.json").read_text(encoding="utf-8"))
    data |= {"name": "a\ud800b", "note": "\U0001f600 \udc00", "names": ["\ud800"]}
    data["files"][0] |= {"name": "\ud800.txt", "problem": "FILE_FROM_FUTURE"}
    (folder / "profile.json").write_text(json.dumps(data), encoding="utf-8")
    parsed = folder / "parsed" / f"{made.files[0].id}.json"
    parsed.write_text(json.dumps({"parts": [{"text": "x\ud800"}]}), encoding="utf-8")

    (read,) = store.load_all()
    assert (read.name, read.note, read.names) == ("a?b", "\U0001f600 ?", ("?",))
    assert (read.files[0].name, read.files[0].problem) == ("?.txt", "FILE_BROKEN")
    assert store.activate(made.id).documents[0].parts == (TextPart("x?"),)


@pytest.mark.parametrize("code", sorted(FILE_PROBLEMS))
def test_known_problem_is_kept(store: ProfileStore, root: Path, code: str):
    made = store.add_file(create(store).id, "a.txt", b"hello")
    path = root / made.id / "profile.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["files"][0]["problem"] = code
    path.write_text(json.dumps(data), encoding="utf-8")
    assert store.load_all()[0].files[0].problem == code
    ErrorCode(code)  # type: ignore[arg-type] - the clients know it


def test_foreign_folders_and_files_are_left_alone(store: ProfileStore, root: Path):
    made = create(store)
    (root / "my notes").mkdir()
    (root / "readme.txt").write_text("x", encoding="utf-8")
    assert store.load_all() == [made]
    assert (root / "my notes").exists() and (root / "readme.txt").exists()


def test_failed_write_keeps_old_profile(
    store: ProfileStore, root: Path, monkeypatch: pytest.MonkeyPatch
):
    made = create(store)
    old = store.add_file(made.id, "a.txt", b"text")
    before = files_in(root)
    for place in ("files", "parsed", "profile.json"):
        with monkeypatch.context() as m:
            fail_replace(m, place)
            with pytest.raises(OSError):
                store.add_file(made.id, "b.png", picture())
        assert files_in(root) == before
    with monkeypatch.context() as m:
        fail_replace(m, "profile.json")
        with pytest.raises(OSError):
            store.save(made.id, "new", "", "all", (), None)
        with pytest.raises(OSError):
            store.save(None, "new", "", "all", (), None)
        with pytest.raises(OSError):
            store.duplicate(made.id)
        with pytest.raises(OSError):
            store.remove_file(made.id, old.files[0].id)
    assert ProfileStore(root).load_all() == [old]
    assert files_in(root) == before
    assert len(store.activate(made.id).usable_documents) == 1


def test_half_characters_in_names_are_replaced(store: ProfileStore):
    """Windows allows them in file names; they cannot be stored or sent."""
    half = "half \ud800"
    made = store.save(None, half, half, "all", (half,), None)
    assert (made.name, made.note, made.names) == ("half ?", "half ?", ("half ?",))
    profile = store.add_file(made.id, f"{half}.txt", b"text")
    assert profile.files[0].name == "half ?.txt"
    assert store.load_all() == [profile]
    edited = store.save(made.id, f"new {half}", "", "all", (), None)
    assert store.load_all() == [edited]


class Surprise(BaseException):
    """Not an error the store knows about."""


def test_any_failure_is_cleaned_up(
    store: ProfileStore, root: Path, monkeypatch: pytest.MonkeyPatch
):
    made = store.add_file(create(store).id, "a.txt", b"text")
    before = files_in(root)
    real = os.replace

    def replace(src, dst) -> None:
        if str(dst).endswith("profile.json"):
            raise Surprise
        real(src, dst)

    monkeypatch.setattr(os, "replace", replace)
    for call in (
        lambda: create(store),
        lambda: store.duplicate(made.id),
        lambda: store.add_file(made.id, "b.png", picture()),
        lambda: store.save(made.id, "new", "", "all", (), None),
    ):
        with pytest.raises(Surprise):
            call()
        assert files_in(root) == before
        assert len(list(root.iterdir())) == 1


def test_folder_without_profile_json_is_logged(store: ProfileStore, root: Path, caplog):
    made = create(store, "SecretName")
    (root / made.id / "profile.json").unlink()
    assert store.load_all() == []
    assert made.id in caplog.text
    assert (root / made.id).exists()


# --- files that are not the store's ----------------------------------------


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    """A folder of the user, with a file named like ours."""
    folder = tmp_path / "outside"
    folder.mkdir()
    (folder / "precious.txt").write_text("x", encoding="utf-8")
    (folder / f"{'a' * 32}.txt").write_text("x", encoding="utf-8")
    (folder / f"{'a' * 32}.json").write_text("x", encoding="utf-8")
    return folder


@pytest.mark.parametrize("sub", ["files", "parsed"])
def test_nothing_is_changed_through_a_link(
    store: ProfileStore, root: Path, outside: Path, sub: str
):
    made = create(store)
    profile = store.add_file(made.id, "a.txt", b"text")
    shutil.rmtree(root / made.id / sub)
    junction(root / made.id / sub, outside)
    before = files_in(outside)
    assert store.load_all() == [profile]
    with pytest.raises(OSError):
        store.add_file(made.id, "b.txt", b"text")
    assert len(store.activate(made.id).usable_documents) == 1
    store.duplicate(made.id)
    store.remove_file(made.id, profile.files[0].id)
    assert files_in(outside) == before
    store.delete(made.id)
    assert files_in(outside) == before


def test_removed_file_behind_a_link_stays(
    store: ProfileStore, root: Path, tmp_path: Path
):
    made = create(store)
    file = store.add_file(made.id, "a.txt", b"text").files[0]
    moved = tmp_path / "moved"
    shutil.move(root / made.id / "files", moved)
    junction(root / made.id / "files", moved)
    assert store.remove_file(made.id, file.id).files == ()
    assert files_in(moved) == [f"{file.id}.txt"]


def test_profile_folder_that_is_a_link_is_not_ours(
    store: ProfileStore, root: Path, tmp_path: Path, caplog
):
    made = create(store)
    store.add_file(made.id, "a.txt", b"text")
    moved = tmp_path / "moved"
    shutil.move(root / made.id, moved)
    junction(root / made.id, moved)
    junction(root / f"{'b' * 32}.tmp", moved)
    before = files_in(moved)
    assert store.load_all() == []
    assert made.id in caplog.text
    for call in (
        lambda: store.delete(made.id),
        lambda: store.save(made.id, "new", "", "all", (), None),
        lambda: store.activate(made.id),
    ):
        with pytest.raises(ProfileNotFound):
            call()
    assert files_in(moved) == before
    assert (root / made.id).exists()


@pytest.fixture(params=["a file", "no access"])
def unlistable(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch):
    """Makes `files` of a profile impossible to list."""

    def spoil(folder: Path) -> None:
        if request.param == "a file":
            shutil.rmtree(folder)
            folder.write_bytes(b"x")
            return
        real = os.listdir

        def listdir(path):
            if str(path).endswith(str(folder)):
                raise PermissionError(errno.EACCES, "Access is denied")
            return real(path)

        monkeypatch.setattr(os, "listdir", listdir)

    return spoil


def test_unlistable_folder_does_not_hide_profiles(
    store: ProfileStore, root: Path, caplog, unlistable
):
    first = store.add_file(create(store, "SecretA").id, "a.txt", b"text")
    second = store.add_file(create(store, "SecretB").id, "b.txt", b"text")
    unlistable(root / first.id / "files")
    leftover = root / first.id / "parsed" / f"{'1' * 32}.json"
    leftover.write_bytes(b"x")
    assert store.load_all() == [first, second]
    assert not leftover.exists()  # the other folder is swept all the same
    assert first.id in caplog.text
    assert "Secret" not in caplog.text


def test_file_is_removed_though_its_folder_is_unlistable(
    store: ProfileStore, root: Path, unlistable
):
    profile = store.add_file(create(store).id, "a.txt", b"text")
    unlistable(root / profile.id / "files")
    left = store.remove_file(profile.id, profile.files[0].id)
    assert left.files == ()
    assert store.load_all() == [left]


def test_failed_add_reports_the_first_error(
    store: ProfileStore, root: Path, monkeypatch: pytest.MonkeyPatch, unlistable
):
    profile = store.add_file(create(store).id, "a.txt", b"text")
    unlistable(root / profile.id / "files")
    fail_replace(monkeypatch, "profile.json")
    with pytest.raises(OSError) as e:
        store.add_file(profile.id, "b.txt", b"text")
    # a file instead of the folder fails earlier than the full disk
    assert e.value.errno in (errno.ENOSPC, errno.EEXIST)
    assert store.load_all() == [profile]


def test_own_files_of_the_user_stay(store: ProfileStore, root: Path):
    made = create(store)
    store.add_file(made.id, "a.txt", b"text")
    folder = root / made.id
    own = [
        folder / "files" / "mine.txt",
        folder / "files" / f"{'a' * 32}.txt.bak",
        folder / "files" / "draft.tmp",
        folder / "parsed" / "mine.json",
        folder / "notes.txt",
    ]
    for path in own:
        path.write_text("x", encoding="utf-8")
    (folder / "files" / f"{'a' * 32}.txt").mkdir()  # named like ours, but a folder
    store.load_all()
    file = store.add_file(made.id, "b.txt", b"text").files[1]
    store.remove_file(made.id, file.id)
    assert all(path.exists() for path in own)
    assert (folder / "files" / f"{'a' * 32}.txt").is_dir()


def test_leftovers_of_a_crash_are_swept(store: ProfileStore, root: Path):
    made = create(store)
    profile = store.add_file(made.id, "a.txt", b"text")
    before = files_in(root)
    folder = root / made.id
    (folder / "files" / f"{'1' * 32}.pdf").write_bytes(b"x")
    (folder / "parsed" / f"{'1' * 32}.0.jpg").write_bytes(b"x")
    (folder / "parsed" / f"{profile.files[0].id}.json.tmp").write_bytes(b"x")
    (folder / "profile.json.tmp").write_bytes(b"x")
    shutil.copytree(folder, root / f"{'2' * 32}.tmp")
    assert store.load_all() == [profile]
    assert files_in(root) == before


# --- files held open by other programs --------------------------------------


def test_short_lock_is_waited_out(store: ProfileStore, root: Path):
    made = create(store)
    handle = (root / made.id / "profile.json").open("rb")
    timer = threading.Timer(0.1, handle.close)
    timer.start()
    try:
        assert store.save(made.id, "new", "", "all", (), None).name == "new"
    finally:
        timer.join()


def test_locked_profile_is_not_half_deleted(store: ProfileStore, root: Path):
    made = create(store)
    profile = store.add_file(made.id, "a.txt", b"text")
    name = f"{profile.files[0].id}.txt"
    with (root / made.id / "files" / name).open("rb"):
        with pytest.raises(OSError):
            store.delete(made.id)
        assert store.load_all() == [profile]
        assert len(store.activate(made.id).usable_documents) == 1
    store.delete(made.id)
    assert list(root.iterdir()) == []


def test_removed_file_that_is_locked_goes_later(store: ProfileStore, root: Path):
    made = create(store)
    file = store.add_file(made.id, "a.txt", b"text").files[0]
    path = root / made.id / "files" / f"{file.id}.txt"
    with path.open("rb"):
        assert store.remove_file(made.id, file.id).files == ()
        assert path.exists()
    store.load_all()
    assert not path.exists()


def test_one_locked_leftover_does_not_stop_the_others(store: ProfileStore, root: Path):
    made = create(store)
    folder = root / made.id / "files"
    folder.mkdir()
    leftovers = [folder / f"{x * 32}.txt" for x in "abc"]
    for path in leftovers:
        path.write_bytes(b"x")
    with leftovers[0].open("rb"), leftovers[1].open("rb"):
        store.load_all()
        assert [path.exists() for path in leftovers] == [True, True, False]
    store.load_all()
    assert files_in(folder) == []


def test_deep_folder(tmp_path: Path):
    store = ProfileStore(tmp_path.joinpath(*["d" * 50] * 5))
    made = create(store)
    profile = store.add_file(made.id, "a.png", picture())
    assert store.load_all() == [profile]
    assert len(store.activate(store.duplicate(made.id).id).usable_documents) == 1
    store.delete(made.id)
    assert len(store.load_all()) == 1


# --- the rest --------------------------------------------------------------


def test_log_has_no_names_and_no_text(store: ProfileStore, root: Path, caplog):
    with caplog.at_level(logging.DEBUG):
        made = create(store, "SecretProfile")
        file = store.add_file(made.id, "SecretFile.txt", b"SecretText").files[0]
        with pytest.raises(FileError):
            store.add_file(made.id, "SecretFile.pdf", b"%PDF-SecretText")
        (root / made.id / "parsed" / f"{file.id}.json").write_bytes(b"SecretText")
        (root / made.id / "files" / f"{file.id}.txt").unlink()
        store.activate(made.id)
        store.duplicate(made.id)
        store.delete(made.id)
    assert made.id in caplog.text
    assert "Secret" not in caplog.text


def test_profiles_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert profiles_dir() == tmp_path / "Suflyor" / "profiles"
    assert profiles_dir().is_dir()
