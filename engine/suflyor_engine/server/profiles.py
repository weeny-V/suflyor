"""Commands `profiles.*`, the list of profiles for the clients and the active one.

The store reads and writes files, and parsing one may take seconds. So each command is
a task of its own, not part of the client's message loop, and the store works in a
thread. `_lock` runs the commands one at a time, in the order they came and after the
selected profile has been read at the start: the store needs that, and the last profile
selected is the one that stays.

`active` is the profile for the prompts with its documents in memory. It is replaced as
a whole, together with the snapshot that tells the clients about it.
"""

from __future__ import annotations

import asyncio
import base64
import logging
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import replace
from typing import Any

from suflyor_engine.adapters.files.errors import FileError
from suflyor_engine.adapters.storage.profiles import (
    ProfileNotFound,
    ProfileStore,
    ProfileTooBig,
)
from suflyor_engine.adapters.storage.settings import SettingsNotSaved
from suflyor_engine.core.answer_errors import log_crash
from suflyor_engine.core.profile import ActiveProfile, Document, Profile
from suflyor_engine.server.events import Send, make_error
from suflyor_engine.server.protocol_models import (
    ErrorEvent,
    ProfilesAddFileCommand,
    ProfilesDeleteCommand,
    ProfilesDuplicateCommand,
    ProfilesRemoveFileCommand,
    ProfilesSaveCommand,
    ProfilesSelectCommand,
    ProfilesStateEvent,
)

log = logging.getLogger(__name__)

# On exit: enough for a big scan to be parsed and saved, and no longer than the speech
# streams are given.
CLOSE_TIMEOUT_S = 1.0

ProfileCommand = (
    ProfilesSaveCommand
    | ProfilesDuplicateCommand
    | ProfilesDeleteCommand
    | ProfilesSelectCommand
    | ProfilesAddFileCommand
    | ProfilesRemoveFileCommand
)


class _BadData(Exception):
    """The content of a file is not base64."""


def _item(profile: Profile) -> dict[str, Any]:
    return {
        "id": profile.id,
        "name": profile.name,
        "note": profile.note,
        "mode": profile.mode,
        "names": list(profile.names),
        "answer_model": profile.answer_model,
        "files": [
            {
                "id": f.id,
                "name": f.name,
                "tokens": f.tokens,
                "images": f.images,
                "problem": f.problem,
            }
            for f in profile.files
        ],
        "tokens": profile.tokens,
    }


def _without_documents(profile: Profile) -> ActiveProfile:
    """As if every file was damaged."""
    files = tuple(replace(f, problem="FILE_BROKEN") for f in profile.files)
    documents = tuple(Document(f.name, ()) for f in files)
    return ActiveProfile(replace(profile, files=files), documents)


