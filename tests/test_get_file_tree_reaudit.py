"""get_file_tree: a path prefix is a directory, and a malformed file list
degrades instead of crashing.

From the 2026-09-11 re-audit: ``path_prefix`` was a bare ``startswith``, so
``src`` also returned everything under a sibling ``src_other/``; and
``_build_tree`` raised KeyError when ``source_files`` named a path as both a
file and a directory (impossible on one filesystem, possible in a composed
or overlay index built programmatically).
"""

from __future__ import annotations

import types

from jcodemunch_mcp.tools.get_file_tree import _build_tree, get_file_tree
from jcodemunch_mcp.tools.index_folder import index_folder


def _paths(tree):
    out = []
    for node in tree:
        if node.get("type") == "file":
            out.append(node["path"])
        else:
            out.extend(_paths(node.get("children", [])))
    return out


def test_path_prefix_stops_at_a_segment_boundary(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "mod.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "src_other").mkdir()
    (tmp_path / "src_other" / "leak.py").write_text("y = 2\n", encoding="utf-8")
    storage = str(tmp_path / ".index")
    repo = index_folder(str(tmp_path), use_ai_summaries=False, storage_path=storage)["repo"]

    baseline = get_file_tree(repo, path_prefix="src", storage_path=storage)["tree"]
    assert _paths(baseline) == ["src/mod.py"]
    for prefix in ("src/", "src//", "src///"):
        # gate catch (round 1): the filter was normalised but the slice in
        # _build_tree still used the raw prefix, so "src//" mis-sliced every
        # relative path and could silently drop files that collided.
        out = get_file_tree(repo, path_prefix=prefix, storage_path=storage)
        assert out["tree"] == baseline, prefix
    assert sorted(_paths(get_file_tree(repo, path_prefix="", storage_path=storage)["tree"])) == ["src/mod.py", "src_other/leak.py"]
    assert get_file_tree(repo, path_prefix="src/mod.py", storage_path=storage)["tree"][0]["path"] == "src/mod.py"


def test_a_doubled_trailing_slash_keeps_structure_and_every_file():
    files = ["src/x/a.py", "src/y/a.py"]
    good = _build_tree(files, _index(files), "src", False)
    doubled = _build_tree(files, _index(files), "src//", False)
    assert doubled == good
    assert sorted(_paths(doubled)) == files


def _index(files):
    return types.SimpleNamespace(symbols=[], file_languages={}, file_summaries={}, source_files=list(files))


def test_a_file_and_directory_collision_degrades_instead_of_raising():
    tree = _build_tree(["src/foo", "src/foo/bar.py"], _index(["src/foo", "src/foo/bar.py"]), "", False)
    assert "src/foo/bar.py" in _paths(tree)
    tree = _build_tree(["src/foo/bar.py", "src/foo"], _index(["src/foo/bar.py", "src/foo"]), "", False)
    assert "src/foo/bar.py" in _paths(tree)


def test_a_normal_tree_is_unchanged():
    tree = _build_tree(["a/b.py", "a/c/d.py", "e.py"], _index(["a/b.py", "a/c/d.py", "e.py"]), "", False)
    assert [n["path"] for n in tree] == ["a/", "e.py"]
    assert sorted(_paths(tree)) == ["a/b.py", "a/c/d.py", "e.py"]
