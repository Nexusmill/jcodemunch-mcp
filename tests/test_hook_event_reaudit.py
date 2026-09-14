"""hook-event: the worktree ``name`` from stdin escaped the worktrees directory.

From the 2026-09-11 re-audit of hook_event.py. ``_resolve_worktree_path``
joined the untrusted ``name`` (the hook's stdin payload, chosen by whatever
drives the harness) straight onto the worktrees root with pathlib's ``/``:
``../../x`` walked out of ``.claude/worktrees``, and an absolute name
replaced the root outright - then ``git worktree add`` ran there and the
manifest recorded it. Both are refused now, before git runs, on the default
root and on a configured ``worktree_base_path`` alike.
"""

from __future__ import annotations

import json
import subprocess
from io import StringIO
from unittest.mock import MagicMock, patch

import pytest

from jcodemunch_mcp import hook_event
from jcodemunch_mcp.hook_event import _resolve_worktree_path, handle_hook_event


def _run(event, payload, manifest, base=""):
    mock_run = MagicMock(return_value=subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr=""))
    with (
        patch("sys.stdin", StringIO(json.dumps(payload))),
        patch("jcodemunch_mcp.hook_event.subprocess.run", mock_run),
        patch("jcodemunch_mcp.hook_event._get_worktree_base", return_value=base),
    ):
        handle_hook_event(event, manifest_path=manifest)
    return mock_run


@pytest.mark.parametrize("name", ["../../escaped", "..", "a/../../escaped"])
def test_a_traversal_name_is_refused_before_git_runs(tmp_path, capsys, name):
    manifest = tmp_path / "m.jsonl"
    with pytest.raises(SystemExit) as e:
        mock = _run("create", {"cwd": str(tmp_path), "name": name}, manifest)
    assert e.value.code == 1
    assert "escapes" in capsys.readouterr().err
    assert not manifest.exists()


def test_an_absolute_name_is_refused(tmp_path, capsys):
    manifest = tmp_path / "m.jsonl"
    with pytest.raises(SystemExit):
        _run("create", {"cwd": str(tmp_path), "name": str(tmp_path / "elsewhere")}, manifest)
    assert "escapes" in capsys.readouterr().err
    assert not manifest.exists()


def test_a_configured_base_is_contained_too(tmp_path, capsys):
    base = tmp_path / "wt-base"
    with pytest.raises(SystemExit):
        _run("create", {"cwd": str(tmp_path), "name": "../out"}, tmp_path / "m.jsonl", base=str(base))
    assert "escapes" in capsys.readouterr().err


def test_remove_with_a_traversal_name_is_refused_too(tmp_path, capsys):
    with pytest.raises(SystemExit):
        _run("remove", {"cwd": str(tmp_path), "name": "../../escaped"}, tmp_path / "m.jsonl")
    assert "escapes" in capsys.readouterr().err


def test_resolve_worktree_path_refuses_the_root_itself(tmp_path):
    with patch("jcodemunch_mcp.hook_event._get_worktree_base", return_value=""):
        with pytest.raises(ValueError):
            _resolve_worktree_path(str(tmp_path), ".")


def test_control_a_plain_and_a_nested_name_still_resolve_under_the_root(tmp_path):
    manifest = tmp_path / "m.jsonl"
    root = (tmp_path / ".claude" / "worktrees").resolve()
    for name in ("feature-x", "team/feature-y"):
        mock = _run("create", {"cwd": str(tmp_path), "name": name}, manifest)
        args = mock.call_args[0][0]
        target = args[args.index("add") + 1]
        assert root in __import__("pathlib").Path(target).parents, target
    assert len(manifest.read_text(encoding="utf-8").splitlines()) == 2
    assert hook_event.read_manifest(manifest) == {
        str((root / "feature-x")), str(root / "team" / "feature-y"),
    }
