"""Entrypoint: python -m suflyor_engine --port P --token T."""

from __future__ import annotations

import argparse
import asyncio
import logging
import logging.handlers
import sys
from pathlib import Path

from suflyor_engine import paths
from suflyor_engine.adapters.audio.wasapi_loopback import WasapiLoopbackSource
from suflyor_engine.core.audio_service import AudioService, AudioSink
from suflyor_engine.core.recorder import WavRecorder
from suflyor_engine.server.app import EngineServer

VERSION = "0.1.0"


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


async def run(port: int, token: str, recordings: Path) -> None:
    def factory(sink: AudioSink) -> AudioService:
        return AudioService(WasapiLoopbackSource, sink, WavRecorder(recordings))

    server = EngineServer(token, factory, VERSION)
    await server.serve(port, on_listening=_announce_ready)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="suflyor_engine")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--token", required=True)
    args = parser.parse_args(argv)
    setup_logging(paths.logs_dir())
    log = logging.getLogger("suflyor_engine")
    log.info("engine starting on port %d", args.port)
    try:
        asyncio.run(run(args.port, args.token, paths.recordings_dir()))
    except KeyboardInterrupt:
        pass
    except Exception:
        log.exception("engine crashed")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
