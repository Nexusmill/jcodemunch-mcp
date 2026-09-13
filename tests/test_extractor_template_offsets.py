"""Regex-based template extractors (Blade, AL, EJS, Razor, Astro) must store
real BYTE offsets and correct lines when non-ASCII text precedes a symbol.

From the 2026-09-11 re-audit of parser/extractor.py: these five run their
regexes over the decoded str and stored ``m.start()`` (a character index) as
``byte_offset``, feeding it to a byte-indexed line table -- so any multi-byte
character earlier in the file shifted the offset (``get_symbol_content`` then
sliced the wrong bytes) and could move the line. Same class as #414, which
fixed only the tree-sitter extractors. Found while fixing: Razor's
``<script src>`` symbol was anchored at ``<script`` instead of at its
attributes (off by seven bytes even in pure ASCII).
"""

from __future__ import annotations

import pytest

from jcodemunch_mcp.parser.extractor import parse_file

PAD = "ä" * 100  # 100 chars, 200 bytes


@pytest.fixture(autouse=True)
def _all_languages(monkeypatch):
    import jcodemunch_mcp.config as cfg
    monkeypatch.setattr(cfg, "is_language_enabled", lambda *a, **k: True)


def _one(syms, name):
    found = [s for s in syms if s.name == name]
    assert len(found) == 1, f"{name}: {[s.name for s in syms]}"
    return found[0]


def _check(src: str, fname: str, lang: str, name: str, anchor: bytes, line: int):
    b = src.encode("utf-8")
    sym = _one(parse_file(src, fname, lang, source_bytes=b), name)
    assert sym.byte_offset == b.index(anchor), f"byte_offset={sym.byte_offset} expected={b.index(anchor)}"
    assert b[sym.byte_offset:sym.byte_offset + sym.byte_length].startswith(anchor[:8])
    assert sym.line == line
    return sym


def test_blade_offsets_after_non_ascii():
    _check("{{-- " + PAD + " --}}\n@section('content')\n<p>hi</p>\n@endsection\n",
           "demo.blade.php", "blade", "content", b"@section('content')", 2)


def test_al_object_and_procedure_offsets_after_non_ascii():
    src = "// " + PAD + "\ncodeunit 50100 Demo\n{\n    procedure Run()\n    begin\n    end;\n}\n"
    _check(src, "Demo.al", "al", "Demo", b"codeunit 50100 Demo", 2)
    _check(src, "Demo.al", "al", "Run", b"procedure Run()", 4)


def test_al_var_section_offsets_after_non_ascii():
    # Pass 14 (variables) reads the line table directly; it must store a byte offset.
    src = (
        "// " + PAD + "\n"
        "codeunit 50100 Demo\n{\n"
        "    var\n"
        "        Counter: Integer;\n"
        "    procedure Run()\n    begin\n    end;\n}\n"
    )
    b = src.encode("utf-8")
    sym = _one(parse_file(src, "Demo.al", "al", source_bytes=b), "Counter")
    line_start = b.index(b"        Counter: Integer;")
    assert sym.byte_offset == line_start, f"byte_offset={sym.byte_offset} expected={line_start}"
    assert sym.line == 5
    assert sym.qualified_name == "Demo.Counter"


def test_ejs_function_and_include_offsets_after_non_ascii():
    src = "<!-- " + PAD + " -->\n<% function greet(name) { return name; } %>\n<%- include('partials/head') %>\n"
    _check(src, "demo.ejs", "ejs", "greet", b"function greet", 2)
    b = src.encode("utf-8")
    syms = parse_file(src, "demo.ejs", "ejs", source_bytes=b)
    inc = [s for s in syms if "head" in s.name or "head" in s.qualified_name]
    assert inc, [s.name for s in syms]
    assert b[inc[0].byte_offset:].startswith(b"<%- include") or b[inc[0].byte_offset:].startswith(b"include")


def test_razor_id_style_page_inject_offsets_after_non_ascii():
    src = (
        "@page \"/route\"\n"
        "@inject IFoo Foo\n"
        "<!-- " + PAD + " -->\n"
        "<div id=\"main\"></div>\n"
        "<style>.a{}</style>\n"
    )
    _check(src, "Index.cshtml", "razor", "main", b'id="main"', 4)
    _check(src, "Index.cshtml", "razor", "style_1", b"<style>", 5)
    _check(src, "Index.cshtml", "razor", "/route", b'@page "/route"', 1)
    _check(src, "Index.cshtml", "razor", "Foo", b"@inject IFoo Foo", 2)


def test_razor_script_src_is_anchored_at_its_attribute():
    src = "<!-- " + PAD + " -->\n<script src=\"app.js\"></script>\n"
    _check(src, "Index.cshtml", "razor", "app.js", b'src="app.js"', 2)


def test_razor_inline_script_and_code_block_symbols_address_the_file():
    src = (
        "<!-- " + PAD + " -->\n"
        "<script>\nfunction hello() { return 1; }\n</script>\n"
        "@functions {\n    public int Twice(int x) { return x * 2; }\n}\n"
    )
    b = src.encode("utf-8")
    syms = parse_file(src, "Index.cshtml", "razor", source_bytes=b)
    hello = _one(syms, "hello")
    assert b[hello.byte_offset:].startswith(b"function hello")
    assert hello.line == 3
    twice = _one(syms, "Twice")
    assert b[twice.byte_offset:].startswith(b"public int Twice")
    assert twice.line == 6


def test_astro_id_script_style_offsets_after_non_ascii():
    src = (
        "---\nconst title = \"" + PAD + "\";\n---\n"
        "<!-- " + PAD + " -->\n"
        "<div id=\"hero\"></div>\n"
        "<script>\nfunction boot() { return 1; }\n</script>\n"
        "<style>.x{}</style>\n"
    )
    b = src.encode("utf-8")
    syms = parse_file(src, "Hero.astro", "astro", source_bytes=b)
    hero = _one(syms, "hero")
    assert hero.byte_offset == b.index(b'id="hero"') and hero.line == 5
    boot = _one(syms, "boot")
    assert b[boot.byte_offset:].startswith(b"function boot") and boot.line == 7
    title = _one(syms, "title")
    assert b[title.byte_offset:].startswith(b"const title") and title.line == 2
    style = [s for s in syms if s.name.startswith("style:")]
    assert style and b[style[0].byte_offset:].startswith(b"<style>")


def test_astro_bom_is_accounted_for():
    src = "﻿<!-- " + PAD + " -->\n<div id=\"hero\"></div>\n"
    b = src.encode("utf-8")
    hero = _one(parse_file(src, "Hero.astro", "astro", source_bytes=b), "hero")
    assert hero.byte_offset == b.index(b'id="hero"')
    assert hero.line == 2


def test_ascii_files_are_unchanged():
    # No multi-byte characters: byte offsets equal character offsets, as before.
    _check("@section('content')\n@endsection\n", "demo.blade.php", "blade", "content", b"@section('content')", 1)
    _check("<div id=\"main\"></div>\n", "Index.cshtml", "razor", "main", b'id="main"', 1)
