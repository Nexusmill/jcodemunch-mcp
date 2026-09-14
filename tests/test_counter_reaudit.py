"""counter: the exec/mutation tripwire must catch an inflected verb, not
only the bare one.

From the 2026-09-11 re-audit: ``_FORBIDDEN_VERB_RE`` required a separator or
end-of-string right after the verb, so ``execute_python_code``,
``evaluate_expression`` and ``delete_files_batch`` passed ``forbidden_reason``
and ``order_gate`` as ALLOWED - a suffix glued onto a blocklisted verb walked
straight through the charter checkpoint.
"""

from __future__ import annotations

import asyncio

import pytest

from jcodemunch_mcp import counter


@pytest.mark.parametrize("name", [
    "execute_python_code", "evaluate_expression", "delete_files_batch", "write_files",
    "executor_status", "shells_list", "patched_view",
    # the shapes the old rule already caught
    "delete_file", "chmod_dir", "spawn_worker", "run_command_now", "rm", "exec",
])
def test_an_inflected_or_suffixed_verb_is_refused(name):
    assert counter.forbidden_reason(name) is not None
    assert counter.order_gate(name, {name}, allow_state_change=True) is not None


@pytest.mark.parametrize("name", [
    "subshell_helper", "format_result", "evaluation_report", "remove_index", "mvp_tool",
    "dispatch_order", "patchwork", "shellfish_index", "execution_plan", "get_symbol", "search_symbols",
])
def test_a_verb_embedded_in_another_word_is_not_a_verb(name):
    assert counter.forbidden_reason(name) is None


def test_no_live_catalog_tool_trips_the_wire(monkeypatch):
    monkeypatch.setenv("JCODEMUNCH_TOOL_SURFACE", "full")
    from jcodemunch_mcp import server

    server._RAW_CATALOG = None
    asyncio.run(server.list_tools())
    names = [t.name for t in (server._RAW_CATALOG or [])]
    assert len(names) > 50, "precondition: the full catalog loaded"
    assert [n for n in names if counter.forbidden_reason(n)] == []
    server._RAW_CATALOG = None


def test_catalog_entry_does_not_alias_the_shared_example():
    # hardening, mirrors example_for(): a menu row that aliases the module
    # global would let any in-place edit of a returned row leak to every
    # later caller in the long-running server.
    name = next(iter(counter.EXAMPLES))
    row = counter.catalog_entry(name, "desc", {"properties": {}})
    try:
        row["example"]["__probe__"] = 1
        assert "__probe__" not in counter.EXAMPLES[name]
    finally:
        counter.EXAMPLES[name].pop("__probe__", None)  # never leave the global dirty on RED
