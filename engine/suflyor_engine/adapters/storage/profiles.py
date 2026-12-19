"""Profiles on disk: %APPDATA%\\Suflyor\\profiles\\<id>.

    profile.json             what the user typed and the list of files
    files\\<file id>.<kind>   the original files
    parsed\\<file id>.json    the parsed document, its images next to it: <file id>.<n>.jpg

`profile.json` is always written last and replaced as a whole: until then a change has
not happened, and what is left of it is swept later. A folder `<id>.tmp` is a profile
being created or deleted. Calls must not overlap.

The user may keep something of their own here or put a link to another folder: only
files named as above are swept, and nothing is written or deleted through a link."""

from __future__ import annotations

import errno
import json
import logging
import os
import re
import shutil
import sys
import time
import zlib
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import TypeAdapter

from suflyor_engine.adapters.files.errors import FILE_PROBLEMS
from suflyor_engine.adapters.files.parse import (
    FILE_KINDS,
    FileError,
    document_tokens,
    file_kind,
    parse_file,
)
from suflyor_engine.core.llm_types import ContentPart, ImagePart, TextPart
from suflyor_engine.core.profile import (
    MAX_TOKENS,
    ActiveProfile,
    Document,
    Mode,
    Profile,
    ProfileFile,
)

log = logging.getLogger(__name__)

_ID = re.compile("[0-9a-f]{32}")
# Names of our files, the file id and whether the writing was not finished.
_OWN_FILES = {
    "files": re.compile(rf"([0-9a-f]{{32}})\.(?:{'|'.join(FILE_KINDS)})(\.tmp)?"),
    "parsed": re.compile(r"([0-9a-f]{32})\.(?:json|\d+\.(?:jpg|png))(\.tmp)?"),
}
_COPY = " — копия"
_MAX_NAME = 80  # the limit of the protocol
_EXTENSIONS = {"image/jpeg": "jpg", "image/png": "png"}
# An antivirus or an editor may hold a file for a moment.
_LOCK_RETRIES_S = (0.05, 0.1, 0.2, 0.3)
_PROFILE = TypeAdapter(Profile)


class ProfileNotFound(Exception):
    pass


class ProfileTooBig(Exception):
    """With the new file the profile would not fit into a prompt."""


