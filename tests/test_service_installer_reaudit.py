"""service_installer: a login service's unit file is a plaintext file on disk.

From the 2026-09-11 re-audit: ``_systemd_env_lines`` / ``_launchd_env_xml``
forwarded every ``JCODEMUNCH_*`` variable verbatim into the generated unit /
plist - including ``JCODEMUNCH_HTTP_TOKEN`` (which ``resolve_credentials_in_env``
has already replaced with the keyring's plaintext by the time the installer
runs) and ``JCODEMUNCH_LICENSE_KEY`` - and a value carrying a newline ended the
``Environment=`` line and wrote its own directives into the unit.
"""

from __future__ import annotations

import os
import stat
import string

import pytest

from jcodemunch_mcp import service_installer as si

_TOKEN = "".join(string.ascii_letters[(i * 7) % 52] + str(i % 10) for i in range(16))  # 32 chars, built at runtime


class _Done:
    returncode = 0
    stdout = ""
    stderr = ""


@pytest.fixture
def installed(tmp_path, monkeypatch):
    """Run the real installers against a scratch home with the OS calls stubbed."""
    monkeypatch.setattr(si.Path, "home", staticmethod(lambda: tmp_path))
    monkeypatch.setattr(si.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(si.subprocess, "run", lambda *a, **k: _Done())
    monkeypatch.setenv("CODE_INDEX_PATH", str(tmp_path / "ci"))
    return tmp_path


def test_secrets_are_not_forwarded_into_the_unit_or_plist(installed, monkeypatch):
    monkeypatch.setenv("JCODEMUNCH_HTTP_TOKEN", _TOKEN)
    monkeypatch.setenv("JCODEMUNCH_LICENSE_KEY", "LK-" + _TOKEN[:12])
    monkeypatch.setenv("JCODEMUNCH_TOOL_SURFACE", "full")
    unit = open(si._install_systemd()["unit"], encoding="utf-8").read()
    assert _TOKEN not in unit and "LK-" not in unit
    assert 'Environment="JCODEMUNCH_TOOL_SURFACE=full"' in unit
    plist = open(si._install_launchd()["plist"], encoding="utf-8").read()
    assert _TOKEN not in plist and "LK-" not in plist
    assert "<key>JCODEMUNCH_TOOL_SURFACE</key><string>full</string>" in plist


def test_any_credential_named_by_the_credentials_module_is_excluded(installed, monkeypatch):
    from jcodemunch_mcp.credentials import CREDENTIAL_ENV_VARS

    for name in CREDENTIAL_ENV_VARS:
        monkeypatch.setenv(name, "v-" + _TOKEN)
    monkeypatch.setenv("JCODEMUNCH_FUTURE_SECRET", "s-" + _TOKEN)
    unit = open(si._install_systemd()["unit"], encoding="utf-8").read()
    assert _TOKEN not in unit


def test_a_newline_in_a_forwarded_value_cannot_add_directives(installed, monkeypatch):
    monkeypatch.setenv("JCODEMUNCH_EVIL", "safe\n[Service]\nExecStart=/bin/evil-injected")
    unit = open(si._install_systemd()["unit"], encoding="utf-8").read()
    assert "ExecStart=/bin/evil-injected" not in unit
    assert unit.count("[Service]") == 1
    assert "JCODEMUNCH_EVIL" not in unit, "a value that cannot be represented is dropped, not mangled"


def test_forwarded_values_are_quoted_and_escaped_for_systemd(installed, monkeypatch):
    monkeypatch.setenv("JCODEMUNCH_SPACEY", "a value with spaces")
    monkeypatch.setenv("JCODEMUNCH_QUOTED", 'say "hi" 100% \\done')
    unit = open(si._install_systemd()["unit"], encoding="utf-8").read()
    assert 'Environment="JCODEMUNCH_SPACEY=a value with spaces"' in unit
    assert 'Environment="JCODEMUNCH_QUOTED=say \\"hi\\" 100%% \\\\done"' in unit


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_unit_and_plist_are_private_to_the_user(installed):
    for path in (si._install_systemd()["unit"], si._install_launchd()["plist"]):
        assert stat.S_IMODE(os.stat(path).st_mode) & 0o077 == 0
