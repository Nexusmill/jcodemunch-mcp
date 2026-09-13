"""reindex_state: a fatal reindex failure is not-fresh the moment it is
recorded, and strict mode does not invent state for repos it has never seen.

From the 2026-09-11 re-audit: ``get_reindex_status`` surfaced a ``fatal``
failure immediately (bypassing the two-failure tolerance) but
``wait_for_fresh_result`` still required two consecutive failures, so a
caller waiting on a fatally failed repo was told ``fresh: True``; and
``await_freshness_if_strict`` created per-repo state for any id it was handed,
so a never-indexed (or mistyped) repo left phantom state behind.
"""

from __future__ import annotations

import pytest

from jcodemunch_mcp import reindex_state as rs


@pytest.fixture(autouse=True)
def _clean():
    rs._repo_states.clear()
    rs._repo_events.clear()
    rs._repo_deferred_save_locks.clear()
    rs.set_freshness_mode("relaxed")
    yield
    rs._repo_states.clear()
    rs._repo_events.clear()
    rs._repo_deferred_save_locks.clear()
    rs.set_freshness_mode("relaxed")


def test_a_fatal_failure_is_not_fresh_immediately():
    rs.mark_reindex_start("owner/repo")
    rs.mark_reindex_failed("owner/repo", "watchfiles missing", fatal=True)
    assert rs.get_reindex_status("owner/repo").get("reindex_fatal") is True  # control: status agrees
    r = rs.wait_for_fresh_result("owner/repo", timeout_ms=10)
    assert r["fresh"] is False and r["reason"] == "reindex_failed"
    assert r["reindex_error"] == "watchfiles missing" and r["reindex_failures"] == 1


def test_a_fatal_failure_seen_after_a_wait_is_not_fresh_either():
    import threading

    rs.mark_reindex_start("owner/repo")

    def fail_soon():
        rs.mark_reindex_failed("owner/repo", "grammar exploded", fatal=True)

    threading.Timer(0.05, fail_soon).start()
    r = rs.wait_for_fresh_result("owner/repo", timeout_ms=2000)
    assert r["fresh"] is False and r["reason"] == "reindex_failed" and r["waited_ms"] >= 0


def test_a_single_transient_failure_is_still_tolerated():
    rs.mark_reindex_start("owner/repo")
    rs.mark_reindex_failed("owner/repo", "flaky fs")
    assert rs.wait_for_fresh_result("owner/repo", timeout_ms=10)["fresh"] is True


def test_strict_wait_on_an_unknown_repo_creates_no_state():
    rs.set_freshness_mode("strict")
    assert rs.await_freshness_if_strict("never/indexed", timeout_ms=1) is True
    assert not rs.has_any_reindex_state()
    assert "never/indexed" not in rs._repo_events


def test_strict_wait_on_a_known_repo_still_waits_for_the_event():
    import threading

    rs.set_freshness_mode("strict")
    rs.mark_reindex_start("owner/repo")
    threading.Timer(0.05, lambda: rs.mark_reindex_done("owner/repo")).start()
    assert rs.await_freshness_if_strict("owner/repo", timeout_ms=2000) is True
    assert rs._repo_events["owner/repo"].is_set()