class ProfileStore:
    """A change that fails with OSError leaves the profile as it was."""

    def __init__(self, root: Path) -> None:
        self._root = _long_path(root)

    def load_all(self) -> list[Profile]:
        """Readable profiles by name. Also removes what crashes have left behind."""
        profiles: list[Profile] = []
        for path in _entries(self._root):
            if _ID.fullmatch(path.name):
                try:
                    profile = self._read(path.name)
                except ProfileNotFound:
                    continue  # logged; the folder stays for the user to rescue
                except OSError as e:
                    log.warning("cannot read profile %s: %s", path.name, e.strerror)
                    continue
                self._sweep(profile)
                profiles.append(profile)
            elif path.suffix == ".tmp" and _ID.fullmatch(path.stem):
                _remove_folder(path)
        return sorted(profiles, key=lambda p: (p.name.casefold(), p.id))

    def save(
        self,
        id: str | None,
        name: str,
        note: str,
        mode: Mode,
        names: Iterable[str],
        answer_model: str | None,
    ) -> Profile:
        """Create a profile (`id` is None) or change one; its files stay. The
        result may differ from what was given: see `_storable`."""
        old = None if id is None else self._read(id)
        profile = Profile(
            id=old.id if old else uuid4().hex,
            name=_storable(name),
            note=_storable(note),
            mode=mode,
            names=tuple(_storable(x) for x in names),
            answer_model=answer_model,
            files=old.files if old else (),
        )
        if old:
            _write_profile(self._folder(profile.id), profile)
        else:
            self._create(profile)
        return profile

    def duplicate(self, id: str) -> Profile:
        source = self._read(id)
        name = source.name[: _MAX_NAME - len(_COPY)] + _COPY
        copy = replace(source, id=uuid4().hex, name=name)
        self._create(copy, self._folder(source.id))
        return copy

    def delete(self, id: str) -> None:
        folder = self._folder(id)
        doomed = self._temporary(id)
        try:
            # at once or not at all: fails while any file inside is open
            _retry(lambda: os.rename(folder, doomed))
        except FileNotFoundError:
            raise ProfileNotFound from None
        _remove_folder(doomed)

    def add_file(self, id: str, name: str, data: bytes) -> Profile:
        profile = self._read(id)
        name = _storable(name)
        started = time.perf_counter()
        try:
            document = parse_file(name, data)
        except FileError as e:
            log.warning("profile %s: file refused: %s", id, e.code)
            if e.code == "PROFILE_TOO_BIG":
                raise ProfileTooBig from None
            raise
        tokens = document_tokens(document)
        parsed_ms = (time.perf_counter() - started) * 1000
        if profile.tokens + tokens > MAX_TOKENS:
            log.warning("profile %s: file refused: %d tokens more", id, tokens)
            raise ProfileTooBig
        images = sum(isinstance(p, ImagePart) for p in document.parts)
        file = ProfileFile(uuid4().hex, name, tokens, images, None)
        updated = replace(profile, files=(*profile.files, file))
        kind = file_kind(name, data)
        folder = self._folder(id)
        try:
            _write(folder / "files" / f"{file.id}.{kind}", data)
            _write_parsed(folder, file.id, document)
            _write_profile(folder, updated)
        except BaseException:  # whatever it is, nothing must be left of the file
            self._sweep(profile)
            raise
        log.info(
            "profile %s: file %s added: %s, %d KB, %d tokens, %d images, "
            "parsed in %.0f ms, %.0f ms in all",
            id,
            file.id,
            kind,
            len(data) // 1024,
            tokens,
            images,
            parsed_ms,
            (time.perf_counter() - started) * 1000,
        )
        return updated

    def remove_file(self, id: str, file_id: str) -> Profile:
        """A file that is not there (a second click) is not an error."""
        profile = self._read(id)
        files = tuple(f for f in profile.files if f.id != file_id)
        if files == profile.files:
            return profile
        updated = replace(profile, files=files)
        _write_profile(self._folder(id), updated)
        self._sweep(updated)
        return updated

    def activate(self, id: str) -> ActiveProfile:
        """The profile with its documents. A file that can no longer be read gets
        `problem` here only: on disk it stays as it is, the damage may be temporary."""
        profile = self._read(id)
        folder = self._folder(id)
        files: list[ProfileFile] = []
        documents: list[Document] = []
        for file in profile.files:
            document = _read_parsed(folder, file) or _parse_again(folder, file)
            if document is None:
                file = replace(file, problem="FILE_BROKEN")
                document = Document(file.name, ())
            files.append(file)
            documents.append(document)
        return ActiveProfile(replace(profile, files=tuple(files)), tuple(documents))

    def _folder(self, id: str) -> Path:
        """The only way from an id to a path: nothing else can get into it."""
        if not _ID.fullmatch(id):
            raise ProfileNotFound
        folder = self._root / id
        if _is_link(folder):
            log.warning("profile %s is a link, skipped", id)
            raise ProfileNotFound
        return folder

    def _temporary(self, id: str) -> Path:
        return self._root / f"{id}.tmp"

    def _read(self, id: str) -> Profile:
        folder = self._folder(id)
        try:
            raw = _retry((folder / "profile.json").read_bytes)
        except FileNotFoundError:
            if folder.exists():
                log.warning("profile %s has no profile.json, skipped", id)
            raise ProfileNotFound from None
        try:
            text = _storable(json.dumps(json.loads(raw), ensure_ascii=False))
            profile = _PROFILE.validate_json(text, strict=True)
            if not all(_ID.fullmatch(f.id) for f in profile.files):
                raise ValueError("bad file id")
        # nested too deep or damaged; the message may quote the profile
        except (ValueError, RecursionError):
            log.warning("profile %s is corrupt, skipped", id)
            raise ProfileNotFound from None
        files = tuple(
            f
            if f.problem is None or f.problem in FILE_PROBLEMS
            else replace(f, problem="FILE_BROKEN")  # from a newer version
            for f in profile.files
        )
        return replace(profile, id=id, files=files)

    def _create(self, profile: Profile, source: Path | None = None) -> None:
        """Make the folder aside and put it in place when it is complete."""
        folder = self._temporary(profile.id)
        try:
            folder.mkdir(parents=True)
            if source:
                _copy_files(source, folder, profile)
            _write_profile(folder, profile)
            _retry(lambda: os.rename(folder, self._folder(profile.id)))
        except BaseException:
            _remove_folder(folder)
            raise

    def _sweep(self, profile: Profile) -> None:
        """Delete our files that are not in the profile (any more). Never raises: by
        now the change is saved, or an error is on its way to the caller."""
        ids = {f.id for f in profile.files}
        folder = self._root / profile.id
        doomed = [folder / "profile.json.tmp"]
        for sub in _OWN_FILES:
            try:
                own = _own_files(folder / sub)
            except OSError as e:
                log.warning(
                    "profile %s: cannot list %s: %s", profile.id, sub, e.strerror
                )
                continue
            doomed += [p for p, file_id, tmp in own if tmp or file_id not in ids]
        for delay in (0, *_LOCK_RETRIES_S):  # one wait for all, however many there are
            if doomed:
                time.sleep(delay)
                doomed = [path for path in doomed if not _deleted(path)]
        if doomed:  # they do no harm and go next time
            log.warning("profile %s: %d leftovers stay", profile.id, len(doomed))


def _storable(text: str) -> str:
    """Windows allows half of a surrogate pair in a file name, and JSON allows it in
    a string. It can be neither stored nor sent, so it becomes "?"."""
    return text.encode("utf-8", errors="replace").decode("utf-8")


