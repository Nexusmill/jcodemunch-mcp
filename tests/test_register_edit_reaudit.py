"""register_edit: its two halves wanted different path forms, so no single
call could both invalidate the symbols and reindex the file.

From the 2026-09-11 re-audit (the reported HIGH - "the default should
reindex" - is the documented opt-in and is refuted; what the probe actually
exposed is this): ``edited_set`` compared caller strings against the index's
repo-relative ``sym["file"]``, while the ``reindex=True`` branch handed the
same strings to ``index_file``, which resolves a relative path against the
server's CWD. Repo-relative paths invalidated the symbols but silently failed
to reindex (a "File not found" dict the caller never saw); absolute paths
reindexed but invalidated nothing.
"""

from __future__ import annotations

import os
from pathlib import Path

from jcodemunch_mcp.tools.index_folder import index_folder
from jcodemunch_mcp.tools.register_edit import register_edit
from jcodemunch_mcp.tools.search_symbols import search_symbols


def _repo(tmp_path):
    src = tmp_path / "repo"
    src.mkdir()
    (src / "mod.py").write_text("def my_func(x):\n    '''old'''\n    return x\n", encoding="utf-8")
    store = str(tmp_path / "idx")
    repo = index_folder(path=str(src), use_ai_summaries=False, storage_path=store)["repo"]
    return repo, src, store


def _sig(repo, store):
    out = search_symbols(repo=repo, query="my_func", storage_path=store, max_results=5, detail_level="full")
    return next((r.get("signature") for r in out.get("results", []) if r.get("name") == "my_func"), None)


def test_a_relative_path_reindexes_when_asked(tmp_path, monkeypatch):
    repo, src, store = _repo(tmp_path)
    monkeypatch.chdir(tmp_path)  # NOT the repo root: a relative path must resolve against source_root
    assert _sig(repo, store) == "def my_func(x)"
    (src / "mod.py").write_text("def my_func(x, y):\n    '''new'''\n    return x + y\n", encoding="utf-8")
    out = register_edit(repo=repo, file_paths=["mod.py"], reindex=True, storage_path=store)
    assert out["invalidated_symbols"] == 1
    assert out["reindexed"] == 1 and out.get("reindex_errors", []) == [], out
    assert _sig(repo, store) == "def my_func(x, y)"


def test_an_absolute_path_invalidates_the_symbols(tmp_path):
    repo, src, store = _repo(tmp_path)
    out = register_edit(repo=repo, file_paths=[str(src / "mod.py")], storage_path=store)
    assert out["invalidated_symbols"] == 1
    assert out["registered"] == 1


def test_a_reindex_failure_is_reported_not_swallowed(tmp_path):
    repo, src, store = _repo(tmp_path)
    out = register_edit(repo=repo, file_paths=["does_not_exist.py"], reindex=True, storage_path=store)
    assert out["reindexed"] == 0
    assert len(out["reindex_errors"]) == 1 and "does_not_exist.py" in out["reindex_errors"][0]


def test_without_reindex_the_documented_contract_holds(tmp_path):
    # the default is cache invalidation only - the docstring and the tool
    # schema both say so; re-parsing is the opt-in flag, not the default
    repo, src, store = _repo(tmp_path)
    (src / "mod.py").write_text("def my_func(x, y):\n    return x + y\n", encoding="utf-8")
    out = register_edit(repo=repo, file_paths=["mod.py"], storage_path=store)
    assert out["bm25_cache_cleared"] is True and out["invalidated_symbols"] == 1
    assert "reindexed" not in out
    assert _sig(repo, store) == "def my_func(x)"
