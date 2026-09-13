"""render_diagram: a label is data, a theme is a promise, a kind is not a filter.

From the 2026-09-11 re-audit: ``_sanitize_label`` neutralised quotes and angle
brackets but not newlines, so an untrusted label (a symbol name, a route
label, a summary) could end the statement it sat in and start its own
Mermaid statement; ``_render_signal_chains`` iterated a fixed tuple of six
kinds, silently dropping every chain of any other kind and crashing with
IndexError on the orphan note when nothing was left; and an unknown theme
fell back to the flow palette while ``_meta.theme`` echoed the name that was
never applied.
"""

from __future__ import annotations

from jcodemunch_mcp.tools.render_diagram import _sanitize_label, render_diagram

_CALLERS = {
    "symbol": {"id": "a.py::f#function", "name": "f", "kind": "function"},
    "callers": [{"id": "b.py::g#function", "name": "g", "file": "b.py", "resolution": "ast_resolved"}],
    "callees": [],
}


def test_sanitize_label_folds_every_line_break():
    assert _sanitize_label("a\nb") == "a b"
    assert _sanitize_label("a\r\nb\rc") == "a b c"
    assert _sanitize_label('say "hi" <b>') == "say 'hi' &lt;b&gt;"


def test_a_newline_in_an_untrusted_label_cannot_start_a_statement():
    payload = "evil\n  style nd0 fill:#000000\n  x"
    src = dict(_CALLERS, callers=[{**_CALLERS["callers"][0], "name": payload}])
    out = render_diagram(src)
    lines = [ln.strip() for ln in out["mermaid"].splitlines()]
    assert "style nd0 fill:#000000" not in lines
    assert any("evil   style nd0 fill:#000000   x" in ln for ln in lines), "the label was lost, not folded"


def test_unknown_chain_kinds_are_rendered_not_dropped():
    src = {
        "chains": [
            {"kind": "grpc", "gateway_name": "Svc.Do", "symbols": ["Svc.Do", "impl"], "reach": 2},
            {"kind": "http", "gateway_name": "GET /x", "symbols": ["get_x", "impl"], "reach": 1},
        ],
        "gateway_count": 2, "orphan_symbols": 3, "orphan_symbol_pct": 12.5,
    }
    out = render_diagram(src)
    assert "error" not in out
    assert out["pruned_count"] == 0
    assert "Svc_Do->>+impl: calls" in out["mermaid"]
    assert "get_x->>+impl: calls" in out["mermaid"]
    assert "12.5% orphan symbols" in out["mermaid"]


def test_orphan_note_survives_a_payload_with_only_unknown_kinds():
    src = {"chains": [{"kind": "grpc", "gateway_name": "Svc.Do", "symbols": ["Svc.Do", "impl"], "reach": 2}],
           "gateway_count": 1, "orphan_symbols": 3, "orphan_symbol_pct": 12.5}
    out = render_diagram(src)
    assert "error" not in out and "12.5% orphan symbols" in out["mermaid"]
    assert "Svc_Do->>+impl: calls" in out["mermaid"]


def test_meta_theme_names_the_palette_actually_applied():
    out = render_diagram(_CALLERS, theme="neon")
    assert out["_meta"]["theme"] == "flow"
    assert out["_meta"]["theme_requested"] == "neon"
    ok = render_diagram(_CALLERS, theme="risk")
    assert ok["_meta"]["theme"] == "risk" and "theme_requested" not in ok["_meta"]