def _long_path(path: Path) -> Path:
    """Windows limits ordinary paths to 260 characters; this form has no limit."""
    full = os.path.abspath(path)
    if sys.platform != "win32" or full.startswith("\\\\?\\"):
        return Path(full)
    if full.startswith("\\\\"):  # a network folder
        return Path("\\\\?\\UNC\\" + full[2:])
    return Path("\\\\?\\" + full)


def _retry[T](action: Callable[[], T]) -> T:
    for delay in _LOCK_RETRIES_S:
        try:
            return action()
        except PermissionError:
            time.sleep(delay)
    return action()


def _entries(folder: Path) -> list[Path]:
    try:
        return list(folder.iterdir())
    except FileNotFoundError:
        return []


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _own_files(folder: Path) -> list[tuple[Path, str, bool]]:
    """Files of the store in `files` or `parsed`: path, file id, unfinished or not."""
    if _is_link(folder):
        return []
    found: list[tuple[Path, str, bool]] = []
    for path in _entries(folder):
        match = _OWN_FILES[folder.name].fullmatch(path.name)
        if match and path.is_file() and not path.is_symlink():
            found.append((path, match[1], match[2] is not None))
    return found


def _deleted(path: Path) -> bool:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        return False
    return True


def _remove_folder(folder: Path) -> None:
    """Never raises, like `_sweep`."""
    try:
        if not _is_link(folder):
            _retry(lambda: shutil.rmtree(folder))
    except FileNotFoundError:
        pass
    except OSError as e:  # load_all tries again
        log.warning("folder %s stays: %s", folder.name, e.strerror)


def _copy_files(source: Path, target: Path, profile: Profile) -> None:
    """Files missing in a damaged profile are missing in its copy."""
    ids = {f.id for f in profile.files}
    for sub in _OWN_FILES:
        (target / sub).mkdir()
        for path, file_id, unfinished in _own_files(source / sub):
            if file_id in ids and not unfinished:
                copy = target / sub / path.name
                _retry(lambda p=path, c=copy: shutil.copyfile(p, c))


def _write(path: Path, data: bytes) -> None:
    """All or nothing: the old file stays until the new one is on the disk."""
    path.parent.mkdir(exist_ok=True)
    if _is_link(path.parent):
        raise OSError(errno.EPERM, "the folder is a link")
    tmp = path.with_name(path.name + ".tmp")
    try:
        with tmp.open("wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        _retry(lambda: os.replace(tmp, path))
    except BaseException:
        with suppress(OSError):
            tmp.unlink()
        raise


def _write_profile(folder: Path, profile: Profile) -> None:
    content = json.dumps(asdict(profile), indent=2, ensure_ascii=False)
    _write(folder / "profile.json", content.encode())


def _image_path(folder: Path, file_id: str, number: int, media_type: str) -> Path:
    return folder / "parsed" / f"{file_id}.{number}.{_EXTENSIONS[media_type]}"


def _write_parsed(folder: Path, file_id: str, document: Document) -> None:
    parts: list[dict[str, Any]] = []
    for number, part in enumerate(document.parts):
        if isinstance(part, TextPart):
            parts.append({"text": part.text})
        else:
            _write(_image_path(folder, file_id, number, part.media_type), part.data)
            parts.append(
                {"media_type": part.media_type, "crc32": zlib.crc32(part.data)}
            )
    content = json.dumps({"parts": parts})
    _write(folder / "parsed" / f"{file_id}.json", content.encode())


def _read_parsed(folder: Path, file: ProfileFile) -> Document | None:
    try:
        raw = _retry((folder / "parsed" / f"{file.id}.json").read_bytes)
        parts = [
            _read_part(folder, file.id, number, item)
            for number, item in enumerate(json.loads(raw)["parts"])
        ]
    # damaged JSON may have any shape, or be nested too deep
    except (OSError, ValueError, LookupError, TypeError, RecursionError) as e:
        log.warning("parsed copy of file %s: %s", file.id, type(e).__name__)
        return None
    return Document(file.name, tuple(parts)) if parts else None


def _read_part(
    folder: Path, file_id: str, number: int, item: dict[str, Any]
) -> ContentPart:
    if "text" in item:
        if not isinstance(item["text"], str):
            raise TypeError("text is not a string")
        return TextPart(_storable(item["text"]))
    media_type = item["media_type"]
    data = _retry(_image_path(folder, file_id, number, media_type).read_bytes)
    if zlib.crc32(data) != item["crc32"]:
        raise ValueError("damaged image")
    return ImagePart(media_type, data)


def _parse_again(folder: Path, file: ProfileFile) -> Document | None:
    try:
        path = next(
            p
            for kind in FILE_KINDS
            if (p := folder / "files" / f"{file.id}.{kind}").exists()
        )
        document = parse_file(path.name, _retry(path.read_bytes))
    except (StopIteration, OSError, FileError) as e:
        log.warning("file %s is lost: %s", file.id, type(e).__name__)
        return None
    try:
        _write_parsed(folder, file.id, document)
    except OSError as e:  # the document is here anyway
        log.warning("parsed copy of file %s not saved: %s", file.id, e.strerror)
    return replace(document, name=file.name)
