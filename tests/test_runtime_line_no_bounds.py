"""Runtime ingest: untrusted line numbers and file paths must never abort a batch.

Covers the 2026-09-11 re-audit cluster (otel / stack_log / resolve / ingest /
stack_ingest): an out-of-int64 ``code.lineno`` or stack-frame line number
reached SQLite's parameter binding unbounded (OverflowError, whole batch lost),
the JSON-Lines stack path compiled its JVM/Node frame regexes without
``re.MULTILINE`` (zero frames, event silently dropped), and the resolver's
suffix fallback interpolated raw path segments into ``LIKE`` unescaped
(``_`` acted as a wildcard, mis-attributing runtime confidence).
"""

from __future__ import annotations

import json
import sqlite3

from jcodemunch_mcp.runtime import ingest_otel_stream, ingest_stack_log_stream
from jcodemunch_mcp.runtime.otel import _coerce_int, iter_otel_from_text
from jcodemunch_mcp.runtime.resolve import resolve_to_symbol_id
from jcodemunch_mcp.runtime.stack_log import _parse_frames, iter_events_from_text, iter_stack_from_text
from jcodemunch_mcp.storage.sqlite_store import SQLiteIndexStore

INT64_MIN = -(2**63)
INT64_MAX = 2**63 - 1
HUGE = "99999999999999999999999999999"  # > int64, fits in a Python int


def _otel_line(file_path: str, line_no: str, function_name: str) -> str:
    return json.dumps({
        "resourceSpans": [{
            "scopeSpans": [{
                "spans": [{
                    "name": f"GET /{function_name}",
                    "startTimeUnixNano": "1000000000000000000",
                    "endTimeUnixNano": "1000000000001000000",
                    "attributes": [
                        {"key": "code.filepath", "value": {"stringValue": file_path}},
                        {"key": "code.lineno", "value": {"intValue": line_no}},
                        {"key": "code.function", "value": {"stringValue": function_name}},
                    ],
                }],
            }],
        }]
    })


def _seed(tmp_path, name: str, rows: str):
    store = SQLiteIndexStore(base_path=str(tmp_path))
    db_path = store._db_path("local", name)
    conn = store._connect(db_path)
    try:
        conn.executescript(f"INSERT INTO symbols (id, file, name, kind, line, end_line) VALUES {rows};")
        conn.commit()
    finally:
        conn.close()
    return store, db_path


HANDLERS_ROWS = """
    ('app/handlers.py::process_request#function', 'app/handlers.py', 'process_request', 'function', 10, 30),
    ('app/db.py::query#function', 'app/db.py', 'query', 'function', 1, 100)
"""


# ── otel.py: code.lineno coercion ─────────────────────────────────────


def test_coerce_int_bounds_to_sqlite_int64():
    assert _coerce_int("12") == 12
    assert _coerce_int(str(INT64_MAX)) == INT64_MAX
    assert _coerce_int(str(INT64_MIN)) == INT64_MIN
    assert _coerce_int(str(INT64_MAX + 1)) is None
    assert _coerce_int(str(INT64_MIN - 1)) is None
    assert _coerce_int(HUGE) is None
    assert _coerce_int("not a number") is None
    assert _coerce_int(None) is None


def test_otel_span_with_oversized_lineno_keeps_the_span():
    spans = list(iter_otel_from_text(_otel_line("app/db.py", HUGE, "query")))
    assert len(spans) == 1
    assert spans[0].line_no is None
    assert spans[0].file_path == "app/db.py"
    assert spans[0].function_name == "query"


# ── stack_log.py: JSON-Lines frame extraction + line bounds ───────────


def test_json_lines_jvm_trace_yields_frames():
    trace = (
        "java.lang.IllegalStateException: boom\n"
        "    at com.example.Service.handle(Service.java:42)\n"
        "    at com.example.Main.main(Main.java:7)\n"
    )
    events = list(iter_stack_from_text(json.dumps({"stack_trace": trace, "level": "ERROR"}) + "\n", fmt="jsonl"))
    assert len(events) == 1
    frames = events[0].frames
    assert [(f.file_path, f.line_no, f.function_name) for f in frames] == [
        ("Service.java", 42, "handle"),
        ("Main.java", 7, "main"),
    ]


def test_json_lines_node_trace_yields_frames():
    trace = (
        "TypeError: cannot read properties of undefined\n"
        "    at handleRequest (src/server.js:120:7)\n"
        "    at src/anon.js:9:5\n"
    )
    events = list(iter_stack_from_text(json.dumps({"stack_trace": trace}) + "\n", fmt="jsonl"))
    assert len(events) == 1
    frames = events[0].frames
    assert [(f.file_path, f.line_no, f.function_name) for f in frames] == [
        ("src/server.js", 120, "handleRequest"),
        ("src/anon.js", 9, None),
    ]


