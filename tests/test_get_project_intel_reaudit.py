"""get_project_intel: one odd file must not sink the report, and the walk
must stay inside the repository.

From the 2026-09-11 re-audit: a YAML/TOML file that parses but has an
unexpected shape (``jobs:`` as a list, ``scripts`` as a list, scalar
``metadata``, an integer top-level key) raised out of ``collect_project_intel``
and took every category down with it; and the discovery walk followed a
directory junction (``os.walk(followlinks=False)`` does not stop at junctions
on Windows) out of ``source_root`` - a ``scope_path`` naming the junction, or
the unscoped walk itself, reported and parsed files (``.env.example``
contents included) from outside the repository.
"""

from __future__ import annotations

import os
import types

import pytest

from jcodemunch_mcp.tools import get_project_intel as gpi


def _index(source_root=None):
    return types.SimpleNamespace(symbols=[], source_files=[], context_metadata={}, source_root=source_root)


def _write(root, rel, body):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(body)


_GOOD_WORKFLOW = "name: good\non: push\njobs:\n  test:\n    runs-on: ubuntu-latest\n    steps:\n      - run: pytest\n"


@pytest.mark.parametrize("bad_rel, bad_body, cats, good_rel, good_body, key", [
    (".github/workflows/bad.yml", "name: bad\non: push\njobs:\n  - build\n", ["ci"],
     ".github/workflows/good.yml", _GOOD_WORKFLOW, "pipelines"),
    ("pyproject.toml", "[project]\nname = 'x'\nscripts = ['a', 'b']\n", ["deps"],
     "Makefile", "build:\n\tpython setup.py build\n", "scripts"),
    ("deploy/odd.yaml", "kind: Deployment\nmetadata: just-a-string\nspec: also-a-string\n", ["infra"],
     "Dockerfile", 'FROM python:3.12\nEXPOSE 8000\nCMD ["python", "app.py"]\n', "dockerfiles"),
    (".gitlab-ci.yml", "stages: [build]\n1:\n  script: echo\n", ["ci"],
     ".github/workflows/good.yml", _GOOD_WORKFLOW, "pipelines"),
])
def test_a_shape_invalid_file_is_skipped_and_named_not_fatal(tmp_path, bad_rel, bad_body, cats, good_rel, good_body, key):
    root = str(tmp_path)
    _write(root, bad_rel, bad_body)
    _write(root, good_rel, good_body)
    out = gpi.collect_project_intel(_index(root), root, cats=cats)
    assert out["categories"][cats[0]][key], "the healthy sibling was not parsed"
    assert out["parse_failures"] == [bad_rel]


def test_no_parse_failures_key_noise_on_a_clean_tree(tmp_path):
    root = str(tmp_path)
    _write(root, ".github/workflows/good.yml", _GOOD_WORKFLOW)
    out = gpi.collect_project_intel(_index(root), root, cats=["ci"])
    assert out["parse_failures"] == []


def _make_escape(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    outside = tmp_path / "outside" / "secret"
    outside.mkdir(parents=True)
    (outside / ".env.example").write_text("OUTSIDE_MARKER=1\n", encoding="utf-8")
    (outside / "Dockerfile").write_text("FROM outside-image\n", encoding="utf-8")
    (root / "Dockerfile").write_text("FROM inside-image\n", encoding="utf-8")
    link = root / "vendor_link"
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(outside), str(link))
    else:
        os.symlink(str(outside), str(link), target_is_directory=True)
    return str(root), str(tmp_path / "outside")


def _leaked(out, outside):
    files = [p for lst in out["discovered_files"].values() for p in lst]
    return [p for p in files if os.path.realpath(p).startswith(os.path.realpath(outside))]


def test_the_walk_does_not_leave_source_root_through_a_link(tmp_path):
    root, outside = _make_escape(tmp_path)
    out = gpi.collect_project_intel(_index(root), root, cats=["config", "infra"])
    assert _leaked(out, outside) == []
    assert not any(v.get("name") == "OUTSIDE_MARKER" for v in out["categories"]["config"]["env_vars"])
    assert [d["file"] for d in out["categories"]["infra"]["dockerfiles"]] == ["Dockerfile"]


def test_a_scope_that_resolves_outside_source_root_yields_nothing(tmp_path):
    root, outside = _make_escape(tmp_path)
    out = gpi.collect_project_intel(_index(root), root, cats=["config", "infra"], scope_path="vendor_link")
    assert _leaked(out, outside) == []
    assert out["file_count"] == 0


def test_get_project_intel_refuses_a_scope_path_that_resolves_outside(tmp_path, monkeypatch):
    root, outside = _make_escape(tmp_path)
    monkeypatch.setattr(gpi, "load_view", lambda store, owner, name: _index(root))
    import jcodemunch_mcp.tools._utils as utils
    monkeypatch.setattr(utils, "resolve_repo", lambda repo, storage_path=None: ("o", "r"))
    out = gpi.get_project_intel("o/r", scope_path="vendor_link", storage_path=str(tmp_path / "store"))
    assert "error" in out and "outside" in out["error"]
