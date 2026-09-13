"""parser/extractor.py: regressions pinned by the 2026-09-11 re-audit.

- a deeply nested expression (a minified/generated 1500-term ``+`` chain) blew the
  recursion limit inside the AST walk, and index_folder's per-file handler then
  dropped EVERY symbol of an otherwise valid file;
- JS/TS ``const f = () => ...`` inside a class method was qualified by the parent's
  bare name (``m.f`` instead of ``A.m.f``, colliding across classes) and a closure
  inside a plain function was promoted to ``method``;
- Fortran / Lua / Luau stored a bare NAME in ``Symbol.parent`` where every other
  extractor stores a symbol id, so hierarchy.py never attached those children;
- nine custom parsers swallowed a broken grammar as an empty file with no log line.
"""

from __future__ import annotations

import logging

import pytest

from jcodemunch_mcp.parser import extractor
from jcodemunch_mcp.parser.extractor import parse_file


@pytest.fixture(autouse=True)
def _all_languages(monkeypatch):
    import jcodemunch_mcp.config as cfg
    monkeypatch.setattr(cfg, "is_language_enabled", lambda *a, **k: True)


# ── #1 deep nesting must not lose the file ────────────────────────────


def test_deep_expression_chain_keeps_the_rest_of_the_file_python():
    src = "X = " + " + ".join(["'a'"] * 1500) + "\n\ndef keep_me():\n    return 1\n"
    names = {s.name for s in parse_file(src, "gen.py", "python")}
    assert "keep_me" in names


def test_deep_expression_chain_keeps_the_rest_of_the_file_javascript():
    src = "var s = " + "+".join(['"a"'] * 1500) + ";\nfunction keepMe() { return 1; }\n"
    names = {s.name for s in parse_file(src, "gen.js", "javascript")}
    assert "keepMe" in names


def test_walk_order_is_unchanged_by_the_iterative_walk():
    src = (
        "class A:\n"
        "    def m(self):\n"
        "        def inner():\n"
        "            return 1\n"
        "        return inner()\n"
        "    def n(self):\n"
        "        return 2\n"
        "def top():\n"
        "    return 3\n"
    )
    syms = parse_file(src, "order.py", "python")
    assert [s.qualified_name for s in syms] == ["A", "A.m", "A.m.inner", "A.n", "top"]


# ── #2 JS/TS variable functions ───────────────────────────────────────


def test_arrow_functions_are_qualified_by_the_full_parent_chain():
    src = (
        "class A { m() { const f = () => 1; return f(); } }\n"
        "class B { m() { const f = () => 2; return f(); } }\n"
    )
    fs = [s for s in parse_file(src, "demo.js", "javascript") if s.name == "f"]
    assert sorted(s.qualified_name for s in fs) == ["A.m.f", "B.m.f"]
    assert not any("~" in s.id for s in fs), "ids collided and had to be disambiguated"


def test_closure_inside_a_plain_function_is_a_function_not_a_method():
    src = "function outer() { const inner = () => 3; return inner(); }\n"
    inner = [s for s in parse_file(src, "demo.js", "javascript") if s.name == "inner"]
    assert inner and inner[0].kind == "function"
    assert inner[0].qualified_name == "outer.inner"


# ── #3 Symbol.parent is an id, never a bare name ──────────────────────


def _parents_are_ids_or_none(syms):
    ids = {s.id for s in syms}
    for s in syms:
        assert s.parent is None or s.parent in ids, f"{s.qualified_name}: parent={s.parent!r} is not a symbol id"


def test_fortran_contained_procedures_point_at_the_module_id():
    f90 = (
        "module geom\n"
        "contains\n"
        "  subroutine area(r)\n"
        "    real :: r\n"
        "  end subroutine area\n"
        "end module geom\n"
    )
    syms = parse_file(f90, "geom.f90", "fortran")
    _parents_are_ids_or_none(syms)
    mod = next(s for s in syms if s.name == "geom")
    area = next(s for s in syms if s.name == "area")
    assert area.parent == mod.id


@pytest.mark.parametrize("lang, fname, src", [
    ("lua", "m.lua", "local M = {}\nfunction M.greet(name)\n  return name\nend\nreturn M\n"),
    ("luau", "m.luau", "local M = {}\nfunction M.greet(name: string): string\n  return name\nend\nreturn M\n"),
    ("lua", "c.lua", "local C = {}\nfunction C:speak()\n  return 1\nend\nreturn C\n"),
])
def test_lua_table_methods_do_not_carry_a_bare_name_as_parent(lang, fname, src):
    syms = parse_file(src, fname, lang)
    assert any(s.name in ("greet", "speak") for s in syms)
    _parents_are_ids_or_none(syms)


# ── #5 a broken grammar propagates (index_folder records "Failed to parse") ──


@pytest.mark.parametrize("lang, fname", [
    ("pascal", "demo.pas"), ("matlab", "demo.m"), ("ada", "demo.adb"),
    ("commonlisp", "demo.lisp"), ("solidity", "demo.sol"), ("zig", "demo.zig"),
    ("powershell", "demo.ps1"), ("apex", "demo.cls"), ("ocaml", "demo.ml"),
    # the six that always propagated, as the contract the nine now share
    ("fsharp", "demo.fs"), ("nim", "demo.nim"), ("tcl", "demo.tcl"),
])
def test_broken_grammar_propagates_instead_of_reading_as_an_empty_file(lang, fname, monkeypatch):
    def _boom(name):
        raise RuntimeError(f"grammar {name} unavailable")

    monkeypatch.setattr(extractor, "get_parser", _boom)
    with pytest.raises(RuntimeError, match="unavailable"):
        parse_file("program x; begin end.\n", fname, lang)
