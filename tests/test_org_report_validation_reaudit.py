"""POST /org/report accepted Infinity, NaN and negative numbers into the org rollup.

From the 2026-09-11 re-audit of org/http_routes.py. The handler coerced
``tokens_saved``/``usd``/``calls`` with ``int()``/``float()`` and nothing else:
Python's ``json`` accepts ``Infinity`` and ``NaN`` literals, so one seat
holding the shared ingest token could post ``usd: Infinity`` (HTTP 200) and
every other seat's numbers on the org dashboard read ``inf`` from then on;
negative values subtracted from the aggregate the same way. ``date`` was an
arbitrary string keyed into the table.

The store now validates every report it records (finite, non-negative, not a
bool, an ISO calendar date) so both the HTTP route and the seat's own local
report path share one rule; the route turns the store's ValueError into 400
as it already did.
"""

from __future__ import annotations

import json
import math

import pytest

starlette = pytest.importorskip("starlette")
from starlette.applications import Starlette  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

import jcodemunch_mcp.config as cfg  # noqa: E402
from jcodemunch_mcp.org.http_routes import make_org_routes  # noqa: E402
from jcodemunch_mcp.org.store import org_rollup, record_seat_report  # noqa: E402


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("CODE_INDEX_PATH", str(tmp_path))
    monkeypatch.setenv("JCODEMUNCH_HTTP_TOKEN", "test-token")
    monkeypatch.setitem(cfg._GLOBAL_CONFIG, "org_ingest_enabled", True)
    return TestClient(Starlette(routes=make_org_routes()))


def _post(client, **fields):
    body = {"org_id": "acme", "seat_id": "s1", "tokens_saved": 10, "usd": 0.5, "calls": 2}
    body.update(fields)
    # raw bytes, not httpx's json= (whose encoder refuses inf/nan): Python's
    # json.dumps emits the Infinity/NaN literals the server's json.loads accepts
    return client.post("/org/report", content=json.dumps(body).encode("utf-8"),
                       headers={"Content-Type": "application/json"})


@pytest.mark.parametrize("field,value", [
    ("usd", float("inf")), ("usd", float("nan")), ("usd", -1.0),
    ("tokens_saved", -5), ("calls", -1), ("tokens_saved", float("inf")),
])
def test_a_non_finite_or_negative_value_is_refused_and_never_recorded(client, tmp_path, field, value):
    _post(client, seat_id="honest", usd=7.5)
    r = _post(client, seat_id="attacker", **{field: value})
    assert r.status_code == 400, r.text
    roll = org_rollup("acme", storage_path=str(tmp_path))
    assert roll["totals"]["seat_count"] == 1
    assert math.isfinite(roll["totals"]["usd"]) and roll["totals"]["usd"] == 7.5


def test_a_boolean_is_not_a_count(client, tmp_path):
    assert _post(client, tokens_saved=True).status_code == 400
    assert _post(client, calls=False).status_code == 400
    assert org_rollup("acme", storage_path=str(tmp_path))["totals"]["seat_count"] == 0


@pytest.mark.parametrize("date", ["yesterday", "2026-13-40", "2026/09/13", "20260913", ""])
def test_a_date_must_be_a_calendar_day(client, tmp_path, date):
    r = _post(client, date=date)
    if date == "":
        assert r.status_code == 200  # empty = "today", the documented default
    else:
        assert r.status_code == 400, (date, r.text)


def test_the_store_enforces_the_same_rule_for_the_local_report_path(tmp_path):
    with pytest.raises(ValueError):
        record_seat_report("acme", "s1", 1, float("inf"), 1, storage_path=str(tmp_path))
    with pytest.raises(ValueError):
        record_seat_report("acme", "s1", -1, 0.0, 1, storage_path=str(tmp_path))
    with pytest.raises(ValueError):
        record_seat_report("acme", "s1", 1, 0.0, 1, date="not-a-date", storage_path=str(tmp_path))
    assert org_rollup("acme", storage_path=str(tmp_path))["totals"]["seat_count"] == 0


def test_control_an_honest_report_still_records_and_rolls_up(client, tmp_path):
    r = _post(client, seat_id="remote", tokens_saved=900000, usd=13.5, calls=300, date="2026-09-13")
    assert r.status_code == 200, r.text
    roll = org_rollup("acme", storage_path=str(tmp_path))
    assert roll["totals"]["seat_count"] == 1 and roll["seats"][0]["tokens_saved"] == 900000
    assert _post(client, seat_id="zero", tokens_saved=0, usd=0, calls=0).status_code == 200
