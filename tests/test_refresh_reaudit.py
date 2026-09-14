"""tools/refresh.py, 2026-09-11 re-audit fresh pass (the sub-agent's review was PARTIAL):

- two overlapping ``run()``s for the same repo shared one cursor file with no mutual exclusion:
  duplicate work at best; at worst the slower writer's state dropped the faster one's recorded
  batch ``errors`` and a later ``_finish`` stamped ``parser_generation`` over a campaign that
  had missed a batch - the exact claim the module's own contract forbids. One slice at a time
  per repo now, through a lock file beside the cursor (stale locks are broken by age).
- ``batch_size <= 0`` produced an empty batch, a silent no-op slice labelled ``stopped_because:
  "complete"``; it is refused up front like the other budgets.
- (gate round 1) the heartbeat ran only between batches, so one long batch could go silent past
  budget + grace and have its LIVE lock broken, and release/touch had no ownership check. The lock
  carries a token; a thread heartbeats during batches; touch and release act only on our own lock;
  losing the lock stops the slice WITHOUT writing the cursor.
"""

from __future__ import annotations

import json
import os
import time

import pytest

from jcodemunch_mcp.tools import refresh
from jcodemunch_mcp.tools.index_folder import index_folder


@pytest.fixture
def indexed(tmp_path):
    src = tmp_path / "repo"
    src.mkdir()
    for i in range(3):
        (src / f"m{i}.py").write_text(f"def f{i}():\n    return {i}\n", encoding="utf-8")
    storage = str(tmp_path / "idx")
    res = index_folder(path=str(src), use_ai_summaries=False, storage_path=storage)
    assert res.get("success"), res
    owner, name = res["repo"].split("/", 1)
    return str(src), storage, owner, name


def test_a_second_run_is_refused_while_a_slice_holds_the_lock(indexed):
    src, storage, owner, name = indexed
    lock = refresh._lock_path(storage, owner, name)
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(json.dumps({"pid": 4242, "started_at": refresh._now(), "max_seconds": 300}), encoding="utf-8")
    out = refresh.run(path=src, storage_path=storage, max_files=10, max_seconds=60)
    assert out["success"] is False and "another refresh run" in out["error"].lower(), out
    assert out["lock"]["pid"] == 4242
    assert lock.exists()  # a live lock is never broken
    assert refresh._read_state(refresh._state_path(storage, owner, name)) is None  # no campaign was started under it


def test_a_stale_lock_is_broken_and_the_slice_runs(indexed):
    src, storage, owner, name = indexed
    lock = refresh._lock_path(storage, owner, name)
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(json.dumps({"pid": 4242, "started_at": "2020-01-01T00:00:00+00:00", "max_seconds": 1}), encoding="utf-8")
    old = time.time() - 3600
    os.utime(lock, (old, old))
    out = refresh.run(path=src, storage_path=storage, max_files=10, max_seconds=60)
    assert out["success"] is True and out["complete"] is True, out
    assert not lock.exists()


def test_control_the_lock_is_released_after_a_slice_and_after_a_refusal(indexed):
    src, storage, owner, name = indexed
    lock = refresh._lock_path(storage, owner, name)
    out = refresh.run(path=src, storage_path=storage, max_files=1, max_seconds=60, batch_size=1)
    assert out["success"] is True and out["files_this_run"] == 1, out
    assert not lock.exists()
    out = refresh.run(path=src, storage_path=storage, max_files=0)
    assert out["success"] is False and not lock.exists()


def test_the_lock_is_touched_at_every_batch_so_its_age_measures_silence(indexed, monkeypatch):
    src, storage, owner, name = indexed
    touched = []
    real = refresh._touch_lock
    monkeypatch.setattr(refresh, "_touch_lock", lambda p, t: (touched.append(os.path.getmtime(p)), real(p, t))[1])
    out = refresh.run(path=src, storage_path=storage, max_files=3, max_seconds=60, batch_size=1)
    assert out["success"] is True and out["files_this_run"] == 3, out
    assert len(touched) >= 3  # one heartbeat per batch at least


def test_a_long_batch_keeps_the_lock_alive_from_the_heartbeat_thread(indexed, monkeypatch):
    import jcodemunch_mcp.tools.index_folder as if_mod
    src, storage, owner, name = indexed
    monkeypatch.setattr(refresh, "LOCK_HEARTBEAT_SECONDS", 0.05)
    touches = []
    real = refresh._touch_lock
    monkeypatch.setattr(refresh, "_touch_lock", lambda p, t: (touches.append(time.time()), real(p, t))[1])
    monkeypatch.setattr(if_mod, "index_folder", lambda **kw: (time.sleep(0.6), {"success": True})[1])
    out = refresh.run(path=src, storage_path=storage, max_files=1, max_seconds=60, batch_size=1)
    assert out["success"] is True and out["files_this_run"] == 1, out
    # one touch from the loop plus the thread's touches DURING the 0.6 s batch
    assert len(touches) >= 5, touches


def test_losing_the_lock_mid_run_stops_the_slice_without_saving_the_cursor(indexed, monkeypatch):
    import jcodemunch_mcp.tools.index_folder as if_mod
    src, storage, owner, name = indexed
    lock = refresh._lock_path(storage, owner, name)
    foreign = json.dumps({"pid": 4242, "started_at": refresh._now(), "max_seconds": 300, "token": "someone-else"})

    def broken_and_retaken(**kw):  # another run judged our lock abandoned and took it during this batch
        lock.write_text(foreign, encoding="utf-8")
        return {"success": True}

    monkeypatch.setattr(if_mod, "index_folder", broken_and_retaken)
    out = refresh.run(path=src, storage_path=storage, max_files=3, max_seconds=60, batch_size=1)
    assert out["success"] is False and out["stopped_because"] == "lock_lost", out
    assert "lock" in out["error"].lower()
    state = refresh._read_state(refresh._state_path(storage, owner, name))
    assert state is not None and state["cursor"] == 0 and state["slices"] == 0  # the cursor was not saved
    assert lock.read_text(encoding="utf-8") == foreign  # and the successor's lock was not deleted


def test_a_lock_whose_holder_is_still_batching_is_not_stale_by_age(indexed):
    src, storage, owner, name = indexed
    lock = refresh._lock_path(storage, owner, name)
    lock.parent.mkdir(parents=True, exist_ok=True)
    # started long ago with a tiny budget - but touched just now, i.e. still alive
    lock.write_text(json.dumps({"pid": 4242, "started_at": "2020-01-01T00:00:00+00:00", "max_seconds": 1}), encoding="utf-8")
    assert refresh._lock_is_stale(lock) is False
    out = refresh.run(path=src, storage_path=storage, max_files=10, max_seconds=60)
    assert out["success"] is False and lock.exists()


def test_a_non_positive_batch_size_is_refused_up_front(indexed):
    src, storage, owner, name = indexed
    out = refresh.run(path=src, storage_path=storage, batch_size=0)
    assert out["success"] is False and "batch_size" in out["error"], out
    assert refresh._read_state(refresh._state_path(storage, owner, name)) is None
