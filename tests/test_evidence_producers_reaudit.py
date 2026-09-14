"""evidence/producers: a receipt binds the subject it was handed, and an
absence receipt with no scan on record does not claim to prove absence.

From the 2026-09-11 re-audit (a partial review; both findings verified here
before being fixed): ``_norm_file`` used ``str.lstrip("./")`` - a character
class - so a symbol in ``.github/ci.py`` was receipted under the subject
file ``github/ci.py``; and ``mint()``'s absence branch computed the refusal
only when a scan record existed, so a missing record produced
``proves_absence: True`` with no limitation - the frozen record being None
is exactly what finalization later refuses.
"""

from __future__ import annotations

import pytest

from jcodemunch_mcp import handoff
from jcodemunch_mcp.evidence import producers, receipts
from jcodemunch_mcp.tools.index_folder import index_folder


@pytest.fixture(autouse=True)
def _clean():
    handoff.clear_absences()
    receipts.clear_receipts()
    yield
    handoff.clear_absences()
    receipts.clear_receipts()


@pytest.fixture
def repo(tmp_path):
    src = tmp_path / "src"
    (src / ".github").mkdir(parents=True)
    (src / ".github" / "ci.py").write_text("def job():\n    return 1\n", encoding="utf-8")
    store = str(tmp_path / "store")
    r = index_folder(str(src), use_ai_summaries=False, storage_path=store)
    assert r.get("success"), r
    return r["repo"], store


def _verdict(**over):
    v = {"state": "absent", "scanned": {"symbols": 1, "files": 1},
         "channels": {"lexical": "ok", "semantic": "off", "index": "fresh"},
         "coverage": {"complete": True}, "truncated": False, "scorer": 1}
    v.update(over)
    return v


def test_norm_file_keeps_a_leading_dot_segment():
    assert producers._norm_file(".github/ci.py") == ".github/ci.py"
    assert producers._norm_file("./src/x.py") == "src/x.py"
    assert producers._norm_file(".\\src\\x.py") == "src/x.py"
    assert producers._norm_file("../x.py") == "../x.py"


def test_a_dotdir_symbol_is_receipted_under_its_real_file(repo):
    repo_id, store = repo
    row = {"id": ".github/ci.py::job#function", "file": ".github/ci.py", "line": 1, "end_line": 2}
    result = {"results": [row], "_meta": {"verdict": _verdict(state="found")}}
    carrier = producers.mint("search_symbols", {"repo": repo_id, "query": "job"}, result, repo_id, storage_path=store)
    assert carrier and carrier["ids"], "precondition: a positive receipt was minted"
    envelope, why = receipts.lookup(carrier["ids"][0])
    assert envelope, why
    assert envelope["subject"]["file"] == ".github/ci.py"


def test_an_absence_receipt_with_no_scan_on_record_does_not_claim_absence(repo):
    repo_id, store = repo
    result = {"results": [], "_meta": {"verdict": _verdict()}}
    # no note_absence() ran for this query, so nothing is on record
    carrier = producers.mint("search_symbols", {"repo": repo_id, "query": "nothing_here"}, result, repo_id, storage_path=store)
    assert carrier and carrier["proof_kinds"] == ["symbol_lookup_absence"]
    envelope, why = receipts.lookup(carrier["ids"][0])
    assert envelope, why
    assert envelope["capabilities"]["proves_absence"] is False
    assert any("no scan" in lim or "not on record" in lim for lim in envelope["limitations"]), envelope["limitations"]
    assert envelope.get("absence_record") is None


def test_an_absence_receipt_with_a_citable_scan_still_proves_absence(repo):
    repo_id, store = repo
    ref, refusal = handoff.note_absence("search_symbols", repo_id, "nothing_here", _verdict(), arguments={})
    assert ref and refusal is None
    result = {"results": [], "_meta": {"verdict": _verdict()}}
    carrier = producers.mint("search_symbols", {"repo": repo_id, "query": "nothing_here"}, result, repo_id, storage_path=store)
    envelope, _ = receipts.lookup(carrier["ids"][0])
    assert envelope["capabilities"]["proves_absence"] is True
    assert envelope["absence_record"] is not None