class ProfilesController:
    def __init__(
        self,
        store: ProfileStore,
        broadcast: Send,
        save_selection: Callable[[str | None], Awaitable[object]],
        active_changed: Callable[[], Awaitable[None]],
    ) -> None:
        """`save_selection` raises SettingsNotSaved. `active_changed` is called when the
        prompts are to be made from something else than before."""
        self.active: ActiveProfile | None = None
        self._store = store
        self._broadcast = broadcast
        self._save_selection = save_selection
        self._active_changed = active_changed
        self._profiles: dict[str, Profile] = {}  # as they are on the disk
        self._active_id: str | None = None  # ahead of `active` only after the start
        self._lock = asyncio.Lock()
        self._tasks: set[asyncio.Task[None]] = set()
        self._closing = False

    async def load(self, selected: str | None) -> None:
        """Before the first client. The files of the selected profile are read after
        that, in the background, but before any command: a command must find the
        profile active, and not be undone when the files are there at last."""
        try:
            profiles = await asyncio.to_thread(self._store.load_all)
        except Exception as e:
            log_crash("cannot list the profiles", e)
            return
        self._profiles = {p.id: p for p in profiles}
        if selected in self._profiles:
            self._active_id = selected
            self._spawn(self._activate_on_start(self._profiles[selected]))

    def state(self) -> ProfilesStateEvent:
        """The active profile is shown as it was read: with the files that are damaged."""
        profiles = dict(self._profiles)
        if self.active is not None:
            profiles[self.active.profile.id] = self.active.profile
        items = sorted(profiles.values(), key=lambda p: (p.name.casefold(), p.id))
        return ProfilesStateEvent.model_validate(
            {
                "type": "profiles.state",
                "items": [_item(p) for p in items],
                "active_id": self._active_id,
            }
        )

    def submit(self, cmd: ProfileCommand, reply: Send) -> None:
        """Start a command. It goes on if the client leaves: the next one in the queue
        must not meet it half done in the store."""
        if not self._closing:
            self._spawn(self._run(cmd, reply))

    async def aclose(self) -> None:
        """Accept no more commands and finish those accepted, if there is time. Safe to
        call again."""
        self._closing = True
        tasks = list(self._tasks)
        if not tasks:
            return
        _, left = await asyncio.wait(tasks, timeout=CLOSE_TIMEOUT_S)
        if left:
            log.warning("profiles: %d changes not finished on exit", len(left))
        for task in left:
            task.cancel()
        await asyncio.gather(*left, return_exceptions=True)

    # --- commands -----------------------------------------------------

    async def _run(self, cmd: ProfileCommand, reply: Send) -> None:
        async with self._lock:
            try:
                await self._execute(cmd)
            except Exception as e:
                reply(self._error(cmd, e))
                if isinstance(e, ProfileNotFound) and cmd.id in self._profiles:
                    await self._forget(cmd.id)  # somebody has deleted the folder

    async def _execute(self, cmd: ProfileCommand) -> None:
        match cmd:
            case ProfilesSelectCommand():
                await self._select(cmd.id)
                return
            case ProfilesDeleteCommand():
                await asyncio.to_thread(self._store.delete, cmd.id)
                await self._forget(cmd.id)
                return
            case ProfilesSaveCommand():
                profile = await asyncio.to_thread(
                    self._store.save,
                    cmd.id,
                    cmd.name,
                    cmd.note,
                    cmd.mode.root,
                    [name.root for name in cmd.names],
                    cmd.answer_model,
                )
            case ProfilesDuplicateCommand():
                profile = await asyncio.to_thread(self._store.duplicate, cmd.id)
            case ProfilesAddFileCommand():
                profile = await asyncio.to_thread(self._add_file, cmd)
            case ProfilesRemoveFileCommand():
                profile = await asyncio.to_thread(
                    self._store.remove_file, cmd.id, cmd.file_id
                )
        self._profiles[profile.id] = profile
        if profile.id == self._active_id:
            await self._activate_selected(profile)
        else:
            self._broadcast(self.state())

    def _add_file(self, cmd: ProfilesAddFileCommand) -> Profile:
        try:
            data = base64.b64decode(cmd.data, validate=True)
        except ValueError:
            raise _BadData from None
        return self._store.add_file(cmd.id, cmd.name, data)

    @staticmethod
    def _error(cmd: ProfileCommand, e: Exception) -> ErrorEvent:
        what = f"{cmd.type} failed"
        match e:
            case ProfileNotFound():
                code = "PROFILE_NOT_FOUND"
            case ProfileTooBig():
                code = "PROFILE_TOO_BIG"
            case FileError():
                code = e.code
            case SettingsNotSaved():
                code = "SETTINGS_SAVE_FAILED"
            case _BadData():
                code = "BAD_MESSAGE"
            case OSError():  # its message has the path, and that has the user's name
                log.error("%s: %s %s", what, type(e).__name__, e.strerror)
                code = "PROFILE_SAVE_FAILED"
            case _:
                log_crash(what, e)
                code = "PROFILE_SAVE_FAILED"
        details = (
            {"file": cmd.name} if isinstance(cmd, ProfilesAddFileCommand) else None
        )
        return make_error(code, f"{what}: {type(e).__name__}", details)

    # --- the active profile -------------------------------------------

    async def _select(self, id: str | None) -> None:
        active = None
        if id is not None:
            active = await asyncio.to_thread(self._store.activate, id)
        await self._save_selection(id)
        await self._set_active(active)

    async def _activate_on_start(self, profile: Profile) -> None:
        async with self._lock:
            await self._activate_selected(profile)

    async def _activate_selected(self, profile: Profile) -> None:
        """Read the selected profile (again). Whatever happens, the prompts must not go
        on with what it was before."""
        try:
            active = await asyncio.to_thread(self._store.activate, profile.id)
        except Exception as e:
            log_crash(f"cannot read the active profile {profile.id}", e)
            active = _without_documents(profile)
        await self._set_active(active)

    async def _forget(self, id: str) -> None:
        """The profile is not on the disk any more."""
        self._profiles.pop(id, None)
        if id != self._active_id:
            self._broadcast(self.state())
            return
        await self._set_active(None)
        try:
            await self._save_selection(None)
        except SettingsNotSaved:
            pass  # logged; a selection that does not exist is ignored on start

    async def _set_active(self, active: ActiveProfile | None) -> None:
        changed = active != self.active
        self.active = active
        self._active_id = active.profile.id if active else None
        self._broadcast(self.state())
        if changed:
            await self._active_changed()

    # --- tasks --------------------------------------------------------

    def _spawn(self, work: Coroutine[Any, Any, None]) -> None:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._finished)

    def _finished(self, task: asyncio.Task[None]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and (e := task.exception()) is not None:
            log_crash("profiles", e)
