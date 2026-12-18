import io
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from suflyor_engine.__main__ import watch_stdin


def _watch(text: str) -> tuple[int, io.StringIO]:
    stream = io.StringIO(text)
    calls: list[None] = []
    watch_stdin(stream, lambda: calls.append(None))
    return len(calls), stream


def test_watch_stdin_shutdown_line_triggers_once_and_stops_reading() -> None:
    calls, stream = _watch("hello\nSHUTDOWN\nafter\n")
    assert calls == 1
    assert stream.read() == "after\n"


def test_watch_stdin_accepts_crlf() -> None:
    calls, stream = _watch("SHUTDOWN\r\nafter\r\n")
    assert calls == 1
    assert stream.read() == "after\r\n"


def test_watch_stdin_eof_triggers_shutdown() -> None:
    calls, _ = _watch("noise\nmore noise\n")
    assert calls == 1


def test_watch_stdin_empty_stream_triggers_shutdown() -> None:
    calls, _ = _watch("")
    assert calls == 1


def test_watch_stdin_read_error_triggers_shutdown() -> None:
    stream = io.StringIO("x\n")
    stream.close()
    calls: list[None] = []
    watch_stdin(stream, lambda: calls.append(None))
    assert len(calls) == 1


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start_engine(tmp_path: Path) -> subprocess.Popen[str]:
    env = {**os.environ, "APPDATA": str(tmp_path)}
    proc = subprocess.Popen(
        [sys.executable, "-m", "suflyor_engine", "--port", str(_free_port())]
        + ["--token", "t"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env=env,
    )
    assert proc.stdout is not None
    assert proc.stdout.readline().strip() == "READY"
    return proc


@pytest.mark.parametrize("how", ["shutdown_line", "eof"])
def test_engine_exits_gracefully_on_stdin_signal(tmp_path: Path, how: str) -> None:
    proc = _start_engine(tmp_path)
    assert proc.stdin is not None
    try:
        if how == "shutdown_line":
            proc.stdin.write("SHUTDOWN\n")
            proc.stdin.flush()
        else:
            proc.stdin.close()
        assert proc.wait(timeout=15) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    log = (tmp_path / "Suflyor" / "logs" / "engine.log").read_text("utf-8")
    assert "shutdown requested" in log
