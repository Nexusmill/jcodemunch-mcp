"""server.py: the dispatcher's argument contract must not depend on which tools
happen to be visible, and the front door must not read consent from a string.

From the 2026-09-11 re-audit of server.py: ``_TOOL_SCHEMAS`` was built from
``list_tools()`` (the profile-filtered, front-door-hidden catalog), so ``order``
/ ``route`` never got schema coercion (``bool("false")`` is True -> a
state-changing action ran on an explicit refusal) and a tool made visible by
``set_tool_tier`` kept running unvalidated for the rest of the process; any
call could point telemetry's mkdir/sqlite at a caller-named directory through
an undeclared ``storage_path``; ``suggest_corrections`` was published
readOnlyHint=True while ``apply_weights`` persists tuning.jsonc; and a
non-ASCII Authorization header crashed the bearer middleware with a TypeError
instead of a 401.
"""

from __future__ import annotations

import asyncio
import json
import os

import pytest

import jcodemunch_mcp.server as server


def _text(result) -> str:
    content = getattr(result, "content", result)
    return content[0].text if isinstance(content, list) and content else ""


@pytest.fixture(autouse=True)
def _isolated_server(tmp_path, monkeypatch):
    monkeypatch.setenv("CODE_INDEX_PATH", str(tmp_path))
    monkeypatch.setenv("JCODEMUNCH_TOOL_SURFACE", "full")
    monkeypatch.delenv("JCODEMUNCH_TOOL_TIER", raising=False)
    monkeypatch.delenv("JCODEMUNCH_TOOL_PROFILE", raising=False)
    server._RAW_CATALOG = None
    server._DECLARED_ARG_KEYS = None
    server._TOOL_SCHEMAS = None
    server._reset_session_tiers()
    yield
    server._RAW_CATALOG = None
    server._DECLARED_ARG_KEYS = None
    server._TOOL_SCHEMAS = None
    server._reset_session_tiers()


@pytest.fixture
def dispatched(monkeypatch):
    calls: list[tuple[str, dict]] = []

    async def fake_call_tool(name, arguments):
        calls.append((name, arguments))
        return [server.TextContent(type="text", text="{}")]

    monkeypatch.setattr(server, "call_tool", fake_call_tool)
    return calls


# ── front door: consent is a boolean, never a truthy string ───────────


def test_order_refuses_a_string_false_consent(dispatched):
    asyncio.run(server._call_tool_impl("order", {
        "action": "invalidate_cache",
        "args": {"repo": "definitely-not-a-real-repo"},
        "allow_state_change": "false",
    }))
    assert not any(name == "invalidate_cache" for name, _ in dispatched)


def test_order_still_dispatches_on_real_consent(dispatched):
    asyncio.run(server._call_tool_impl("order", {
        "action": "invalidate_cache",
        "args": {"repo": "definitely-not-a-real-repo"},
        "allow_state_change": True,
    }))
    assert any(name == "invalidate_cache" for name, _ in dispatched)


def test_route_does_not_execute_on_a_string_false(dispatched):
    # A repo plus a query-shaped task lets shape_execute_args build real args, so
    # the only thing standing between the recommendation and a dispatch is `execute`.
    args = {"task": "find the symbol named parse_file", "repo": "some/repo"}
    asyncio.run(server._call_tool_impl("route", {**args, "execute": True}))
    assert dispatched, "precondition: a real True executes the top recommendation"
    dispatched.clear()
    asyncio.run(server._call_tool_impl("route", {**args, "execute": "false"}))
    assert dispatched == []


# ── schemas cover every tool regardless of the visible tier ───────────


def test_schemas_cover_the_front_door_and_every_catalog_tool():
    schemas = asyncio.run(server._ensure_tool_schemas())
    assert {"order", "route", "get_extraction_candidates", "list_repos"} <= set(schemas)


def test_validation_survives_a_tier_widen(tmp_path):
    (tmp_path / "config.jsonc").write_text(json.dumps({"tool_profile": "core"}), encoding="utf-8")
    server.config_module.load_config(storage_path=str(tmp_path))
    assert server._effective_profile() == "core"
    asyncio.run(server._call_tool_impl("list_repos", {}))  # first call: schema cache built under 'core'

    widened = asyncio.run(server._call_tool_impl("set_tool_tier", {"tier": "full"}))
    assert json.loads(_text(widened))["ok"] is True
    assert server._effective_profile() == "full"

    bad = asyncio.run(server._call_tool_impl(
        "get_extraction_candidates", {"repo": "some/repo", "min_complexity": "not-an-integer"},
    ))
    assert "Input validation error" in _text(bad)


# ── telemetry stays under CODE_INDEX_PATH unless the tool declares storage_path ──


def test_undeclared_storage_path_cannot_redirect_telemetry(tmp_path, monkeypatch):
    monkeypatch.setenv("JCODEMUNCH_PERF_TELEMETRY", "true")
    server.config_module._GLOBAL_CONFIG["perf_telemetry_enabled"] = True
    target = tmp_path / "elsewhere" / "caller_named"
    assert not target.exists()
    asyncio.run(server._call_tool_impl("definitely-unknown-tool-xyz", {"storage_path": str(target)}))
    asyncio.run(server._call_tool_impl("list_repos", {"storage_path": str(target)}))
    assert not target.exists(), "telemetry was written to a caller-named directory"


# ── annotations: a tool that can write is not readOnlyHint=True ───────


def test_suggest_corrections_is_not_annotated_read_only():
    tools = asyncio.run(server.list_tools())
    tool = next(t for t in tools if t.name == "suggest_corrections")
    assert getattr(tool.annotations, "readOnlyHint", None) is False


# ── bearer middleware: a bad header is a 401, never a crash ───────────


class _Headers(dict):
    def get(self, key, default=None):
        return super().get(key.lower(), default)


class _Request:
    def __init__(self, auth):
        self.headers = _Headers({"authorization": auth})


def test_non_ascii_authorization_header_is_a_clean_401(monkeypatch):
    pytest.importorskip("starlette")
    monkeypatch.setenv("JCODEMUNCH_HTTP_TOKEN", "s3cr3t-token")
    middleware = server._make_auth_middleware()
    instance = middleware.cls(app=None)

    async def never(request):
        raise AssertionError("call_next must not run for an invalid header")

    resp = asyncio.run(instance.dispatch(_Request("Bearer étok"), never))
    assert resp.status_code == 401


def test_valid_bearer_token_passes(monkeypatch):
    pytest.importorskip("starlette")
    monkeypatch.setenv("JCODEMUNCH_HTTP_TOKEN", "s3cr3t-token")
    middleware = server._make_auth_middleware()
    instance = middleware.cls(app=None)

    async def ok(request):
        return "passed"

    assert asyncio.run(instance.dispatch(_Request("Bearer s3cr3t-token"), ok)) == "passed"
    assert asyncio.run(instance.dispatch(_Request("Bearer wrong"), ok)).status_code == 401
