"""Tail batch 2 of the 2026-09-11 re-audit: four MEDIUMs in four files.

- parser/context/base.py: ``enrich_symbols`` replaced ``Symbol.ecosystem_context``
  with the providers' text, destroying the parser-set ``jinja-template`` /
  ``twig-template`` tag wherever any provider (git blame, present in nearly
  every repo) had something to say. Providers now add to it.
- storage/selective.py: ``_promoted`` was a check-then-act with no lock, so two
  threads that both saw ``_full is None`` both paid the full load and the
  documented "promotions never exceed 1" invariant broke. Double-checked lock.
- watch_all.py: ``asyncio.wait(FIRST_COMPLETED)`` returns for a task that
  FAILED too, so a crash in ``WatcherManager.run()`` looked like a clean stop
  and the daemon exited 0. The crash is re-raised after teardown.
- runtime/http_routes.py: a malformed ``X-JCM-Repo`` (a second ``/`` in the
  name) reached the store's sanitiser unguarded and escaped as an unhandled
  ValueError - the one validation failure that was not a JSON 400.
"""

from __future__ import annotations

import asyncio
import threading
import time

import pytest

from jcodemunch_mcp import watch_all as wa
from jcodemunch_mcp.parser.context.base import enrich_symbols
from jcodemunch_mcp.parser.symbols import Symbol
from jcodemunch_mcp.storage.selective import SelectiveIndexView


# ── parser/context/base.py ──────────────────────────────────────────────────

class _Ctx:
    def __init__(self, summary, keywords=()):
        self._summary, self._keywords = summary, list(keywords)

    def summary_context(self, max_properties=8):
        return self._summary

    def search_keywords(self):
        return list(self._keywords)


class _Provider:
    name = "git_blame"

    def get_file_context(self, file_path):
        return _Ctx("Properties: last_author (Someone)", ["someone"])


def _tsym():
    return Symbol(id="t.html::macro#function", file="t.html", name="macro", qualified_name="macro", kind="function",
                  language="jinja", signature="{% macro %}", ecosystem_context="jinja-template")


def test_a_provider_adds_to_the_parser_s_context_instead_of_replacing_it():
    sym = _tsym()
    enrich_symbols([sym], [_Provider()])
    assert sym.ecosystem_context.startswith("jinja-template")
    assert "git_blame: Properties: last_author (Someone)" in sym.ecosystem_context
    assert "someone" in sym.keywords


def test_control_a_symbol_without_parser_context_reads_as_before():
    sym = Symbol(id="a.py::f#function", file="a.py", name="f", qualified_name="f", kind="function",
                 language="python", signature="def f()")
    enrich_symbols([sym], [_Provider()])
    assert sym.ecosystem_context == "git_blame: Properties: last_author (Someone)"


# ── storage/selective.py ────────────────────────────────────────────────────

class _Partial:
    symbols = [{"id": "a.py::alpha#function"}]
    source_files = ["a.py"]

    def get_symbol(self, sid):
        return None

    def has_source_file(self, p):
        return False


class _Full:
    symbols = [{"id": "a.py::alpha#function"}, {"id": "b.py::beta#function"}]
    indexed_at = "gen-1"


def test_two_threads_racing_to_promote_pay_the_full_load_once():
    builds, started, release = [], threading.Event(), threading.Event()

    def slow_promote():
        started.set()
        release.wait(timeout=2)
        builds.append(1)
        return _Full()

    view = SelectiveIndexView(_Partial(), promote=slow_promote, fetch_symbol=lambda sid: None, generation="gen-1")
    t1 = threading.Thread(target=lambda: getattr(view, "symbols"))
    t2 = threading.Thread(target=lambda: getattr(view, "symbols"))
    t1.start(); started.wait(timeout=2); t2.start(); time.sleep(0.1); release.set()
    t1.join(timeout=3); t2.join(timeout=3)
    assert len(builds) == 1 and view.promotions == 1


def test_control_a_single_promotion_still_records_why_and_the_generation_move():
    view = SelectiveIndexView(_Partial(), promote=lambda: _Full(), fetch_symbol=lambda sid: None, generation="gen-0")
    assert len(view.symbols) == 2
    assert view.promotions == 1 and view.promoted_by == "symbols" and view.generation_moved is True
    assert len(view.symbols) == 2 and view.promotions == 1  # the second read is free


# ── watch_all.py ────────────────────────────────────────────────────────────

class _Manager:
    def __init__(self, **kw):
        self.folders = []

    async def add_folder(self, f):
        self.folders.append(f)

    async def remove_folder(self, f):
        self.folders.remove(f)

    def list_folders(self):
        return list(self.folders)

    def stop(self):
        pass

    async def run(self):
        await asyncio.sleep(0.01)
        raise RuntimeError("watchfiles backend crashed")


def test_a_manager_crash_propagates_out_of_watch_all(monkeypatch):
    monkeypatch.setattr(wa, "WatcherManager", _Manager)
    monkeypatch.setattr(wa, "discover_local_repos", lambda storage_path=None: [r"C:\fake\repo"])
    monkeypatch.setattr(wa, "_is_wsl", lambda: False)
    with pytest.raises(RuntimeError, match="watchfiles backend crashed"):
        asyncio.run(wa.watch_all(rediscover_interval_s=0.05, quiet=True))


def test_control_a_clean_stop_still_returns_normally(monkeypatch):
    class _Quiet(_Manager):
        async def run(self):
            await asyncio.sleep(3600)

    monkeypatch.setattr(wa, "WatcherManager", _Quiet)
    monkeypatch.setattr(wa, "discover_local_repos", lambda storage_path=None: [r"C:\fake\repo"])
    monkeypatch.setattr(wa, "_is_wsl", lambda: False)

    async def _run():
        # Ctrl+C reaches watch_all as a cancellation of the awaiting task; the
        # documented clean stop swallows it and returns normally
        task = asyncio.create_task(wa.watch_all(rediscover_interval_s=0.05, quiet=True))
        await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.wait_for(task, timeout=5)

    asyncio.run(_run())


# ── runtime/http_routes.py ──────────────────────────────────────────────────

def test_a_malformed_repo_header_is_a_json_400_not_an_unhandled_exception(monkeypatch, tmp_path):
    starlette = pytest.importorskip("starlette")
    from starlette.applications import Starlette
    from starlette.testclient import TestClient
    import jcodemunch_mcp.config as cfg
    from jcodemunch_mcp.runtime.http_routes import make_runtime_routes

    monkeypatch.setenv("CODE_INDEX_PATH", str(tmp_path))
    monkeypatch.setenv("JCODEMUNCH_HTTP_TOKEN", "test-token")
    monkeypatch.setitem(cfg._GLOBAL_CONFIG, "runtime_ingest_enabled", True)
    client = TestClient(Starlette(routes=make_runtime_routes()), raise_server_exceptions=False)
    for path in ("/runtime/otel", "/runtime/sql", "/runtime/stack"):
        r = client.post(path, content=b"{}", headers={"Content-Type": "application/json", "X-JCM-Repo": "owner/sub/thing"})
        assert r.status_code == 400, (path, r.status_code, r.text)
        assert "invalid repo identifier" in r.json()["error"]
