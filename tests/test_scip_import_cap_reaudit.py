"""import-scip materialised an untrusted index with no size bound.

From the 2026-09-11 re-audit of evidence/scip.py and evidence/scip_ingest.py
(one root cause, one probe): ``parse_scip_file`` did ``read_bytes()`` and
then ``gzip.decompress()`` - both unbounded - and ``ingest_scip_file`` handed
the path straight to it; the only size-shaped knob, ``max_rows``, caps rows
written AFTER parsing. A ``.scip.gz`` a few KB on disk could force the
process to allocate an arbitrary decompressed blob (a gzip bomb), the same
class the runtime ingest endpoints already guard with
``runtime_ingest_max_body_bytes``.

The reader now caps the input on disk AND after decompression
(``scip_import_max_bytes`` / ``JCODEMUNCH_SCIP_IMPORT_MAX_BYTES``, default
256 MiB, 0 = no cap), decompressing through the same bounded gunzip the
runtime endpoints use, and the ingest orchestrator carries the knob through.
"""

from __future__ import annotations

import gzip
import tracemalloc

import pytest

from jcodemunch_mcp import config as c
from jcodemunch_mcp.evidence import scip as scip_mod
from jcodemunch_mcp.evidence import scip_ingest as ingest_mod
from jcodemunch_mcp.security import (
    DEFAULT_MAX_SCIP_IMPORT_BYTES,
    bounded_gunzip,
    get_max_scip_import_bytes,
)

_BOMB_DECOMPRESSED = 64 * 1024 * 1024  # gzips to ~64 KB


def _bomb(tmp_path):
    p = tmp_path / "bomb.scip.gz"
    p.write_bytes(gzip.compress(b"\x00" * _BOMB_DECOMPRESSED, compresslevel=6))
    assert p.stat().st_size < _BOMB_DECOMPRESSED // 100
    return p


def test_a_gzip_bomb_is_refused_without_being_materialised(tmp_path):
    p = _bomb(tmp_path)
    cap = 1024 * 1024
    tracemalloc.start()
    try:
        base = tracemalloc.get_traced_memory()[0]
        with pytest.raises(ValueError) as e:
            scip_mod.parse_scip_file(str(p), max_bytes=cap)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    msg = str(e.value)
    assert "size limit" in msg and "JCODEMUNCH_SCIP_IMPORT_MAX_BYTES" in msg, msg
    # the bounded gunzip holds at most cap + 1 output bytes; 64 MiB never existed
    assert peak - base < 4 * cap, (peak, base)


def test_an_oversized_file_is_refused_on_its_size_before_it_is_read(tmp_path):
    p = tmp_path / "big.scip"
    p.write_bytes(b"\x00" * 8192)
    with pytest.raises(ValueError) as e:
        scip_mod.parse_scip_file(str(p), max_bytes=4096)
    assert "8192" in str(e.value) and "4096" in str(e.value)


def test_the_ingest_orchestrator_carries_the_cap(tmp_path):
    p = _bomb(tmp_path)
    with pytest.raises(ValueError) as e:
        ingest_mod.ingest_scip_file(db_path=str(tmp_path / "x.db"), file_path=str(p), max_bytes=1024 * 1024)
    assert "size limit" in str(e.value)


def test_the_default_cap_comes_from_config(monkeypatch):
    assert get_max_scip_import_bytes() == DEFAULT_MAX_SCIP_IMPORT_BYTES == 256 * 1024 * 1024
    monkeypatch.setitem(c._GLOBAL_CONFIG, "scip_import_max_bytes", 4096)
    assert get_max_scip_import_bytes() == 4096
    assert get_max_scip_import_bytes(0) == 0  # explicit opt-out
    monkeypatch.setitem(c._GLOBAL_CONFIG, "scip_import_max_bytes", "lots")
    assert get_max_scip_import_bytes() == DEFAULT_MAX_SCIP_IMPORT_BYTES  # a typo never uncaps
    assert c.ENV_VAR_MAPPING["JCODEMUNCH_SCIP_IMPORT_MAX_BYTES"] == "scip_import_max_bytes"


def test_a_corrupt_gzip_is_a_value_error_like_any_other_non_scip_input(tmp_path):
    p = tmp_path / "broken.scip.gz"
    blob = gzip.compress(b"\x00" * 100000)  # a few hundred bytes: cut it in HALF, not at a fixed offset
    p.write_bytes(blob[: len(blob) // 2])
    with pytest.raises(ValueError) as e:
        scip_mod.parse_scip_file(str(p))
    assert "gzip" in str(e.value)  # the wrapper's message, not parse_scip_bytes's "not a SCIP index"


def test_control_a_real_gzipped_index_under_the_cap_still_parses(tmp_path):
    # metadata(1){ tool_info(2){ name(1)="t" } } - the smallest thing that is a SCIP index
    tool_info = b"\x0a\x01t"
    metadata = b"\x12" + bytes([len(tool_info)]) + tool_info
    index = b"\x0a" + bytes([len(metadata)]) + metadata
    p = tmp_path / "ok.scip.gz"
    p.write_bytes(gzip.compress(index))
    assert scip_mod.parse_scip_file(str(p)).tool_name == "t"
    assert scip_mod.parse_scip_file(str(p), max_bytes=0).tool_name == "t"  # uncapped still works


def test_control_the_runtime_endpoints_still_reach_the_shared_gunzip():
    from jcodemunch_mcp.runtime import http_routes
    assert http_routes._bounded_gunzip is bounded_gunzip
