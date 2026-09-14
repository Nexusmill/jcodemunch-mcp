"""negative_evidence claimed "no implementation found" for scans the verdict itself marked degraded.

From the 2026-09-11 re-audit of retrieval/verdict.py. ``build_verdict``
computes one ``state``; ten gates mark a zero-result scan ``degraded``
because it cannot prove absence (timed out, semantic provider unavailable,
index rebuilt underneath the scan, corpus proven incomplete, uncommitted
edits in scope, freshness unknown, subject moved, inputs unreadable, matches
dropped by the packer, mode cannot prove absence). The legacy
``negative_evidence`` block - the one ``search_symbols`` renders as "Do not
claim this feature exists" at the TOP LEVEL of the response, which survives
the default ``meta_fields: []`` that strips the correcting ``_meta.verdict``
- was suppressed by re-deriving SIX of those ten conditions by hand, so
``timed_out``, ``semantic unavailable``, ``coverage incomplete`` and
``index_changed`` still produced ``no_implementation_found`` with the verdict
saying ``degraded`` in the same response. The suppression now follows the
state itself: a degraded zero-result scan never carries the legacy claim.

``index_changed`` was the one gate whose legacy claim was pinned as
deliberate in v1.108.168 ("the zero-result trigger is unchanged"); v1.108.184
then established that a scan which cannot establish absence must not say
"no implementation found", and this closes the last exception under that
rule. ``tests/test_v1_108_168.py`` is updated in the same commit.
"""

from __future__ import annotations

import pytest

from jcodemunch_mcp.retrieval import verdict as V
from jcodemunch_mcp.retrieval.verdict import STATE_ABSENT, STATE_DEGRADED, build_verdict


def _degraded_zero_result_cases(monkeypatch):
    monkeypatch.setattr(V, "_semantic_provider_available", lambda: False)
    return {
        "timed_out": dict(timed_out=True),
        "semantic_unavailable": dict(semantic_requested=True),
        "index_changed": dict(index_changed=True),
        "coverage_incomplete": dict(coverage={"complete": False, "files_indexed": 1, "files_eligible": 2}),
        "working_tree_blocks": dict(working_tree={"blocks": True, "files_not_in_index": 1}),
        "freshness_unknown": dict(freshness="unknown"),
        "moved_during_scan": dict(moved_during_scan="HEAD moved"),
        "incomplete": dict(incomplete={"files_unreadable": 1, "note": "1 file unreadable"}),
        "packed_empty": dict(matches_before_packing=3),
        "absence_unprovable": dict(absence_unprovable="cosine ranking cannot prove absence."),
    }


@pytest.mark.parametrize("gate", ["timed_out", "semantic_unavailable", "index_changed", "coverage_incomplete"])
def test_the_four_omitted_gates_no_longer_carry_the_legacy_claim(monkeypatch, gate):
    kw = _degraded_zero_result_cases(monkeypatch)[gate]
    out = build_verdict(result_count=0, **kw)
    assert out["verdict"]["state"] == STATE_DEGRADED, out["verdict"]
    assert out["negative_evidence"] is None, (gate, out["negative_evidence"])


def test_invariant_a_degraded_zero_result_never_disagrees_with_itself(monkeypatch):
    for gate, kw in _degraded_zero_result_cases(monkeypatch).items():
        out = build_verdict(result_count=0, **kw)
        assert out["verdict"]["state"] == STATE_DEGRADED, gate
        assert out["negative_evidence"] is None, gate
        assert out["verdict"].get("absence_refused") is True, gate


def test_control_a_clean_zero_result_still_says_no_implementation_found():
    out = build_verdict(result_count=0, scanned_symbols=10, scanned_files=3)
    assert out["verdict"]["state"] == STATE_ABSENT
    assert out["negative_evidence"]["verdict"] == "no_implementation_found"
    assert out["negative_evidence"]["scanned_symbols"] == 10


def test_control_low_confidence_and_hits_are_unchanged():
    low = build_verdict(result_count=2, best_score=0.1, threshold=0.5)
    assert low["negative_evidence"]["verdict"] == "low_confidence_matches"
    hit = build_verdict(result_count=2, best_score=0.9, threshold=0.5)
    assert hit["negative_evidence"] is None and hit["verdict"]["state"] == "ok"


def test_control_a_rebuild_with_results_still_returns_them(monkeypatch):
    # index_changed is scoped to the absence path: results that were really in
    # the index are returned, the rebuild is disclosed through channels.index
    out = build_verdict(result_count=3, index_changed=True)
    assert out["verdict"]["state"] == "ok" and out["verdict"]["channels"]["index"] == "rebuilding"
    assert out["negative_evidence"] is None
