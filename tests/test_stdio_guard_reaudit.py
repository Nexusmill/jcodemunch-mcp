"""claim_stdout said "nothing changed" after it had already moved fd 1.

From the 2026-09-11 re-audit of stdio_guard.py. The swap is three steps -
dup the original stdout, point fd 1 at stderr, wrap the duplicate - and a
failure at the third step returned ``(None, False)``, the documented
"fails OPEN, changes nothing" answer, with fd 1 already pointing at stderr.
A caller reading ``swapped=False`` keeps writing framed JSON-RPC to
``sys.stdout``; every byte lands on stderr and the client waits forever
for a frame that was written to the wrong pipe. The original stdout is
now put back before giving up; if even that fails, the answer is
``(None, True)`` - fd 1 IS stderr and the caller must know.

The streams are installed inside each test body, not in a fixture:
pytest's capture re-binds ``sys.stdout``/``sys.stderr`` at the start of
the call phase, which would undo a fixture-time monkeypatch and make the
test operate on pytest's own capture descriptors.
"""

from __future__ import annotations

import os
import sys

from jcodemunch_mcp import stdio_guard as sg


class _Stream:
    """A stand-in for sys.stdout/stderr backed by a real (non-std) fd."""

    def __init__(self, path):
        self._fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0))

    def fileno(self):
        return self._fd

    def flush(self):
        pass


def _install(monkeypatch, tmp_path):
    out, err = _Stream(tmp_path / "out.txt"), _Stream(tmp_path / "err.txt")
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    return out, err


def _landed(tmp_path, out, err):
    os.write(out._fd, b"MARK")
    os.close(out._fd)
    os.close(err._fd)
    return (tmp_path / "out.txt").read_bytes(), (tmp_path / "err.txt").read_bytes()


def _boom(*a, **kw):
    raise ValueError("forced TextIOWrapper failure")


def test_a_wrapper_failure_puts_the_original_stdout_back(tmp_path, monkeypatch):
    out, err = _install(monkeypatch, tmp_path)
    monkeypatch.setattr(sg, "TextIOWrapper", _boom)
    stream, swapped = sg.claim_stdout()
    assert (stream, swapped) == (None, False)
    # "changes nothing" must be true of fd 1 itself, not only of the return value
    assert _landed(tmp_path, out, err) == (b"MARK", b"")


def test_an_unrecoverable_swap_says_so(tmp_path, monkeypatch):
    out, err = _install(monkeypatch, tmp_path)
    real_dup2 = os.dup2
    restores = []

    def dup2_but_not_the_restore(fd, fd2, *a):
        # the swap is dup2(stderr_fd, stdout_fd); the restore is dup2(private, stdout_fd)
        if fd2 == out._fd and fd != err._fd:
            restores.append(fd)
            raise OSError("cannot restore")
        return real_dup2(fd, fd2, *a)

    monkeypatch.setattr(sg, "TextIOWrapper", _boom)
    monkeypatch.setattr(sg.os, "dup2", dup2_but_not_the_restore)
    try:
        stream, swapped = sg.claim_stdout()
    finally:
        monkeypatch.setattr(sg.os, "dup2", real_dup2)
    assert stream is None and swapped is True  # fd 1 is stderr now, and the caller is told
    assert len(restores) == 1
    assert _landed(tmp_path, out, err) == (b"", b"MARK")  # and it really is


def test_control_the_happy_path_swaps_and_hands_back_the_original(tmp_path, monkeypatch):
    out, err = _install(monkeypatch, tmp_path)
    stream, swapped = sg.claim_stdout()
    assert swapped is True and stream is not None
    stream.write("FRAME\n")
    stream.flush()
    os.write(out._fd, b"CHATTER")  # fd 1 now IS stderr
    stream.close()
    os.close(out._fd)
    os.close(err._fd)
    # text-mode newline translation on Windows writes \r\n; the frame is what matters
    assert (tmp_path / "out.txt").read_bytes().replace(b"\r\n", b"\n") == b"FRAME\n"
    assert (tmp_path / "err.txt").read_bytes() == b"CHATTER"
