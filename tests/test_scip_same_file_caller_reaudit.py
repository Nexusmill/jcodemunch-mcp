"""The safety preflights discarded a compiler-verified SAME-FILE caller.

From the 2026-09-11 re-audit of check_delete_safe.py and check_edit_safe.py
(shared root cause in _scip_consume.scip_reference_files). Both preflights
stripped "self-references" out of the SCIP signal with
``_scip_files.pop(target_file, None)`` - by FILE, not by the calling symbol's
identity - so a compiler-proven caller that merely lives in the target's own
file was thrown away and the verdict came back safe. This is #406's defect
one channel over (the text-reference channel already excludes the DEFINITION,
not the file; see the Signal 3 comment in check_delete_safe.py).

The helper now excludes the target's own recursive edge by symbol identity
and keeps every other edge; the consumers no longer pop the file.
"""

from __future__ import annotations

import sqlite3

from jcodemunch_mcp.evidence.scip_ingest import _ensure_scip_tables
from jcodemunch_mcp.storage import IndexStore
from jcodemunch_mcp.tools._scip_consume import scip_reference_files
from jcodemunch_mcp.tools.check_delete_safe import check_delete_safe
from jcodemunch_mcp.tools.check_edit_safe import check_edit_safe
from jcodemunch_mcp.tools.index_folder import index_folder


# caller() reaches target() only through a runtime-built name, so the import
# graph and the text channel both see nothing - only a SCIP edge proves it.
_SAME_FILE = {
    "mod.py": (
        "def target():\n"
        "    return 1\n"
        "\n"
        "\n"
        "def caller():\n"
        "    n = 'tar' + 'get'\n"
        "    return globals()[n]()\n"
    ),
}

# recursive() is its own only caller - the one edge that IS a self-reference
_RECURSIVE = {
    "mod.py": (
        "def recursive(n):\n"
        "    return 0 if n <= 0 else recursive(n - 1)\n"
    ),
}


def _make_repo(tmp_path, files):
    for rel, content in files.items():
        (tmp_path / rel).write_text(content, encoding="utf-8")
    storage = str(tmp_path / ".index")
    repo = index_folder(str(tmp_path), use_ai_summaries=False, storage_path=storage)["repo"]
    owner, name = repo.split("/", 1)
    db = IndexStore(base_path=storage)._sqlite._db_path(owner, name)
    return repo, storage, owner, name, db


def _inject_edge(db, from_name, to_name):
    conn = sqlite3.connect(str(db))
    ids = {r[1]: r[0] for r in conn.execute(
        "SELECT id, name FROM symbols WHERE name IN (?, ?)", (from_name, to_name))}
    head = conn.execute("SELECT value FROM meta WHERE key='git_head'").fetchone()
    _ensure_scip_tables(conn)
    conn.execute(
        "INSERT INTO scip_edges (from_symbol_id, to_symbol_id, kind, count, first_seen, last_seen) "
        "VALUES (?, ?, 'reference', 1, 't', 't')",
        (ids[from_name], ids[to_name]),
    )
    conn.executemany("INSERT OR REPLACE INTO scip_meta (key, value) VALUES (?, ?)",
                     [("tool", "scip-python"), ("ingested_at", "2026-09-13"),
                      ("git_head", head[0] if head and head[0] else "")])
    conn.commit()
    conn.close()
    return ids


def test_the_helper_keeps_a_same_file_edge_from_a_different_symbol(tmp_path):
    repo, storage, owner, name, db = _make_repo(tmp_path, _SAME_FILE)
    ids = _inject_edge(db, "caller", "target")
    files, _meta, _stale = scip_reference_files(IndexStore(base_path=storage), owner, name, ids["target"])
    assert files == {"mod.py": 1}


def test_the_helper_drops_the_target_s_own_recursive_edge(tmp_path):
    repo, storage, owner, name, db = _make_repo(tmp_path, _RECURSIVE)
    ids = _inject_edge(db, "recursive", "recursive")
    files, _meta, _stale = scip_reference_files(IndexStore(base_path=storage), owner, name, ids["recursive"])
    assert files == {}


def test_check_delete_safe_blocks_on_a_same_file_compiler_verified_caller(tmp_path):
    repo, storage, owner, name, db = _make_repo(tmp_path, _SAME_FILE)
    assert check_delete_safe(repo, symbol="target", storage_path=storage)["verdict"] == "safe_to_delete"
    _inject_edge(db, "caller", "target")
    out = check_delete_safe(repo, symbol="target", storage_path=storage)
    assert out["verdict"] == "scip_referenced", out
    assert out["signals"]["scip_external_ref_count"] == 1
    assert any(b["kind"] == "scip_reference" and b["file"] == "mod.py" for b in out["blockers"])


def test_check_edit_safe_flags_a_same_file_compiler_verified_caller(tmp_path):
    repo, storage, owner, name, db = _make_repo(tmp_path, _SAME_FILE)
    assert check_edit_safe(repo, symbol="target", storage_path=storage)["verdict"] == "safe_to_edit"
    _inject_edge(db, "caller", "target")
    out = check_edit_safe(repo, symbol="target", storage_path=storage)
    assert out["verdict"] == "signature_impact", out
    assert out["signals"]["scip_external_ref_count"] == 1


def test_a_purely_recursive_symbol_is_still_safe_in_both_preflights(tmp_path):
    # control: the self-edge the old file-level pop was aimed at must still
    # not count as a use - it is excluded by identity now, not by file
    repo, storage, owner, name, db = _make_repo(tmp_path, _RECURSIVE)
    _inject_edge(db, "recursive", "recursive")
    d = check_delete_safe(repo, symbol="recursive", storage_path=storage)
    e = check_edit_safe(repo, symbol="recursive", storage_path=storage)
    assert d["signals"]["scip_external_ref_count"] == 0 and "scip" not in d["_meta"], d
    assert e["signals"]["scip_external_ref_count"] == 0 and "scip" not in e["_meta"], e
