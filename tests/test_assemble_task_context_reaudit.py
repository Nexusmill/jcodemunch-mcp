"""assemble_task_context: the capsule must say what it did NOT deliver.

From the 2026-09-11 re-audit: the orientation stage imported a name that
does not exist (``digest``; the export is ``compose_digest``), so it failed on
every call for every repo and the failure was swallowed into a debug log; a
stage whose payload was dropped for budget (or that delivered nothing) was
still listed in ``stages_run`` with no flag, so a reader concluded "no
callers" when the answer was never delivered; and the token-savings ledger
was scaled to the whole indexed repository regardless of what the call
touched. Fixing the orientation stage also has to keep it from consuming the
``digest`` tool's since-last-session state.
"""

from __future__ import annotations

import logging
import os

import pytest

from jcodemunch_mcp.tools import digest as digest_mod
from jcodemunch_mcp.tools.assemble_task_context import assemble_task_context
from jcodemunch_mcp.tools.index_folder import index_folder

_FILES = {
    "main.py": "from util import helper\n\ndef main():\n    helper()\n    helper()\n\nif __name__ == '__main__':\n    main()\n",
    "util.py": "def helper():\n    return 1\n",
}


def _make_repo(tmp_path, files=_FILES, noise: int = 0):
    src = tmp_path / "src"
    store = tmp_path / "store"
    store.mkdir()
    for rel, body in files.items():
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    for i in range(noise):
        p = src / "unrelated" / f"mod_{i}.py"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            f"def noise_{i}():\n    '''padding padding padding padding padding'''\n    return {i}\n",
            encoding="utf-8",
        )
    r = index_folder(str(src), use_ai_summaries=False, storage_path=str(store))
    assert r.get("success"), r
    return r["repo"], str(store)


# ── orientation actually runs ─────────────────────────────────────────


def test_orientation_stage_delivers_a_digest_entry(tmp_path, caplog):
    repo, store = _make_repo(tmp_path)
    with caplog.at_level(logging.DEBUG, logger="jcodemunch_mcp.tools.assemble_task_context"):
        out = assemble_task_context(
            repo, "explore this repo", intent="explore", include=["orientation"],
            token_budget=200000, storage_path=store,
        )
    skipped = [r.getMessage() for r in caplog.records if "skipped" in r.getMessage()]
    assert skipped == [], skipped
    orientation = [e for e in out["entries"] if e["stage"] == "orientation"]
    assert len(orientation) == 1
    entry = orientation[0]
    assert entry["source_tool"] == "digest"
    assert isinstance(entry["summary"], str) and entry["summary"].strip()
    assert isinstance(entry["hotspots"], list) and isinstance(entry["dead_code"], list)
    assert isinstance(entry["changed_files"], list)


def test_orientation_does_not_consume_the_digest_session_state(tmp_path):
    repo, store = _make_repo(tmp_path)
    owner, name = repo.split("/", 1)
    state = digest_mod._state_path(owner, name, store)
    assert not state.exists()
    assemble_task_context(
        repo, "explore this repo", intent="explore", include=["orientation"],
        token_budget=200000, storage_path=store,
    )
    assert not state.exists(), "orientation wrote the digest tool's since-last-session state"
    # control: the real digest tool still records its session at that path
    digest_mod.compose_digest(repo, storage_path=store)
    assert state.exists()


# ── budget honesty ────────────────────────────────────────────────────


def test_budget_drop_is_flagged_not_silent(tmp_path):
    repo, store = _make_repo(tmp_path)
    full = assemble_task_context(
        repo, "debug helper", symbols=["helper"], intent="debug",
        token_budget=200000, storage_path=store,
    )
    assert full["budget_exhausted"] is False
    delivered = {e["stage"] for e in full["entries"]}
    assert {"anchor", "callers"} <= delivered
    for stage in full["stages_without_entries"]:
        assert stage not in delivered
    anchor_cost = sum(e["tokens"] for e in full["entries"] if e["stage"] == "anchor")

    tight = assemble_task_context(
        repo, "debug helper", symbols=["helper"], intent="debug",
        token_budget=anchor_cost + 1, storage_path=store,
    )
    got = {e["stage"] for e in tight["entries"]}
    assert got == {"anchor"}
    assert tight["budget_exhausted"] is True
    # every stage that was invoked but delivered nothing is named
    assert set(tight["stages_run"]) - got <= set(tight["stages_without_entries"])
    assert "callers" in tight["stages_without_entries"]


