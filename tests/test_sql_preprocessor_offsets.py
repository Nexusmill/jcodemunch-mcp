"""sql_preprocessor.py: directive offsets are file BYTE offsets, an unclosed
directive never annexes its neighbour, and Jinja stripping preserves length.

From the 2026-09-11 re-audit: ``extract_dbt_directives`` stored ``m.start()`` of
a regex run over the decoded str as ``byte_offset`` (wrong after any multi-byte
character); its end-tag search was a bare ``search()`` so an unclosed
``{% macro foo %}`` swallowed the following macro's body and ``{% endmacro %}``;
and ``strip_jinja`` shrank every ``{{ … }}`` to nine bytes, so every
tree-sitter SQL symbol after the first Jinja token carried offsets and a
content hash into text that does not exist in the file.
"""

from __future__ import annotations

import pytest

from jcodemunch_mcp.parser.extractor import parse_file
from jcodemunch_mcp.parser.sql_preprocessor import (
    JINJA_PATTERN,
    extract_dbt_directives,
    strip_jinja,
)
from jcodemunch_mcp.parser.symbols import compute_content_hash
from jcodemunch_mcp.parser.text_offsets import CharToByte


@pytest.fixture(autouse=True)
def _all_languages(monkeypatch):
    import jcodemunch_mcp.config as cfg
    monkeypatch.setattr(cfg, "is_language_enabled", lambda *a, **k: True)


# ── CharToByte ─────────────────────────────────────────────────────────


def test_char_to_byte_matches_prefix_encoding():
    text = "aäb€c \U0001F600 d"
    c2b = CharToByte(text)
    for i in range(len(text) + 1):
        assert c2b(i) == len(text[:i].encode("utf-8"))
    # a smaller index restarts cleanly
    assert c2b(1) == 1
    assert c2b(3) == len(text[:3].encode("utf-8"))


# ── directive byte offsets ────────────────────────────────────────────


def test_directive_offsets_are_byte_offsets():
    sql = "-- café — notes\n{% macro f() %}select 1{% endmacro %}\n"
    b = sql.encode("utf-8")
    (d,) = extract_dbt_directives(b)
    assert d.byte_offset == b.index(b"{% macro")
    assert b[d.byte_offset:d.byte_offset + d.byte_length] == b"{% macro f() %}select 1{% endmacro %}"
    assert d.line == 2 and d.end_line == 2


# ── nesting-aware end tag ─────────────────────────────────────────────


def test_unclosed_directive_does_not_annex_its_neighbour():
    sql = (
        "{% macro foo() %}\n"
        "select 1\n"
        "{% macro bar() %}\n"
        "select 2\n"
        "{% endmacro %}\n"
    )
    b = sql.encode("utf-8")
    foo, bar = extract_dbt_directives(b)
    assert (foo.name, bar.name) == ("foo", "bar")
    assert foo.byte_offset + foo.byte_length <= bar.byte_offset, "foo's span ran into bar"
    assert bar.end_line == 5


def test_nested_same_keyword_directive_closes_at_its_own_end_tag():
    sql = (
        "{% macro outer() %}\n"
        "  {% macro inner() %}x{% endmacro %}\n"
        "  y\n"
        "{% endmacro %}\n"
        "{% macro after() %}z{% endmacro %}\n"
    )
    b = sql.encode("utf-8")
    outer, inner, after = extract_dbt_directives(b)
    assert (outer.end_line, inner.end_line, after.end_line) == (4, 2, 5)
    assert b[outer.byte_offset:outer.byte_offset + outer.byte_length].endswith(b"y\n{% endmacro %}")


# ── strip_jinja preserves the byte layout ─────────────────────────────


@pytest.mark.parametrize("src", [
    b"SELECT * FROM {{ ref('orders') }} WHERE {% if true %}1=1{% endif %}",
    b"{{x}}\nSELECT 1",
    b"{# multi\nline\ncomment #}\nSELECT \xc3\xa9 FROM {{ ref('caf\xc3\xa9') }}",
    b"{{ config(materialized='table') }}\nCREATE TABLE t (id int);\n",
])
def test_strip_jinja_preserves_length_and_newlines(src):
    out = strip_jinja(src)
    assert len(out) == len(src)
    assert [i for i, c in enumerate(out) if c == 0x0A] == [i for i, c in enumerate(src) if c == 0x0A]
    assert b"{{" not in out and b"{%" not in out and b"{#" not in out
    for m in JINJA_PATTERN.finditer(src.decode("utf-8")):
        if len(m.group(0).encode("utf-8")) >= 9:
            assert b"__jinja__" in out
            break
    # everything OUTSIDE the jinja spans is byte-identical
    kept = bytearray(src)
    for m in JINJA_PATTERN.finditer(src.decode("utf-8")):
        s = len(src.decode("utf-8")[:m.start()].encode("utf-8"))
        e = s + len(m.group(0).encode("utf-8"))
        kept[s:e] = out[s:e]
    assert bytes(kept) == out


# ── end to end: dbt model symbols address the real file ───────────────


def test_dbt_model_symbols_address_the_real_file():
    sql = (
        "{{ config(materialized='table', schema='analytics_marts_long_name') }}\n"
        "CREATE TABLE orders_summary (id int, total int);\n"
    )
    b = sql.encode("utf-8")
    (t,) = [s for s in parse_file(sql, "models/orders_summary.sql", "sql", source_bytes=b) if s.name == "orders_summary"]
    assert t.byte_offset == b.index(b"CREATE TABLE")
    real_slice = b[t.byte_offset:t.byte_offset + t.byte_length]
    assert real_slice.startswith(b"CREATE TABLE")
    assert t.content_hash == compute_content_hash(real_slice)
    assert t.line == 2


def test_symbol_spanning_a_jinja_token_hashes_the_real_bytes():
    sql = "-- \u00e9\nCREATE VIEW v AS SELECT * FROM {{ ref('orders') }} WHERE x = 1;\n"
    b = sql.encode("utf-8")
    (v,) = [s for s in parse_file(sql, "models/v.sql", "sql", source_bytes=b) if s.name == "v"]
    real_slice = b[v.byte_offset:v.byte_offset + v.byte_length]
    assert real_slice.startswith(b"CREATE VIEW v")
    assert b"{{ ref('orders') }}" in real_slice
    assert v.content_hash == compute_content_hash(real_slice), "hash was taken over the placeholder text"
