"""embedding_store: delete_many must survive the SQLite bound-parameter limit,
the way get_many in the same file already does.

From the 2026-09-11 re-audit: ``delete_many`` built one ``IN (...)`` with every
id as a bound parameter and raised ``sqlite3.OperationalError: too many SQL
variables`` past SQLITE_LIMIT_VARIABLE_NUMBER (32,766 here), while ``get_many``
chunks at 900 for exactly this reason.
"""

from __future__ import annotations

import sqlite3

import pytest

from jcodemunch_mcp.storage.embedding_store import EmbeddingStore


@pytest.fixture
def store(tmp_path):
    db = tmp_path / "x.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    conn.commit()
    conn.close()
    return EmbeddingStore(str(db))


def test_delete_many_past_the_variable_limit(store):
    limit = sqlite3.connect(":memory:").getlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER)
    n = limit + 1000
    store.set_many({f"s{i}": [1.0, 0.0] for i in range(n)})
    assert store.count() == n
    store.delete_many([f"s{i}" for i in range(n)])
    assert store.count() == 0


def test_delete_many_is_exact_and_tolerates_duplicates_and_blanks(store):
    store.set_many({"a": [1.0, 0.0], "b": [0.0, 1.0], "c": [1.0, 1.0]})
    store.delete_many(["a", "a", "", "zzz-not-there", "c"])
    assert store.count() == 1
    assert list(store.get_many(["b"]).keys()) == ["b"]
    store.delete_many([])
    store.delete_many(["", ""])
    assert store.count() == 1
