"""index_file applied only the secret check, leaving the #351 flip-flop open for every other filter.

From the 2026-09-11 re-audit of tools/index_file.py. The folder walk and the
watcher fast path share ``_should_index_file`` (#306: any filter must land
in both). ``index_file`` - the third entry point, driven by editor hooks -
checked ``is_secret_file`` and nothing else, so a hook firing on
``node_modules/x.js``, a gitignored build output or an oversize file added
it to the index, and the next full walk pruned it again. It now builds the
same filter bundle the fast path builds (one builder, ``fast_path_filters``)
and refuses with the walk's own skip reason.
"""

from __future__ import annotations

from jcodemunch_mcp.tools.index_file import index_file
from jcodemunch_mcp.tools.index_folder import index_folder
from jcodemunch_mcp.tools.search_symbols import search_symbols


def _repo(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "app.py").write_text("def app():\n    return 1\n", encoding="utf-8")
    # myout/ is not a default skip directory (build/ and generated/ are), so only
    # the gitignore step can refuse a file under it
    (src / ".gitignore").write_text("myout/\n", encoding="utf-8")
    store = str(tmp_path / "store")
    r = index_folder(str(src), use_ai_summaries=False, storage_path=store)
    assert r.get("success"), r
    return src, store, r["repo"]


def _indexed_files(repo, store):
    out = search_symbols(repo=repo, query="ghost", storage_path=store, max_results=10)
    return {x.get("file") for x in out.get("results", [])}


def test_a_file_under_a_skipped_directory_is_refused_like_the_walk_would(tmp_path):
    src, store, repo = _repo(tmp_path)
    (src / "node_modules").mkdir()
    (src / "node_modules" / "ghost.py").write_text("def ghost():\n    return 1\n", encoding="utf-8")
    res = index_file(path=str(src / "node_modules" / "ghost.py"), use_ai_summaries=False, storage_path=store)
    assert res["success"] is False and res.get("skipped") == "skip_dir", res
    assert "not survive the next full index" in res["error"]
    assert _indexed_files(repo, store) == set()


def test_a_gitignored_file_is_refused(tmp_path):
    src, store, repo = _repo(tmp_path)
    (src / "myout").mkdir()
    (src / "myout" / "ghost.py").write_text("def ghost():\n    return 1\n", encoding="utf-8")
    res = index_file(path=str(src / "myout" / "ghost.py"), use_ai_summaries=False, storage_path=store)
    assert res["success"] is False and res.get("skipped") == "gitignore", res
    assert _indexed_files(repo, store) == set()


def test_control_a_plain_new_file_still_indexes_and_a_credential_still_reads_secret(tmp_path):
    src, store, repo = _repo(tmp_path)
    (src / "ghost.py").write_text("def ghost():\n    return 1\n", encoding="utf-8")
    res = index_file(path=str(src / "ghost.py"), use_ai_summaries=False, storage_path=store)
    assert res["success"] is True, res
    assert _indexed_files(repo, store) == {"ghost.py"}
    (src / "service.key").write_text("PRIVATE", encoding="utf-8")
    res = index_file(path=str(src / "service.key"), use_ai_summaries=False, storage_path=store)
    assert res["success"] is False and res.get("skipped") == "secret"
