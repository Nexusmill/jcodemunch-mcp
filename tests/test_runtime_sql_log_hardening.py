"""runtime/sql_log.py: SELECT-list extraction must be linear on untrusted SQL,
and function names must not leak into the column list.

From the 2026-09-11 re-audit: ``_SELECT_LIST_RE`` (``.+?`` followed by a
separately quantified ``\\s+`` before ``FROM``) backtracked polynomially on
whitespace-heavy SQL -- a CPU-exhaustion vector on the file-import and
``/runtime/sql`` live-ingest paths, run once per query row (twice with
redaction on). Found while locking semantics: ``_BARE_IDENT_RE`` backtracked
an identifier to a shorter prefix to satisfy its ``(?!\\s*\\()`` lookahead, so
``count(*)`` produced a phantom column ``coun``.
"""

from __future__ import annotations

import time

import pytest

from jcodemunch_mcp.runtime.sql_log import _extract_columns, _extract_tables


def _adversarial_sql(n: int) -> str:
    # The audit probe's shape: many whitespace-padded tokens followed by "(",
    # then a real FROM so the SELECT-list regex has to find it.
    return "SELECT " + ("col" + " " * n + "( ") * n + " FROM t"


def test_select_list_extraction_is_linear_on_whitespace_heavy_sql():
    sql = _adversarial_sql(800)  # ~644 KB, well inside the default HTTP body cap
    t0 = time.perf_counter()
    _extract_columns(sql, ["t"])
    assert time.perf_counter() - t0 < 1.5


@pytest.mark.parametrize(
    "sql, tables, columns",
    [
        (
            "SELECT DISTINCT a, b.c, count(*) AS n FROM t JOIN u ON t.id = u.tid WHERE d > 1 ORDER BY e",
            ["t", "u"],
            [("b", "c"), ("t", "id"), ("u", "tid"), ("", "a"), ("", "n")],
        ),
        ("select id,\n  name\nfrom users where age > 18", ["users"], [("", "id"), ("", "name"), ("", "age")]),
        ("SELECT * FROM x", ["x"], []),
        ("INSERT INTO t (a, b) VALUES (1, 2)", ["t"], []),
        ("SELECT a FROM t; SELECT b FROM u", ["t", "u"], [("", "a")]),
        ("SELECT DISTINCT\n\tfoo FROM bar", ["bar"], [("", "foo")]),
        ("SELECTFROM t", [], []),
        ("SELECT a", [], []),
    ],
)
def test_extraction_semantics_locked(sql, tables, columns):
    got_tables = _extract_tables(sql)
    assert got_tables == tables
    assert _extract_columns(sql, got_tables) == columns


def test_function_names_are_not_columns():
    # The arguments are real column refs; the function names are not.
    cols = _extract_columns("SELECT count(*), max(price), lower (name) FROM t", ["t"])
    assert cols == [("", "price"), ("", "name")]