def test_cross_repo_layer_refused_for_budget_is_named_too(tmp_path, monkeypatch):
    # gate catch (round 1): the cross-repo layer appended itself to stages_run
    # without honouring _add_entry's refusal, so it was the one stage that
    # could still be listed with no entry and no per-stage flag.
    from jcodemunch_mcp.tools import get_cross_repo_map as xr_mod

    repo, store = _make_repo(tmp_path)
    monkeypatch.setattr(
        xr_mod, "get_cross_repo_map",
        lambda **kw: {"repos": [{"repo": repo}], "cross_repo_edges": [
            {"to_repo": "other/dep", "package_name": "p" * 4000}]},
    )
    full = assemble_task_context(
        repo, "debug helper", symbols=["helper"], intent="debug", include=["anchor"],
        cross_repo=True, token_budget=200000, storage_path=store,
    )
    assert "cross_repo" in {e["stage"] for e in full["entries"]}, "precondition: the layer delivers"
    anchor_cost = sum(e["tokens"] for e in full["entries"] if e["stage"] == "anchor")
    tight = assemble_task_context(
        repo, "debug helper", symbols=["helper"], intent="debug", include=["anchor"],
        cross_repo=True, token_budget=anchor_cost + 1, storage_path=store,
    )
    assert {e["stage"] for e in tight["entries"]} == {"anchor"}
    assert tight["budget_exhausted"] is True
    assert set(tight["stages_run"]) - {"anchor"} <= set(tight["stages_without_entries"])
    assert "cross_repo" in tight["stages_without_entries"]


# ── token-savings ledger is scoped to what the call touched ───────────


def test_tokens_saved_is_scoped_to_touched_files(tmp_path):
    repo, store = _make_repo(tmp_path, files={"util.py": "def helper():\n    return 1\n"}, noise=50)
    util_size = os.path.getsize(tmp_path / "src" / "util.py")
    out = assemble_task_context(
        repo, "debug helper", symbols=["helper"], intent="debug",
        include=["anchor"], token_budget=200000, storage_path=store,
    )
    assert [e["stage"] for e in out["entries"]] == ["anchor"]
    honest_ceiling = (util_size * 5) // 4 + 200
    assert out["_meta"]["tokens_saved"] <= honest_ceiling, out["_meta"]


def test_tokens_saved_still_counts_files_the_capsule_reaches(tmp_path):
    # A sizeable caller: once the callers stage names main.py, its bytes are
    # part of what the agent would otherwise have read - and no more than that.
    padded = dict(_FILES)
    padded["main.py"] = (
        "from util import helper\n\ndef main():\n    '''" + ("padding " * 400)
        + "'''\n    helper()\n    helper()\n"
    )
    repo, store = _make_repo(tmp_path, files=padded)
    anchor_only = assemble_task_context(
        repo, "debug helper", symbols=["helper"], intent="debug",
        include=["anchor"], token_budget=200000, storage_path=store,
    )
    out = assemble_task_context(
        repo, "debug helper", symbols=["helper"], intent="debug",
        include=["anchor", "callers"], token_budget=200000, storage_path=store,
    )
    callers = [e for e in out["entries"] if e["stage"] == "callers"]
    assert callers and callers[0]["callers"], "precondition: helper has a caller in main.py"
    saved = out["_meta"]["tokens_saved"]
    assert saved > anchor_only["_meta"]["tokens_saved"], "the caller's file did not count"
    both = os.path.getsize(tmp_path / "src" / "util.py") + os.path.getsize(tmp_path / "src" / "main.py")
    assert saved <= max(0, (both - out["total_tokens"] * 4) // 4)
