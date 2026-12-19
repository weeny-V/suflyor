"""Entrypoint: python -m suflyor_engine --port P --token T."""

from __future__ import annotations

import argparse
import asyncio
import logging
import logging.handlers
import os
import sys
import threading
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import NoReturn, TextIO

from suflyor_engine import paths
from suflyor_engine.adapters.audio.base import AudioSource
from suflyor_engine.adapters.audio.wasapi_loopback import WasapiLoopbackSource
from suflyor_engine.adapters.llm.claude import ClaudeClient
from suflyor_engine.adapters.screen.grab import PillowGrabber
from suflyor_engine.adapters.storage.keys import KeyringKeyStore
from suflyor_engine.adapters.storage.profiles import ProfileStore
from suflyor_engine.adapters.storage.settings import SettingsStore
from suflyor_engine.adapters.stt.gladia import check_gladia_key, connect_gladia
from suflyor_engine.adapters.stt.soniox import check_soniox_key, connect_soniox
from suflyor_engine.core.audio_service import AudioService, AudioSink
from suflyor_engine.core.llm_types import LlmClient
from suflyor_engine.core.recorder import WavRecorder
from suflyor_engine.core.screen_types import ScreenGrabber
from suflyor_engine.core.stt_types import KeyStore
from suflyor_engine.server.app import EngineServer, KeyCheck, SttConnector

VERSION = "0.1.0"
SHUTDOWN_LINE = "SHUTDOWN"

log = logging.getLogger("suflyor_engine")


def setup_logging(log_dir: Path) -> None:
    """Log to a rotating file only: stdout is reserved for the READY line."""
    handler = logging.handlers.RotatingFileHandler(
        log_dir / "engine.log", maxBytes=1_000_000, backupCount=4, encoding="utf-8"
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)


def _announce_ready() -> None:
    print("READY", flush=True)


def watch_stdin(stream: TextIO, on_shutdown: Callable[[], None]) -> None:
    """Read lines until SHUTDOWN, EOF or a broken stream, then call on_shutdown once.

    The shell holds our stdin pipe open while it lives, so EOF means the shell
    is gone: an orphaned engine stops by itself.
    """
    try:
        for line in stream:
            if line.strip() == SHUTDOWN_LINE:
                break
    except (OSError, ValueError):
        pass
    on_shutdown()


async def run(
    port: int,
    token: str,
    recordings: Path,
    *,
    source_factory: Callable[[], AudioSource] = WasapiLoopbackSource,
    stdin: TextIO | None = sys.stdin,
    key_store: KeyStore | None = None,
    settings_store: SettingsStore | None = None,
    connectors: Mapping[str, SttConnector] | None = None,
    checkers: Mapping[str, KeyCheck] | None = None,
    llm: LlmClient | None = None,
    profiles: ProfileStore | None = None,
    grabber: ScreenGrabber | None = None,
) -> None:
    """Serve until SHUTDOWN/EOF on stdin. The keyword arguments replace the real
    Credential Manager, data folder, providers and screen (tests)."""

    def factory(sink: AudioSink) -> AudioService:
        return AudioService(source_factory, sink, WavRecorder(recordings))

    if settings_store is None:
        settings_store = SettingsStore(await asyncio.to_thread(paths.settings_file))
    if profiles is None:
        profiles = ProfileStore(await asyncio.to_thread(paths.profiles_dir))
    server = EngineServer(
        token,
        factory,
        VERSION,
        key_store=key_store if key_store is not None else KeyringKeyStore(),
        settings_store=settings_store,
        connectors=connectors
        if connectors is not None
        else {"soniox": connect_soniox, "gladia": connect_gladia},
        checkers=checkers
        if checkers is not None
        else {"soniox": check_soniox_key, "gladia": check_gladia_key},
        llm=llm if llm is not None else ClaudeClient(),
        profiles=profiles,
        grabber=grabber if grabber is not None else PillowGrabber(),
    )
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()

    def request_stop() -> None:
        loop.call_soon_threadsafe(stop.set)

    if stdin is not None:
        threading.Thread(
            target=watch_stdin,
            args=(stdin, request_stop),
            name="stdin-watch",
            daemon=True,
        ).start()

    serving = asyncio.create_task(server.serve(port, on_listening=_announce_ready))
    stopping = asyncio.create_task(stop.wait())
    await asyncio.wait({serving, stopping}, return_when=asyncio.FIRST_COMPLETED)
    if serving.done():
        stopping.cancel()
        serving.result()  # re-raise a server crash
        return
    log.info("shutdown requested")
    # While clients are still connected: drop the answers, close the speech streams,
    # finish an active recording and deliver record.saved. Only then cancel serve(),
    # which closes every connection.
    try:
        await server.shutdown()
    except Exception:
        log.exception("error while finishing before shutdown")
    serving.cancel()
    for result in await asyncio.gather(serving, return_exceptions=True):
        if isinstance(result, Exception):
            log.error("error during shutdown", exc_info=result)
    log.info("engine stopped")


def main(argv: list[str] | None = None) -> NoReturn:
    parser = argparse.ArgumentParser(prog="suflyor_engine")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--token", required=True)
    args = parser.parse_args(argv)
    setup_logging(paths.logs_dir())
    log.info("engine starting on port %d", args.port)
    code = 0
    try:
        # Neither asyncio.run() nor a normal exit: both wait for every worker thread,
        # and one may be importing the SDK or parsing a file, which cannot be stopped.
        # run() has closed everything that has to be closed; a file being written is
        # replaced as a whole or not at all.
        asyncio.Runner().run(run(args.port, args.token, paths.recordings_dir()))
    except KeyboardInterrupt:
        pass
    except Exception:
        log.exception("engine crashed")
        code = 1
    logging.shutdown()
    os._exit(code)


if __name__ == "__main__":
    main()
