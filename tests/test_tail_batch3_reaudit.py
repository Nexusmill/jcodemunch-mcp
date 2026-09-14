"""Tail batch 3 of the 2026-09-11 re-audit: three MEDIUMs and one verified-by-construction LOW-MEDIUM.

- tools/find_unused_paths.py: the result loop ``break``-ed at max_results, so
  every ``_meta`` counter (excluded tests, entry points, dbt rescues) stopped
  counting at the same row and read 0 for anything later in the scan. The
  scan now runs to the end; only the returned list is capped, and
  ``total_unused``/``truncated`` count the candidates, not the page.
- tools/get_ranked_context.py: the token-savings baseline trusted
  ``index.file_sizes`` alone, which is empty on a view built without stored
  contents (a fresh index_folder view), so ``tokens_saved`` read 0 for a scan
  that read plenty. One shared rule (``_utils.file_bytes_for_savings``,
  distinct files, symbol byte_length fallback) at both savings sites, and
  assemble_task_context's inline copy of the same rule re-pointed to it.
- tools/get_symbol.py: an unrecognised ``verify_against`` fell through every
  ``== "git_sha"`` check and silently ran the cache-only verification. It is
  an error now, validated up front like the source bounds.
- evidence/receipts.py: ``record_receipt`` stored the raw envelope while
  ``_canonical`` (the id) rendered non-JSON-native values with default=str;
  ``lookup``/``envelope_json`` did not, so an envelope carrying a Path stored
  fine and raised TypeError on every read. The JSON-native form is stored.
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

from jcodemunch_mcp.evidence import receipts
from jcodemunch_mcp.storage import IndexStore
from jcodemunch_mcp.tools.find_unused_paths import find_unused_paths
from jcodemunch_mcp.tools.get_ranked_context import get_ranked_context
from jcodemunch_mcp.tools.get_symbol import get_symbol_source
from jcodemunch_mcp.tools.index_folder import index_folder


def _index(tmp_path, files):
    for rel, body in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    store = str(tmp_path / ".index")
    r = index_folder(str(tmp_path), use_ai_summaries=False, storage_path=store)
    assert r.get("success"), r
    return r["repo"], store


# ── find_unused_paths ───────────────────────────────────────────────────────

def test_the_counters_keep_counting_past_the_result_cap(tmp_path):
    repo, store = _index(tmp_path, {
        "a_used.py": "def used():\n    return 1\n",
        "a_mod.py": "def foo():\n    return 2\n",
        "tests/test_bar.py": "def test_helper():\n    return 3\n",
    })
    owner, name = repo.split("/", 1)
    conn = sqlite3.connect(str(IndexStore(base_path=store)._sqlite._db_path(owner, name)))
    try:
        used_id = conn.execute("SELECT id FROM symbols WHERE name = 'used'").fetchone()[0]
        conn.executescript("""CREATE TABLE IF NOT EXISTS runtime_calls (symbol_id TEXT NOT NULL, source TEXT NOT NULL,
            count INTEGER NOT NULL DEFAULT 0, p50_ms REAL, p95_ms REAL, first_seen TEXT, last_seen TEXT, PRIMARY KEY (symbol_id, source));""")
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        conn.execute("INSERT INTO runtime_calls (symbol_id, source, count, first_seen, last_seen) VALUES (?, 'probe', 1, ?, ?)", (used_id, now, now))
        conn.commit()
    finally:
        conn.close()
    out = find_unused_paths(repo, max_results=1, storage_path=store)
    assert [r["name"] for r in out["results"]] == ["foo"]
    assert out["_meta"]["excluded_test_files"] == 1  # scanned past the cap
    assert out["total_unused"] == 1 and out["_meta"]["truncated"] is False  # one candidate, one returned


def test_truncated_means_more_candidates_than_the_page(tmp_path):
    repo, store = _index(tmp_path, {"m.py": "def a():\n    return 1\n\ndef b():\n    return 2\n\ndef c():\n    return 3\n\ndef d():\n    return 4\n"})
    owner, name = repo.split("/", 1)
    conn = sqlite3.connect(str(IndexStore(base_path=store)._sqlite._db_path(owner, name)))
    try:
        # one observed symbol so runtime data is present; b, c, d are the candidates
        a_id = conn.execute("SELECT id FROM symbols WHERE name = 'a'").fetchone()[0]
        conn.executescript("""CREATE TABLE IF NOT EXISTS runtime_calls (symbol_id TEXT NOT NULL, source TEXT NOT NULL,
            count INTEGER NOT NULL DEFAULT 0, p50_ms REAL, p95_ms REAL, first_seen TEXT, last_seen TEXT, PRIMARY KEY (symbol_id, source));""")
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        conn.execute("INSERT INTO runtime_calls (symbol_id, source, count, first_seen, last_seen) VALUES (?, 'probe', 1, ?, ?)", (a_id, now, now))
        conn.commit()
    finally:
        conn.close()
    out = find_unused_paths(repo, max_results=2, storage_path=store)
    assert len(out["results"]) == 2 and out["total_unused"] == 3 and out["_meta"]["truncated"] is True
    out = find_unused_paths(repo, max_results=3, storage_path=store)
    assert len(out["results"]) == 3 and out["total_unused"] == 3 and out["_meta"]["truncated"] is False


# ── get_ranked_context / _utils.file_bytes_for_savings ─────────────────────

def test_tokens_saved_is_honest_on_a_view_without_file_sizes(tmp_path):
    body = "\n\n".join("def widget_%d():\n    '''widget helper %d'''\n    return %d" % (i, i, i) for i in range(12)) + "\n"
    repo, store = _index(tmp_path, {"widgets.py": body})
    out = get_ranked_context(repo, "widget", token_budget=100000, strategy="bm25", storage_path=store)
    assert out["items_considered"] > out["items_included"]
    assert out["_meta"]["tokens_saved"] > 0


class _Idx:
    file_sizes = {"a.py": 1000}
    symbols = [{"file": "b.py", "byte_length": 300}, {"file": "b.py", "byte_length": 200}, {"file": "a.py", "byte_length": 5}]


def test_the_shared_baseline_counts_each_file_once_and_falls_back_to_symbols():
    from jcodemunch_mcp.tools._utils import file_bytes_for_savings  # new in this tranche

    assert file_bytes_for_savings(_Idx(), ["a.py", "a.py", "b.py", "", "zzz.py"]) == 1000 + 500
    assert file_bytes_for_savings(_Idx(), []) == 0


# ── get_symbol ──────────────────────────────────────────────────────────────

def test_an_unknown_verify_against_is_an_error_not_silent_cache(tmp_path):
    repo, store = _index(tmp_path, {"m.py": "def f():\n    return 1\n"})
    out = get_symbol_source(repo=repo, symbol_id="m.py::f#function", verify_against="git-sha", storage_path=store)
    assert "error" in out and "verify_against" in out["error"]
    ok = get_symbol_source(repo=repo, symbol_id="m.py::f#function", verify_against="cache", storage_path=store)
    assert "error" not in ok and ok["name"] == "f"


# ── evidence/receipts ───────────────────────────────────────────────────────

def test_a_receipt_with_a_non_native_value_reads_back():
    eid_in = "sha256:" + "ab" * 32
    for store in (receipts._receipts, receipts._collisions, receipts._evicted):
        store.pop(eid_in, None)
    env = {"evidence_id": eid_in, "subject": {"file": Path("src/x.py")}, "when": {"a"}}
    assert receipts.record_receipt(env) == eid_in
    got, reason = receipts.lookup(eid_in)  # used to raise TypeError: Object of type PosixPath/WindowsPath is not JSON serializable
    assert reason is None and got["subject"]["file"] == str(Path("src/x.py"))
    assert isinstance(receipts.envelope_json(got), str)
    receipts._receipts.pop(eid_in, None)
