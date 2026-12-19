"""The saved keys as the clients see them: which are there and what is known about them.

A verdict is the last definite answer of a provider about the saved key: accepted or
refused, and when. It comes from a check or from real use (`server/key_watch.py`). No
network, no money, limits and crashes say nothing about the key and change nothing.

A verdict names the key it is about, and counts only if that is still the saved one. So
the result of a check, or of a request, that began before the key was replaced is dropped.

The verdict is forgotten in the settings file before the key is replaced, so that a new key
is not shown with the verdict of another, whatever goes wrong between the two. Only a file
that another program holds is not waited for: the key matters more than what is known of it.

`_lock` keeps the key store, `verdicts` and the order of `keys.state` events in step.
What runs under it goes on if the client that asked has left. Nothing on the way of an
answer waits for it: `used` only starts a task.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Mapping

from pydantic import BaseModel

from suflyor_engine.adapters.storage.settings import KeyVerdict
from suflyor_engine.core.stt_types import KeyStore, SttError
from suflyor_engine.core.transcript_service import ERROR_CODES
from suflyor_engine.server.events import Send, make_error
from suflyor_engine.server.finishing import Finishing
from suflyor_engine.server.protocol_models import KeysStateEvent

log = logging.getLogger(__name__)

CLAUDE = "anthropic"
PROVIDERS = ("soniox", "gladia", CLAUDE)
CHECK_TIMEOUT_S = 10.0
CLOSE_TIMEOUT_S = 0.5  # for a verdict learned just before the exit
FORGET_WAIT_S = 0.2  # well within CLOSE_TIMEOUT_S: the key must still be stored

KeyCheck = Callable[[str], Awaitable[None]]


class KeysController:
    def __init__(
        self,
        store: KeyStore,
        checkers: Mapping[str, KeyCheck],
        broadcast: Send,
        save_verdicts: Callable[[], Awaitable[None]],
        *,
        check_timeout_s: float = CHECK_TIMEOUT_S,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """`save_verdicts` writes `verdicts` as they are when it gets to the file."""
        self.verdicts: dict[str, KeyVerdict] = {}
        self._store = store
        self._checkers = dict(checkers)
        self._broadcast = broadcast
        self._save_verdicts = save_verdicts
        self._check_timeout_s = check_timeout_s
        self._clock = clock
        self._lock = asyncio.Lock()
        self._work = Finishing()
        self._unsaved = False  # the file does not have `verdicts` as they are
        self._closing = False

    # --- state --------------------------------------------------------

    async def snapshot(self) -> list[BaseModel]:
        """For a new client. A change is in it or comes after."""
        try:
            async with self._lock:
                return [await self._state()]
        except Exception as e:  # e.g. no keyring backend: the rest still arrives
            log.exception("cannot read the saved keys")
            # the main window waits for a keys.state: it gets one with no key known
            return [
                make_error("STT_FAILED", f"cannot read the keys: {type(e).__name__}"),
                self._event(dict.fromkeys(PROVIDERS, False)),
            ]

    async def _state(self, changed: str | None = None) -> KeysStateEvent:
        def read() -> dict[str, bool]:
            return {p: bool(self._store.get(p)) for p in PROVIDERS}

        return self._event(await asyncio.to_thread(read), changed)

    def _event(
        self, present: dict[str, bool], changed: str | None = None
    ) -> KeysStateEvent:
        return KeysStateEvent.model_validate(
            {
                "type": "keys.state",
                **present,
                "verdicts": [
                    {"provider": p, "ok": v.ok, "at": v.at}
                    for p, v in self.verdicts.items()
                    if present[p]
                ],
                "changed": changed,
            }
        )

    # --- changes ------------------------------------------------------

    async def save(self, provider: str, key: str) -> None:
        """Save the key, or delete it if it is empty. Raises what the key store raises;
        then the old key is still there, as one that has not been checked."""
        await self._work.run(self._replace(provider, key))

    async def _replace(self, provider: str, key: str) -> None:
        async with self._lock:  # the last event tells the final state
            forgotten = self.verdicts.pop(provider, None)
            # a held file must not keep the key from being stored before the exit
            forgetting = self._work.start(self._save())
            await asyncio.wait({forgetting}, timeout=FORGET_WAIT_S)
            try:
                if key:
                    await asyncio.to_thread(self._store.set, provider, key)
                else:
                    await asyncio.to_thread(self._store.delete, provider)
            except Exception:
                if forgotten is not None:
                    self._broadcast(await self._state())
                raise
            self._broadcast(await self._state(changed=provider))

    async def check_stt(self, provider: str) -> str | None:
        """The error code, or None if the provider accepts the key."""
        try:
            key = await asyncio.to_thread(self._store.get, provider)
        except Exception:
            log.exception("cannot read the %s key", provider)
            return "STT_FAILED"
        if not key:
            return "STT_NO_KEY"
        try:
            async with asyncio.timeout(self._check_timeout_s):
                await self._checkers[provider](key)
        except TimeoutError:
            return "STT_NETWORK"
        except SttError as e:
            if e.kind == "bad_key":
                await self.checked(provider, key, False)
            return ERROR_CODES[e.kind]
        except Exception:
            log.exception("%s key check failed unexpectedly", provider)
            return "STT_FAILED"
        await self.checked(provider, key, True)
        return None

    # --- verdicts -----------------------------------------------------

    async def checked(self, provider: str, key: str, ok: bool) -> None:
        """The answer to a check of `key`. Returns when the clients know it."""
        await self._work.run(self._note(provider, key, ok, renew=True))

    def used(self, provider: str, key: str, ok: bool) -> None:
        """`key` has worked, or was refused, in real use. Called for every request:
        costs nothing unless that is news."""
        if not self._is_known(provider, ok):
            self._work.start(self._note(provider, key, ok, renew=False))

    def _is_known(self, provider: str, ok: bool) -> bool:
        old = self.verdicts.get(provider)
        return old is not None and old.ok == ok

    async def _note(self, provider: str, key: str, ok: bool, *, renew: bool) -> None:
        try:
            async with self._lock:
                if not renew and self._is_known(provider, ok):
                    return
                if await asyncio.to_thread(self._store.get, provider) != key:
                    return  # another key is saved by now, or none
                self.verdicts[provider] = KeyVerdict(ok, int(self._clock()))
                await self._save()
                self._broadcast(await self._state())
        except Exception:  # what was asked of the provider matters more
            log.exception("cannot note what is known about the %s key", provider)
            return
        log.info("%s key: %s", provider, "works" if ok else "refused")

    async def _save(self) -> None:
        """Without the file the verdicts are known until the engine stops. Any later
        write brings the file up to date, the last chance is `aclose`."""
        self._unsaved = True  # also while it is under way: `aclose` may look then
        try:
            await self._save_verdicts()
            self._unsaved = False
        except Exception as e:  # its text may have the path, and that the user's name
            reason = e.strerror if isinstance(e, OSError) else ""
            log.warning(
                "cannot save what is known about the keys: %s: %s",
                type(e).__name__,
                reason,
            )

    async def aclose(self) -> None:
        """Wait a moment for what was learned last. Safe to call again."""
        if not self._closing:
            self._closing = True
            self._work.start(self._save_again())
        await self._work.aclose(CLOSE_TIMEOUT_S)

    async def _save_again(self) -> None:
        async with self._lock:  # after the changes under way
            if self._unsaved:
                await self._save()
