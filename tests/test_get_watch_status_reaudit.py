"""get_watch_status read a crash-looping watcher as healthy the moment repo-id resolution broke.

From the 2026-09-11 re-audit of tools/get_watch_status.py. reindex_state is
keyed by the repo_id a watcher task registers (``local/<name>-<hash>``), and
#353 made this tool resolve that key instead of reading the folder path.
But the resolver's broad ``except Exception`` fell back to the FOLDER PATH -
a key nobody ever registered - and ``get_reindex_status`` answers the
fresh-and-healthy default for an unknown key. So a git-identity hiccup, a
bad path_map entry, or any failure inside the probe turned a fatal watcher
failure into "fresh". The tool now reports such a repo as UNRESOLVED
(``reindex_state_unresolved``, ``reindex_error``, ``any_unresolved``) and
counts it as failing - an agent consulting this before trusting an index
must never read "fresh" for a state that could not be looked up.
"""

from __future__ import annotations

import pytest

import jcodemunch_mcp.watcher as watcher_mod
from jcodemunch_mcp import reindex_state
from jcodemunch_mcp.tools.get_watch_status import _reindex_key, get_watch_status
from jcodemunch_mcp.tools.index_folder import index_folder


@pytest.fixture
def repo(tmp_path):
    src = tmp_path / "repo"
    src.mkdir()
    (src / "mod.py").write_text("def f():\n    pass\n", encoding="utf-8")
    storage = str(tmp_path / "idx")
    r = index_folder(path=str(src), use_ai_summaries=False, storage_path=storage)
    assert r.get("success"), r
    key = _reindex_key(str(src), storage)
    assert key and key != str(src)
    return str(src), storage, key


def _entry(status, src):
    return next(r for r in status["repos"] if r["source_root"] == src)


def test_a_broken_resolver_is_reported_unresolved_and_failing_not_fresh(repo, monkeypatch):
    src, storage, key = repo
    reindex_state.mark_reindex_failed(key, "simulated watcher crash", fatal=True)

    def boom(*a, **kw):
        raise RuntimeError("simulated resolution failure")

    monkeypatch.setattr(watcher_mod, "_local_repo_id", boom)
    status = get_watch_status(storage_path=storage)
    entry = _entry(status, src)
    assert entry["reindex_state_unresolved"] is True
    assert "could not be resolved" in entry["reindex_error"] and "simulated resolution failure" in entry["reindex_error"]
    assert status["any_failing"] is True and status["any_unresolved"] is True


def test_control_a_working_resolver_surfaces_the_fatal_state_by_its_real_key(repo):
    src, storage, key = repo
    reindex_state.mark_reindex_failed(key, "simulated watcher crash", fatal=True)
    status = get_watch_status(storage_path=storage)
    entry = _entry(status, src)
    assert entry["reindex_fatal"] is True and entry.get("reindex_state_unresolved") is None
    assert status["any_failing"] is True and not status.get("any_unresolved")


def test_control_a_healthy_repo_carries_no_unresolved_marker(repo):
    src, storage, key = repo
    reindex_state.mark_reindex_start(key)
    reindex_state.mark_reindex_done(key, {"ok": True})
    status = get_watch_status(storage_path=storage)
    entry = _entry(status, src)
    assert "reindex_state_unresolved" not in entry and "reindex_error" not in entry
    assert status["any_failing"] is False and not status.get("any_unresolved")
