"""parse_cache: an unusable cache directory crashed the parse instead of degrading.

From the 2026-09-11 re-audit of parser/parse_cache.py. The module's own
contract is that the shared cache "can never produce wrong symbols, only a
slower miss", and both cache paths caught ``sqlite3.Error`` to honour it -
but ``_connect`` also runs ``mkdir(parents=True)``, and a cache directory
that cannot be created (a file sitting at the path, a component that is a
file, a permission denial) raises ``OSError``, which neither path caught:
``cached_parse_file`` raised out of the indexer for a cache that is meant to
be best-effort. Both paths now treat ``OSError`` like a cache failure.
"""

from __future__ import annotations

import sqlite3

import pytest

from jcodemunch_mcp.parser.parse_cache import cached_parse_file

SRC = "def alpha():\n    return 1\n\n\nclass Beta:\n    def gamma(self):\n        return 2\n"


def _names(symbols):
    return sorted(s.name for s in symbols)


@pytest.mark.parametrize("shape", ["file_at_the_dir", "file_in_the_middle"])
def test_an_unusable_cache_dir_degrades_to_a_live_parse(tmp_path, monkeypatch, shape):
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")
    d = blocker if shape == "file_at_the_dir" else blocker / "deeper" / "cache"
    monkeypatch.setenv("JCODEMUNCH_PARSE_CACHE", str(d))
    symbols = cached_parse_file(SRC, "mod.py", "python")  # used to raise FileExistsError / NotADirectoryError
    assert _names(symbols) == ["Beta", "alpha", "gamma"]
    assert blocker.read_text(encoding="utf-8") == "not a directory"  # nothing was clobbered


def test_a_usable_cache_dir_still_caches(tmp_path, monkeypatch):
    d = tmp_path / "shared"
    monkeypatch.setenv("JCODEMUNCH_PARSE_CACHE", str(d))
    first = cached_parse_file(SRC, "mod.py", "python")
    second = cached_parse_file(SRC, "mod.py", "python")
    assert _names(first) == _names(second) == ["Beta", "alpha", "gamma"]
    conn = sqlite3.connect(str(d / "parse_cache.db"))
    try:
        assert conn.execute("SELECT COUNT(*) FROM parse_cache").fetchone()[0] == 1
    finally:
        conn.close()


def test_control_unset_is_a_pass_through(tmp_path, monkeypatch):
    monkeypatch.delenv("JCODEMUNCH_PARSE_CACHE", raising=False)
    assert _names(cached_parse_file(SRC, "mod.py", "python")) == ["Beta", "alpha", "gamma"]
    assert not list(tmp_path.iterdir())
