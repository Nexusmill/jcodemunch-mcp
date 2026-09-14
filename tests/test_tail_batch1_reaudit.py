"""Tail batch 1 of the 2026-09-11 re-audit: three MEDIUMs in three files.

- progress.py: ``_heartbeat_interval`` parsed ``nan``/``inf`` from
  JCODEMUNCH_HEARTBEAT_SECONDS as valid floats - nan compares false against
  every elapsed time (a heartbeat on every tick), inf never elapses (the
  permanent silence the heartbeat exists to prevent). Non-finite → default.
- org/license.py: a license-server body with a non-string ``tier`` passed
  ``_parse``'s only check (``valid`` is a bool) and crashed ``check_gate``
  at ``.lower()`` - the gate must fail closed, not raise. Non-string
  tier/error are dropped at parse; the consumer is defensive too.
- parser/hierarchy.py: a parent chain that looped (a symbol its own
  ancestor, or two symbols naming each other) attached every node in the
  loop under another and reached no root, so the loop vanished from the
  outline. A cyclic link is broken at the node that closes it.
"""

from __future__ import annotations

import pytest

from jcodemunch_mcp import progress
from jcodemunch_mcp.org import license as license_mod
from jcodemunch_mcp.parser.hierarchy import build_symbol_tree, flatten_tree
from jcodemunch_mcp.parser.symbols import Symbol


# ── progress.py ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw", ["nan", "inf", "-inf", "NaN", "Infinity"])
def test_a_non_finite_heartbeat_interval_falls_back_to_the_default(monkeypatch, raw):
    monkeypatch.setenv("JCODEMUNCH_HEARTBEAT_SECONDS", raw)
    assert progress._heartbeat_interval() == progress.HEARTBEAT_INTERVAL_S


def test_control_heartbeat_interval_parsing_is_otherwise_unchanged(monkeypatch):
    monkeypatch.setenv("JCODEMUNCH_HEARTBEAT_SECONDS", "2.5")
    assert progress._heartbeat_interval() == 2.5
    monkeypatch.setenv("JCODEMUNCH_HEARTBEAT_SECONDS", "0")
    assert progress._heartbeat_interval() == 0.0  # the documented explicit off switch
    monkeypatch.setenv("JCODEMUNCH_HEARTBEAT_SECONDS", "banana")
    assert progress._heartbeat_interval() == progress.HEARTBEAT_INTERVAL_S
    monkeypatch.delenv("JCODEMUNCH_HEARTBEAT_SECONDS", raising=False)
    assert progress._heartbeat_interval() == progress.HEARTBEAT_INTERVAL_S


# ── org/license.py ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("tier", [5, 1.5, True, ["org"], {"name": "org"}])
def test_a_non_string_tier_from_the_server_does_not_crash_the_gate(tmp_path, monkeypatch, tier):
    monkeypatch.setattr(license_mod, "_check_server", lambda key: {"valid": True, "tier": tier, "error": None})
    monkeypatch.setattr(license_mod, "_license_key", lambda: "probe-fixture-not-a-real-key")
    gate = license_mod.check_gate(storage_path=str(tmp_path))
    assert isinstance(gate, dict) and "allowed" in gate
    assert gate["mode"] != "licensed"  # a tier we cannot read is not an org tier


def test_a_non_string_error_from_the_server_is_dropped_too(tmp_path, monkeypatch):
    monkeypatch.setattr(license_mod, "_check_server", lambda key: {"valid": False, "tier": None, "error": 404})
    monkeypatch.setattr(license_mod, "_license_key", lambda: "probe-fixture-not-a-real-key")
    gate = license_mod.check_gate(storage_path=str(tmp_path))
    # a rejected key inside the evaluation window is `grace`, not `licensed` -
    # the point is that a numeric error no longer crashes _key_status
    assert isinstance(gate, dict) and gate["mode"] != "licensed" and gate["tier"] is None


def test_control_a_string_org_tier_still_licenses(tmp_path, monkeypatch):
    monkeypatch.setattr(license_mod, "_check_server", lambda key: {"valid": True, "tier": next(iter(license_mod.ORG_TIERS)), "error": None})
    monkeypatch.setattr(license_mod, "_license_key", lambda: "probe-fixture-not-a-real-key")
    gate = license_mod.check_gate(storage_path=str(tmp_path))
    assert gate["allowed"] is True and gate["mode"] == "licensed"


# ── parser/hierarchy.py ─────────────────────────────────────────────────────

def _sym(sid, parent=None):
    name = sid.split("::")[-1].split("#")[0]
    return Symbol(id=sid, file="m.py", name=name, qualified_name=name, kind="class",
                  language="python", signature=f"class {name}", parent=parent, line=1, end_line=2)


def test_a_two_node_parent_cycle_surfaces_as_roots_instead_of_vanishing():
    a, b = _sym("m.py::A#class", parent="m.py::B#class"), _sym("m.py::B#class", parent="m.py::A#class")
    roots = build_symbol_tree([a, b])
    flat = {s.id for s, _ in flatten_tree(roots)}
    assert flat == {"m.py::A#class", "m.py::B#class"}


def test_a_self_parented_symbol_is_a_root():
    s = _sym("m.py::S#class", parent="m.py::S#class")
    roots = build_symbol_tree([s])
    assert [n.symbol.id for n in roots] == ["m.py::S#class"] and roots[0].children == []


def test_control_a_plain_hierarchy_is_unchanged():
    c, m = _sym("m.py::C#class"), _sym("m.py::C.m#method", parent="m.py::C#class")
    roots = build_symbol_tree([c, m])
    assert [n.symbol.id for n in roots] == ["m.py::C#class"]
    assert [(s.id, d) for s, d in flatten_tree(roots)] == [("m.py::C#class", 0), ("m.py::C.m#method", 1)]
