"""handoff.py: attestation is only worth something if it cannot be widened.

From the 2026-09-11 re-audit: ``_norm_file`` used ``str.lstrip("./")`` - a
character-class strip - so ``github/ci.py`` and ``../../src/x.py`` normalised
onto served files and passed the file-level broadening; ``note_absence``
re-assigned an existing ref in place, which does not move it in insertion
order, so a scan re-confirmed a moment ago was evicted as "oldest" once the
500-cap was crossed; and the served-symbol record carried no repo, so a
symbol served while searching repo A attested a handoff for repo B (symbol
ids are repo-relative, ``src/x.py::f#function`` exists in both).
"""

from __future__ import annotations

import asyncio

import pytest

import jcodemunch_mcp.server as server
from jcodemunch_mcp import handoff
from jcodemunch_mcp.storage import token_tracker as tt

_GOOD = {"state": "absent", "channels": {"index": "fresh"}, "scanned": {"symbols": 1, "files": 1}}


@pytest.fixture(autouse=True)
def _fresh_session(tmp_path, monkeypatch):
    monkeypatch.setenv("CODE_INDEX_PATH", str(tmp_path))
    monkeypatch.setenv("JCODEMUNCH_TOOL_SURFACE", "full")
    handoff.clear_absences()
    handoff.clear_handoffs()
    monkeypatch.setattr(tt, "_state", tt._State())
    yield
    handoff.clear_absences()
    handoff.clear_handoffs()


# ── _norm_file: a literal "./" prefix, never a character class ────────


def test_norm_file_strips_only_a_literal_dot_slash_prefix():
    assert handoff._norm_file("./src/x.py") == "src/x.py"
    assert handoff._norm_file("././src/x.py") == "src/x.py"
    assert handoff._norm_file(".\\src\\x.py") == "src/x.py"
    assert handoff._norm_file(".github/ci.py") == ".github/ci.py"
    assert handoff._norm_file("github/ci.py") == "github/ci.py"
    assert handoff._norm_file("../../src/x.py") == "../../src/x.py"


def test_unserved_paths_cannot_broaden_onto_a_served_file():
    served = ["src/x.py::f#function", ".github/ci.py::job#function"]
    att = handoff._validate_evidence(["../../src/x.py", "github/ci.py", "./src/x.py"], served)
    assert att["unknown"] == ["../../src/x.py", "github/ci.py"]
    assert [b["ref"] for b in att["broadened"]] == ["./src/x.py"]


# ── note_absence: a re-confirmed scan is the newest record, not the oldest ──


def test_reconfirmed_absence_survives_the_cap():
    ref_a, why = handoff.note_absence("search_symbols", "o/r", "AlphaMissing", _GOOD)
    assert ref_a and why is None
    for i in range(handoff._ABSENCE_MAXSIZE - 1):
        handoff.note_absence("search_symbols", "o/r", f"filler{i}", _GOOD)
    assert len(handoff._absences) == handoff._ABSENCE_MAXSIZE
    ref_a2, why = handoff.note_absence("search_symbols", "o/r", "AlphaMissing", _GOOD)
    assert ref_a2 == ref_a and why is None
    handoff.note_absence("search_symbols", "o/r", "one_more", _GOOD)
    assert handoff.absence_record(ref_a) is not None, "the just-reconfirmed scan was evicted first"
    assert handoff.absence_record(handoff.absence_ref_for("search_symbols", "o/r", "filler0")) is None
    r = handoff.finalize_handoff(
        repo="o/r", task="t", sections=[{"heading": "h", "content": "c"}],
        evidence_refs=[ref_a], served_ids=(),
    )
    assert "error" not in r


# ── served record is repo-scoped ──────────────────────────────────────


def test_served_symbol_ids_are_scoped_by_repo():
    tt.note_served(["src/x.py::f#function"], repo="alpha/one")
    tt.note_served(["src/y.py::g#function"], repo="beta/two")
    assert tt.served_symbol_ids(repo="alpha/one") == frozenset({"src/x.py::f#function"})
    assert tt.served_symbol_ids(repo="beta/two") == frozenset({"src/y.py::g#function"})
    assert tt.served_symbol_ids() == frozenset({"src/x.py::f#function", "src/y.py::g#function"})
    # the same relative id served under both repos is attested under both
    tt.note_served(["src/x.py::f#function"], repo="beta/two")
    assert "src/x.py::f#function" in tt.served_symbol_ids(repo="beta/two")
    # an id recorded with no repo (a legacy caller) never attests a scoped handoff
    tt.note_served(["src/z.py::h#function"])
    assert "src/z.py::h#function" not in tt.served_symbol_ids(repo="alpha/one")
    assert "src/z.py::h#function" in tt.served_symbol_ids()


def test_repo_scope_survives_eviction():
    tt.note_served(["src/x.py::f#function"], repo="alpha/one")
    tt.note_served([f"src/m{i}.py::f#function" for i in range(tt._YIELD_SERVED_MAXSIZE)], repo="beta/two")
    assert "src/x.py::f#function" not in tt.served_symbol_ids()
    tt.note_served(["src/x.py::f#function"], repo="beta/two")
    assert tt.served_symbol_ids(repo="alpha/one") == frozenset(), "an evicted id kept its old repo"


def test_server_finalize_attests_only_ids_served_under_the_handoff_repo(monkeypatch):
    tt.note_served(["src/x.py::f#function"], repo="alpha/one")
    captured = {}

    def fake_finalize(**kwargs):
        captured.update(kwargs)
        return {"ok": True}

    monkeypatch.setattr(handoff, "finalize_handoff", fake_finalize)
    server._RAW_CATALOG = None
    server._DECLARED_ARG_KEYS = None
    server._TOOL_SCHEMAS = None
    args = {"repo": "beta/two", "task": "t", "sections": [{"heading": "h", "content": "c"}],
            "evidence_refs": ["src/x.py::f#function"]}
    asyncio.run(server._call_tool_impl("finalize_handoff", args))
    assert captured, "finalize_handoff was not dispatched"
    assert set(captured["served_ids"]) == set()
    asyncio.run(server._call_tool_impl("finalize_handoff", {**args, "repo": "alpha/one"}))
    assert set(captured["served_ids"]) == {"src/x.py::f#function"}


def test_server_records_the_repo_a_search_served_under(monkeypatch):
    from jcodemunch_mcp.tools import search_symbols as ss_mod

    # search_symbols needs an index to run for real; the yield hook runs on the
    # dispatcher's result regardless, so stand in for the tool body only.
    monkeypatch.setattr(ss_mod, "search_symbols", lambda **kw: {"results": [{"id": "src/x.py::f#function"}]})
    server._RAW_CATALOG = None
    server._DECLARED_ARG_KEYS = None
    server._TOOL_SCHEMAS = None
    asyncio.run(server._call_tool_impl("search_symbols", {"repo": "alpha/one", "query": "f"}))
    assert "src/x.py::f#function" in tt.served_symbol_ids(repo="alpha/one")
    assert "src/x.py::f#function" not in tt.served_symbol_ids(repo="beta/two")
