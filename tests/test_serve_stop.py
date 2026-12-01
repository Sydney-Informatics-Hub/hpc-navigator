"""Ctrl+C stops ``hpcnav serve`` within seconds, even with a page's live-update stream open
(it used to wait for the stream forever, 2026-10-27)."""

from __future__ import annotations

import http.client
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_ctrl_c_stops_with_a_live_stream_open(tmp_path: Path) -> None:
    port = free_port()
    env = {**os.environ, "HPCNAV_HOME": str(tmp_path / "home")}  # no site: nothing is read
    proc = subprocess.Popen(
        [str(Path(sys.executable).parent / "hpcnav"), "serve", "--port", str(port)],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(100):
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("GET", "/api/stream")
                stream = conn.getresponse()
                break
            except OSError:
                time.sleep(0.1)
        else:
            raise AssertionError("the server didn't start")
        assert stream.status == 200 and stream.readline()  # the stream is open
        started = time.monotonic()
        proc.send_signal(signal.SIGINT)
        proc.wait(timeout=15)
        assert time.monotonic() - started < 10
    finally:
        if proc.poll() is None:
            proc.kill()
