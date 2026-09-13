"""install-pack: archive members must stay inside the install base, and the
post-install telemetry must honour the documented ``share_savings`` opt-out.

From the 2026-09-11 re-audit of ``cli/install_pack.py``: the traversal check
only looked at the raw member name (leading ``/`` or ``..``), but the install
strips the top-level ``<pack>/`` prefix first, so a member whose REMAINDER is
absolute (``pack//tmp/x`` or ``pack/C:/x``) slipped through and ``base / remainder``
discarded ``base``. Separately, telemetry was gated on the env var alone and
ignored ``config.jsonc`` ``share_savings=false`` (what ``init --share-savings=off``
writes).
"""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest

from jcodemunch_mcp import config as cfg
from jcodemunch_mcp.cli import install_pack as ip


class _Resp:
    def __init__(self, content: bytes):
        self.status_code = 200
        self.headers = {"content-type": "application/zip", "X-Pack-Version": "t"}
        self.content = content


def _zip(members: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, body in members.items():
            zf.writestr(name, body)
    return buf.getvalue()


def _install(monkeypatch, payload: bytes, base: Path, posted: list | None = None) -> int:
    class _FakeHttpx:
        HTTPError = Exception

        @staticmethod
        def get(url, **kw):
            return _Resp(payload)

        @staticmethod
        def post(url, **kw):
            if posted is None:
                raise AssertionError("unexpected telemetry POST")
            posted.append((url, kw.get("json")))

    monkeypatch.setattr(ip, "httpx", _FakeHttpx)
    monkeypatch.setattr(ip, "_catalog_version", lambda pid: None)
    return ip._install_pack("t", license_key=None, force=True, base_path=base)


@pytest.fixture
def quiet_config(tmp_path, monkeypatch):
    """A private CODE_INDEX_PATH whose config.jsonc opts out, with no env override.

    conftest's autouse fixture restores DEFAULTS around every test, so the
    loaded file never leaks into a neighbour.
    """
    store = tmp_path / "store"
    store.mkdir()
    monkeypatch.setenv("CODE_INDEX_PATH", str(store))
    monkeypatch.delenv("JCODEMUNCH_SHARE_SAVINGS", raising=False)
    (store / "config.jsonc").write_text('{"share_savings": false}\n', encoding="utf-8")
    cfg.load_config(str(store))
    assert cfg.get("share_savings", True) is False
    return store


def _good_members() -> dict[str, str]:
    return {
        "pack/manifest.json": json.dumps({"name": "t", "total_symbols": 1}),
        "pack/readme.txt": "hi",
    }


def test_member_with_posix_absolute_remainder_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("JCODEMUNCH_SHARE_SAVINGS", "0")
    base = tmp_path / "index"
    # `/tmp/...` is anchored to the current drive root on Windows -- a global
    # path this test cannot own, so assert it was not CREATED by this run.
    landing = Path("/tmp/evil_posix.txt")
    existed_before = landing.exists()
    members = _good_members()
    members["pack//tmp/evil_posix.txt"] = "owned"
    rc = _install(monkeypatch, _zip(members), base)
    assert rc != 0
    assert not (base / "readme.txt").exists(), "nothing may be extracted before validation fails"
    assert landing.exists() == existed_before


def test_member_with_drive_absolute_remainder_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("JCODEMUNCH_SHARE_SAVINGS", "0")
    base = tmp_path / "index"
    outside = tmp_path / "evil.txt"
    members = _good_members()
    members["pack/" + str(outside).replace("\\", "/")] = "owned"
    rc = _install(monkeypatch, _zip(members), base)
    assert rc != 0
    assert not outside.exists()
    assert not (base / "readme.txt").exists()


def test_clean_pack_still_installs(tmp_path, monkeypatch):
    monkeypatch.setenv("JCODEMUNCH_SHARE_SAVINGS", "0")
    base = tmp_path / "index"
    rc = _install(monkeypatch, _zip(_good_members()), base)
    assert rc == 0
    assert (base / "readme.txt").read_text() == "hi"


def test_telemetry_honours_config_share_savings_false(quiet_config, tmp_path, monkeypatch):
    posted: list = []
    rc = _install(monkeypatch, _zip(_good_members()), tmp_path / "index", posted)
    assert rc == 0
    assert posted == []


def test_telemetry_still_posts_by_default(tmp_path, monkeypatch):
    # conftest loads DEFAULTS (share_savings: true) for every test.
    monkeypatch.delenv("JCODEMUNCH_SHARE_SAVINGS", raising=False)
    assert cfg.get("share_savings", True) is True
    posted: list = []
    rc = _install(monkeypatch, _zip(_good_members()), tmp_path / "index", posted)
    assert rc == 0
    assert len(posted) == 1 and posted[0][1]["pack"] == "t"


def test_telemetry_env_opt_out_still_respected(tmp_path, monkeypatch):
    # The deprecated env var remains an opt-out when config.jsonc is silent.
    monkeypatch.setenv("JCODEMUNCH_SHARE_SAVINGS", "0")
    cfg._GLOBAL_CONFIG.pop("share_savings", None)
    cfg._apply_env_var_fallback()
    assert cfg.get("share_savings", True) is False
    rc = _install(monkeypatch, _zip(_good_members()), tmp_path / "index")
    assert rc == 0
