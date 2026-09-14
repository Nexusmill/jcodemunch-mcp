"""The embedding matrix took its width from whichever row the SELECT yielded first.

From the 2026-09-11 re-audit of storage/embedding_matrix.py. ``_build``
derived ``dim`` from ``raw_rows[0]`` - the first row of an un-ordered scan -
and skipped every row of another width. A repository re-embedded with a
new model keeps the old model's rows (nothing deletes them: see the
embedding_store record of 2026-09-13), so a single leftover row landing
first excluded every current, correctly-sized row: the matrix was one
stale vector wide, and a current-model query scored nothing.

The width now comes from the store's persisted ``embed_dimension`` (the
model the repo was last embedded with - the width a query will have); the
first-row fallback remains for a store with no dimension recorded, and
mismatched rows stay inert (``tests/test_v1_108_223.py``).
"""

from __future__ import annotations

import sqlite3

import pytest

from jcodemunch_mcp.storage import embedding_matrix as em
from jcodemunch_mcp.storage.embedding_store import EmbeddingStore


@pytest.fixture
def store(tmp_path):
    db = tmp_path / "x.db"
    conn = sqlite3.connect(str(db))
    conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    conn.commit()
    conn.close()
    em.invalidate()
    yield db, EmbeddingStore(str(db))
    em.invalidate()


_CURRENT = {
    "m.py::one#function": [1.0, 0.0, 0.0, 0.0],
    "m.py::two#function": [0.0, 1.0, 0.0, 0.0],
    "m.py::three#function": [0.0, 0.0, 1.0, 0.0],
}


def test_the_width_follows_the_persisted_dimension_not_the_first_row(store):
    db, es = store
    es.set_dimension(4, "model-B")
    es.set_many({"a.py::legacy#function": [1.0, 0.0, 0.0], **_CURRENT})  # the 3-wide leftover sorts first
    mat = em.get_matrix(str(db))
    assert mat is not None
    assert mat.dim == 4 and len(mat) == 3 and mat.skipped_dim_mismatch == 1
    scores = mat.score_all([1.0, 0.0, 0.0, 0.0])
    assert scores["m.py::one#function"] > 0.99
    assert "a.py::legacy#function" not in scores or scores["a.py::legacy#function"] == 0.0


def test_control_a_store_with_no_dimension_recorded_still_uses_the_first_row(store):
    db, es = store
    es.set_many({"m.py::one#function": [1.0, 0.0, 0.0, 0.0], "m.py::two#function": [0.0, 1.0, 0.0, 0.0]})
    assert es.get_dimension() is None
    mat = em.get_matrix(str(db))
    assert mat is not None and mat.dim == 4 and len(mat) == 2


def test_control_mismatched_rows_stay_inert_not_fatal(store):
    db, es = store
    es.set_dimension(4, "model-B")
    es.set_many({**_CURRENT, "z.py::stale#function": [0.5, 0.5]})
    mat = em.get_matrix(str(db))
    assert mat is not None and len(mat) == 3 and mat.skipped_dim_mismatch == 1
