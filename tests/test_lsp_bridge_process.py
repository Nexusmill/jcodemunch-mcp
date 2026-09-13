"""LSPServer against a REAL misbehaving subprocess.

``tests/test_lsp_bridge.py`` mocks ``subprocess`` and so cannot see any of
these; each test here drives ``_fake_lsp_server.py`` over real pipes. From the
2026-09-11 re-audit of ``enrichment/lsp_bridge.py``: an undrained stderr pipe
that stalled every request, a reader thread that died on the first odd frame
(and left waiters to burn the full timeout when the server exited), server-
initiated requests misrouted as responses, npm ``.cmd`` shims that
``shutil.which`` found but ``Popen`` could not launch, and a double-timeout
teardown after a failed handshake.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from jcodemunch_mcp.enrichment import lsp_bridge
from jcodemunch_mcp.enrichment.lsp_bridge import LSPBridge, LSPServer

FAKE = str(Path(__file__).with_name("_fake_lsp_server.py"))
TIMEOUT = 3


def _server(tmp_path, mode: str, timeout: int = TIMEOUT) -> LSPServer:
    return LSPServer("python", [sys.executable, FAKE, mode], str(tmp_path), timeout)


@pytest.fixture
def started(tmp_path, request):
    mode = request.param
    srv = _server(tmp_path, mode)
    assert srv.start(), f"fake server ({mode}) failed to start"
    yield srv
    srv.stop()


def _definition(srv: LSPServer, tmp_path, line: int = 1):
    target = tmp_path / "a.py"
    target.write_text("x = 1\n")
    return srv.goto_definition(str(target), line, 0)


@pytest.mark.parametrize("started", ["stderr_flood"], indirect=True)
def test_request_survives_a_server_that_floods_stderr(started, tmp_path):
    t0 = time.perf_counter()
    result = _definition(started, tmp_path)
    assert result is not None, "server blocked on its own undrained stderr; request timed out"
    assert time.perf_counter() - t0 < TIMEOUT


@pytest.mark.parametrize("started", ["stray_line", "bad_json"], indirect=True)
def test_reader_survives_an_unparsable_frame(started, tmp_path):
    first = _definition(started, tmp_path)
    second = _definition(started, tmp_path)
    assert first is not None
    assert second is not None, "reader thread died on the odd frame; every later request times out"


@pytest.mark.parametrize("started", ["die"], indirect=True)
def test_request_fails_promptly_when_the_server_exits(started, tmp_path):
    t0 = time.perf_counter()
    result = _definition(started, tmp_path)
    elapsed = time.perf_counter() - t0
    assert result is None
    assert elapsed < TIMEOUT * 0.5, f"waited {elapsed:.2f}s for a dead server (timeout {TIMEOUT}s)"
    # EOF on stdout can land a beat before poll() observes the exit.
    for _ in range(50):
        if not started.is_running:
            break
        time.sleep(0.1)
    assert not started.is_running


@pytest.mark.parametrize("started", ["server_request"], indirect=True)
def test_server_initiated_request_is_not_mistaken_for_a_response(started, tmp_path):
    first = _definition(started, tmp_path)
    assert first is not None, "the server's own request (colliding id) consumed our pending slot"
    probe = _definition(started, tmp_path, line=99)
    assert probe and probe[0]["uri"] == "file:///ok", "the bridge never answered the server's request"


def test_failed_handshake_tears_down_within_one_timeout(tmp_path):
    srv = _server(tmp_path, "silent", timeout=2)
    t0 = time.perf_counter()
    assert srv.start() is False
    elapsed = time.perf_counter() - t0
    assert elapsed < 2 * 1.6, f"start()+stop() took {elapsed:.2f}s: shutdown was sent to a never-initialized server"
    assert not srv.is_running


@pytest.mark.skipif(sys.platform != "win32", reason="npm .cmd shims are a Windows launch problem")
def test_get_server_launches_a_which_resolvable_cmd_shim(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "jcmfakelsp.cmd").write_text("@echo off\r\nexit /b 0\r\n")
    monkeypatch.setenv("PATH", str(bindir) + os.pathsep + os.environ.get("PATH", ""))
    assert shutil.which("jcmfakelsp")

    launched: list[list[str]] = []

    class LaunchOnly(LSPServer):
        def start(self):
            try:
                p = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, cwd=self.root_path)
            except FileNotFoundError:
                return False
            p.communicate(timeout=10)
            launched.append(list(self.command))
            return True

    monkeypatch.setitem(lsp_bridge._SERVER_COMMANDS, "jcmfake", ["jcmfakelsp", "--stdio"])
    monkeypatch.setattr(lsp_bridge, "LSPServer", LaunchOnly)
    bridge = LSPBridge(str(tmp_path), lsp_servers={"python": "jcmfake"})
    assert bridge._get_server("python") is not None, "bare .cmd name was passed to CreateProcess"
    assert launched and launched[0][0].lower().endswith(".cmd")
    bridge.shutdown()
