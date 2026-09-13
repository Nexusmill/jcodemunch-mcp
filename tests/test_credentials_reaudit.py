"""credentials.py: the canonical credential list must name every credential
the server reads.

From the 2026-09-11 re-audit: ``CREDENTIAL_ENV_VARS`` omitted
``JCODEMUNCH_LICENSE_KEY`` (read by org/license.py), so a ``keyring:NAME``
reference in it was never resolved by ``resolve_credentials_in_env`` and the
literal prefix reached the license check. (The audit also named ``GH_TOKEN``;
its only in-tree consumer is the retired groq/ surface - not added.)
"""

from __future__ import annotations

import sys
import types

import pytest

from jcodemunch_mcp import credentials


@pytest.fixture(autouse=True)
def _isolate_resolution_source(monkeypatch):
    """resolve_credentials_in_env writes credentials._resolution_source outside
    monkeypatch's reach (the sibling test_credentials.py isolates the same
    global - on its own module instance, imported as src.jcodemunch_mcp)."""
    for var in credentials.CREDENTIAL_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    credentials._resolution_source.clear()
    yield
    credentials._resolution_source.clear()


@pytest.fixture
def fake_keyring(monkeypatch):
    fake = types.ModuleType("keyring")
    fake.get_password = lambda service, name: "resolved-" + service + "-" + name
    monkeypatch.setitem(sys.modules, "keyring", fake)
    return fake


def test_license_key_is_a_recognised_credential():
    assert "JCODEMUNCH_LICENSE_KEY" in credentials.CREDENTIAL_ENV_VARS
    assert "JCODEMUNCH_LICENSE_KEY" in credentials.list_recognised_env_vars()


def test_license_key_keyring_reference_is_resolved(fake_keyring, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "keyring:groq")  # control: already recognised
    monkeypatch.setenv("JCODEMUNCH_LICENSE_KEY", "keyring:lic")
    credentials.resolve_credentials_in_env()
    import os
    assert os.environ["GROQ_API_KEY"] == "resolved-jcodemunch-mcp-groq"
    assert os.environ["JCODEMUNCH_LICENSE_KEY"] == "resolved-jcodemunch-mcp-lic"
    assert credentials.get_keyring_source_for("JCODEMUNCH_LICENSE_KEY") == "lic"