def test_parse_frames_bounds_line_numbers_in_every_dialect():
    py = _parse_frames(f'  File "app/x.py", line {HUGE}, in run\n    pass\n')
    assert [(f.file_path, f.line_no) for f in py] == [("app/x.py", None)]

    jvm = _parse_frames(f"boom\n    at com.example.A.b(A.java:{HUGE})\n")
    assert [(f.file_path, f.line_no) for f in jvm] == [("A.java", None)]

    node = _parse_frames(f"Error: x\n    at fn (src/a.js:{HUGE}:1)\n")
    assert [(f.file_path, f.line_no) for f in node] == [("src/a.js", None)]


def test_plain_text_blocks_bound_line_numbers():
    text = (
        "Traceback (most recent call last):\n"
        f'  File "app/x.py", line {HUGE}, in run\n'
        "    pass\n"
        "ValueError: x\n"
        "com.example.BoomException: bad\n"
        f"    at com.example.A.b(A.java:{HUGE})\n"
        "\n"
        "TypeError: y\n"
        f"    at fn (src/a.js:{HUGE}:1)\n"
    )
    events = list(iter_events_from_text(text))
    assert len(events) == 3
    for ev in events:
        assert len(ev.frames) == 1
        assert ev.frames[0].line_no is None


# ── resolve.py: defence in depth + LIKE escaping ───────────────────────


def test_resolve_tolerates_out_of_range_line_no(tmp_path):
    store, db_path = _seed(tmp_path, "r1", HANDLERS_ROWS)
    conn = store._connect(db_path)
    try:
        sid = resolve_to_symbol_id(conn, "app/db.py", line_no=10**30, function_name="query")
        assert sid == "app/db.py::query#function"
        assert resolve_to_symbol_id(conn, "app/db.py", line_no=-(10**30), function_name=None) is None
    finally:
        conn.close()


def test_resolve_suffix_match_escapes_like_wildcards(tmp_path):
    # The decoy's symbol has the SMALLER line range, so an unescaped `_`
    # (matching the `X`) makes the candidate ranking prefer it deterministically.
    rows = """
        ('my_module.py::real_target#function', 'my_module.py', 'real_target', 'function', 1, 4),
        ('myXmodule.py::decoy#function', 'myXmodule.py', 'decoy', 'function', 1, 2),
        ('pct/100%.py::pct#function', 'pct/100%.py', 'pct', 'function', 1, 4),
        ('pct/100Z.py::pct_decoy#function', 'pct/100Z.py', 'pct_decoy', 'function', 1, 2)
    """
    store, db_path = _seed(tmp_path, "r2", rows)
    conn = store._connect(db_path)
    try:
        assert resolve_to_symbol_id(conn, "/srv/app/my_module.py", line_no=1) == "my_module.py::real_target#function"
        assert resolve_to_symbol_id(conn, "/srv/app/pct/100%.py", line_no=1) == "pct/100%.py::pct#function"
    finally:
        conn.close()


# ── ingest: one malformed record must not lose the batch ──────────────


def test_otel_ingest_batch_survives_one_oversized_lineno(tmp_path):
    _store, db_path = _seed(tmp_path, "i1", HANDLERS_ROWS)
    text = _otel_line("app/handlers.py", "12", "process_request") + "\n" + _otel_line("app/db.py", HUGE, "query") + "\n"
    result = ingest_otel_stream(db_path=str(db_path), text=text)
    assert result["records"] == 2
    assert result["mapped"] == 2  # the malformed line falls back to the function-name match
    conn = sqlite3.connect(str(db_path))
    try:
        assert conn.execute("SELECT COUNT(*) FROM runtime_calls").fetchone()[0] == 2
    finally:
        conn.close()


def test_stack_ingest_batch_survives_one_oversized_frame_line(tmp_path):
    _store, db_path = _seed(tmp_path, "i2", HANDLERS_ROWS)
    text = (
        "Traceback (most recent call last):\n"
        '  File "app/handlers.py", line 12, in process_request\n'
        "    pass\n"
        f'  File "app/db.py", line {HUGE}, in query\n'
        "    pass\n"
        "ValueError: x\n"
    )
    result = ingest_stack_log_stream(db_path=str(db_path), text=text, fmt="plain")
    assert result["records"] == 1
    assert result["frames"] == 2
    assert result["mapped"] == 2
    conn = sqlite3.connect(str(db_path))
    try:
        assert conn.execute("SELECT COUNT(*) FROM runtime_calls").fetchone()[0] == 2
    finally:
        conn.close()
