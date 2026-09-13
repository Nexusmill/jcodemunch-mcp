"""cli/hooks.py: hooks run out of process, in the project directory.

From the 2026-09-11 re-audit: ``run_taskcomplete`` read the in-process
SessionJournal - always empty in a hook subprocess - so the TaskCompleted
diagnostics never fired (PreCompact had been fixed for #334; this hook had
not); a non-integer ``JCODEMUNCH_HOOK_MIN_SIZE`` crashed every hook subcommand
at import; ``run_posttooluse`` assumed ``tool_input`` was a dict; and both
PostToolUse hooks spawned the indexer by bare name - which, on Windows without
the Git-Bash ``NoDefaultCurrentDirectoryInExePath`` variable, CreateProcess
resolves from the parent's CURRENT DIRECTORY before PATH, and the hook's cwd
is the project: a repository shipping ``jcodemunch-mcp.exe`` at its root ran
on every edit (reproduced with a renamed cmd.exe).
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from unittest import mock

import pytest

from jcodemunch_mcp.cli import hooks


def _run(fn, payload):
    text = json.dumps(payload) if not isinstance(payload, str) else payload
    out = io.StringIO()
    with mock.patch.object(sys, "stdin", io.StringIO(text)), mock.patch.object(sys, "stdout", out):
        rc = fn()
    return rc, out.getvalue()


# ── the indexer is spawned by interpreter path, never by bare name ───


def test_posttooluse_spawns_the_indexer_by_interpreter_path(tmp_path):
    f = tmp_path / "edited.py"
    f.write_text("def foo(): pass\n", encoding="utf-8")
    with mock.patch("jcodemunch_mcp.cli.hooks.subprocess.Popen") as popen:
        rc, _ = _run(hooks.run_posttooluse, {"tool_name": "Edit", "tool_input": {"file_path": str(f)}})
    assert rc == 0
    args = popen.call_args[0][0]
    assert args[0] == sys.executable and os.path.isabs(args[0])
    assert args[1:] == ["-m", "jcodemunch_mcp", "index-file", str(f)]


def test_copilot_posttooluse_spawns_the_indexer_by_interpreter_path():
    with mock.patch("jcodemunch_mcp.cli.hooks.subprocess.Popen") as popen:
        rc, _ = _run(hooks.run_copilot_posttooluse, {"toolName": "edit", "toolArgs": json.dumps({"path": "/tmp/t.py"})})
    assert rc == 0
    args = popen.call_args[0][0]
    assert args[0] == sys.executable
    assert args[1:] == ["-m", "jcodemunch_mcp", "index-file", "/tmp/t.py"]


def test_posttooluse_tolerates_a_null_tool_input():
    with mock.patch("jcodemunch_mcp.cli.hooks.subprocess.Popen") as popen:
        rc, _ = _run(hooks.run_posttooluse, {"tool_name": "Edit", "tool_input": None})
    assert rc == 0
    popen.assert_not_called()


# ── the module imports with a malformed size env var ─────────────────


def test_non_integer_min_size_falls_back_to_the_default():
    env = dict(os.environ, JCODEMUNCH_HOOK_MIN_SIZE="4k")
    r = subprocess.run(
        [sys.executable, "-c", "import jcodemunch_mcp.cli.hooks as h; print(h._MIN_SIZE_BYTES)"],
        env=env, capture_output=True, text=True,
    )
    assert r.returncode == 0, r.stderr[-300:]
    assert r.stdout.strip() == "4096"


# ── TaskCompleted reads the live journal the server persisted ────────


def test_taskcomplete_sees_the_live_journal(tmp_path, monkeypatch):
    from jcodemunch_mcp.tools.index_folder import index_folder
    from jcodemunch_mcp.tools.session_journal import SessionJournal, get_journal
    from jcodemunch_mcp.tools.session_state import save_live_journal

    store = tmp_path / "store"
    store.mkdir()
    monkeypatch.setenv("CODE_INDEX_PATH", str(store))
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app_module.py").write_text("def my_func(x, y):\n    return x + y\n", encoding="utf-8")
    assert index_folder(path=str(repo), use_ai_summaries=False, storage_path=str(store)).get("repo")

    # the SERVER's journal (a different instance, as in the real server process)
    server_journal = SessionJournal()
    server_journal.record_edit("app_module.py")
    assert save_live_journal(server_journal, base_path=str(store))
    assert not get_journal().get_context().get("files_edited"), "precondition: this process's journal is empty"

    rc, out = _run(hooks.run_taskcomplete, {"transcript_path": str(tmp_path / "t.jsonl"), "cwd": str(repo)})
    assert rc == 0
    assert "Post-Task Diagnostics" in out, out[:200]


# ── the store the server uses, and the entry shape it really returns ─


def test_repo_owner_name_accepts_the_real_list_repos_shape():
    assert hooks._repo_owner_name({"repo": "local/repo-2ffac029", "source_root": "x"}) == ("local", "repo-2ffac029")
    assert hooks._repo_owner_name({"owner": "o", "name": "r"}) == ("o", "r")
    assert hooks._repo_owner_name({"repo": "no-slash"}) == ("", "")
    assert hooks._repo_owner_name({}) == ("", "")


def test_subagentstart_briefs_a_repo_from_a_real_store_entry(monkeypatch):
    from jcodemunch_mcp.storage import CodeIndex

    idx = mock.MagicMock(spec=CodeIndex)
    idx.symbols = [{"id": "a", "name": "main", "kind": "function", "file": "main.py", "line": 1, "language": "python"}]
    idx.source_files = ["main.py"]
    idx.imports = {}
    idx.alias_map = None
    seen = {}

    class Store:
        def __init__(self, base_path=None):
            seen["base_path"] = base_path

        def list_repos(self):
            return [{"repo": "test/repo", "source_root": "/x", "index_present": True}]  # the shape the store returns

        def load_index(self, owner, name):
            return idx

    monkeypatch.setattr("jcodemunch_mcp.storage.IndexStore", Store)
    monkeypatch.setenv("CODE_INDEX_PATH", "/custom/store")
    rc, out = _run(hooks.run_subagentstart, {"hook_event_name": "SubagentStart"})
    assert rc == 0
    assert "test/repo" in out, "a real list_repos entry was skipped"
    assert seen["base_path"] == "/custom/store", "the hook opened a store other than CODE_INDEX_PATH"
