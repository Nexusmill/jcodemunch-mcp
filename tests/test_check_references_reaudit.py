"""check_references, 2026-09-11 re-audit: a file whose same-named symbol carries no usable
``line`` is skipped whole by the content scan (a documented, deliberate degrade - see the file's
own ``unspanned_files`` comment) but the result said NOTHING about it, so ``is_referenced: False``
could stand on a scan that never opened the file. The skipped files are now named in the result.
"""

from __future__ import annotations

import pytest

from jcodemunch_mcp.parser.symbols import Symbol
from jcodemunch_mcp.storage import IndexStore
from jcodemunch_mcp.tools.check_references import check_references


def _index(tmp_path, *, line: int):
    store = IndexStore(base_path=str(tmp_path / "idx"))
    store.save_index(
        owner="test", name="span",
        source_files=["src/utils.py", "src/app.py"],
        symbols=[Symbol(
            id="src/utils.py::helper#function", file="src/utils.py",
            name="helper", qualified_name="helper", kind="function",
            language="python", signature="def helper(): pass", line=line, end_line=line,
        )],
        raw_files={
            "src/utils.py": "def helper(): pass\n\nhelper()\n",
            "src/app.py": "x = 1\n",
        },
        languages={"python": 2},
        file_languages={"src/utils.py": "python", "src/app.py": "python"},
        file_summaries={"src/utils.py": "", "src/app.py": ""},
    )
    return str(tmp_path / "idx")


def test_a_file_skipped_for_want_of_a_span_is_named_in_the_result(tmp_path):
    res = check_references(repo="test/span", identifier="helper", storage_path=_index(tmp_path, line=0))
    assert res["is_referenced"] is False and res["content_count"] == 0
    assert res["unscanned_files"] == ["src/utils.py"], res


def test_control_a_spanned_symbol_scans_its_file_and_carries_no_such_key(tmp_path):
    res = check_references(repo="test/span", identifier="helper", storage_path=_index(tmp_path, line=1))
    assert res["is_referenced"] is True and res["content_count"] == 1  # the call on line 3, outside the span
    assert "unscanned_files" not in res


def test_the_batch_form_carries_the_key_per_identifier(tmp_path):
    res = check_references(repo="test/span", identifiers=["helper", "nothing"], storage_path=_index(tmp_path, line=0))
    by_ident = {r["identifier"]: r for r in res["results"]}
    assert by_ident["helper"]["unscanned_files"] == ["src/utils.py"]
    assert "unscanned_files" not in by_ident["nothing"]


@pytest.mark.parametrize("search_content", [False])
def test_control_no_content_scan_means_no_unscanned_claim(tmp_path, search_content):
    res = check_references(repo="test/span", identifier="helper", search_content=search_content, storage_path=_index(tmp_path, line=0))
    assert "unscanned_files" not in res and "content_references" not in res
