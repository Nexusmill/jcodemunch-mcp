"""get_changed_symbols, 2026-09-11 re-audit (the sub-agent left the rename question UNVERIFIED;
settled here with a 130,710-symbol census over 27 indexes):

- the per-file symbol dict was keyed by ``qualified_name#kind`` and last-wins, so a file with two
  same-named siblings (a constant assigned twice, an overload) collapsed them into one row and a
  change to the FIRST was invisible;
- the "renamed" branch was unreachable on two independent grounds (the key embeds the name; the
  body hash covers the signature), yet ``_meta.tip`` promised "renamed = same body, different
  name". A rename is reported as removed + added, and the tip now says so.
- (gate round 1) the first pair-off keyed on (name, kind, body) and hid a byte-identical scope
  move (A.f -> B.f), and only caught renumbering that crossed the added/removed boundary, so an
  interior shift read as spurious ``modified`` rows. The diff is aligned per sibling GROUP now.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from jcodemunch_mcp.tools.get_changed_symbols import _parse_symbols_from_content, get_changed_symbols
from jcodemunch_mcp.tools.index_folder import index_folder


def _git(args: list[str], cwd: str) -> None:
    subprocess.run(["git"] + args, cwd=cwd, check=True, capture_output=True, stdin=subprocess.DEVNULL)


def _make_git_repo(tmp_path: Path, files: dict[str, str]) -> tuple[Path, str, str, str]:
    for rel, content in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    _git(["init"], str(tmp_path))
    _git(["config", "user.email", "test@test.com"], str(tmp_path))
    _git(["config", "user.name", "Test"], str(tmp_path))
    _git(["add", "-A"], str(tmp_path))
    _git(["commit", "-m", "initial"], str(tmp_path))
    storage = str(tmp_path / ".index")
    result = index_folder(str(tmp_path), use_ai_summaries=False, storage_path=storage)
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(tmp_path), capture_output=True, text=True, check=True).stdout.strip()
    return tmp_path, result.get("repo", str(tmp_path)), storage, sha


def _commit(repo_path: Path, changes: dict[str, str]) -> None:
    for rel, content in changes.items():
        (repo_path / rel).write_text(content, encoding="utf-8")
    _git(["add", "-A"], str(repo_path))
    _git(["commit", "-m", "changes"], str(repo_path))


TWO_GITS = 'GIT = "one"\nGIT = "two"\n'


def test_the_parser_dict_keeps_both_same_named_siblings():
    syms = _parse_symbols_from_content(TWO_GITS, "src/cfg.py")
    gits = [v for v in syms.values() if v["name"] == "GIT"]
    assert len(gits) == 2, syms
    assert {v["line"] for v in gits} == {1, 2}


def test_a_change_to_the_first_of_two_same_named_constants_is_reported(tmp_path):
    repo_path, repo_id, storage, sha = _make_git_repo(tmp_path, {"src/cfg.py": TWO_GITS})
    _commit(repo_path, {"src/cfg.py": 'GIT = "uno"\nGIT = "two"\n'})
    result = get_changed_symbols(repo_id, since_sha=sha, storage_path=storage)
    assert "error" not in result, result
    modified = [(s["name"], s["line"]) for s in result["changed_symbols"] if s["change_type"] == "modified"]
    assert ("GIT", 1) in modified, result
    assert not result["added_symbols"] and not result["removed_symbols"], result


def test_deleting_the_first_sibling_is_reported_not_hidden(tmp_path):
    # Ordinals are positional and only present with siblings (`~1`/`~2`, none
    # when unique): the survivor is re-numbered, and a removed + added pair
    # with the same name, kind and body is that renumbering, not a change.
    # Exactly one removal is reported (the last-wins dict reported NOTHING).
    repo_path, repo_id, storage, sha = _make_git_repo(tmp_path, {"src/cfg.py": TWO_GITS})
    _commit(repo_path, {"src/cfg.py": 'GIT = "two"\n'})
    result = get_changed_symbols(repo_id, since_sha=sha, storage_path=storage)
    assert "error" not in result, result
    assert [(s["name"], s["line"]) for s in result["removed_symbols"]] == [("GIT", 1)], result
    assert not result["added_symbols"] and not result["changed_symbols"], result


def test_inserting_a_sibling_before_an_existing_one_reports_one_addition(tmp_path):
    repo_path, repo_id, storage, sha = _make_git_repo(tmp_path, {"src/cfg.py": 'GIT = "two"\n'})
    _commit(repo_path, {"src/cfg.py": TWO_GITS})
    result = get_changed_symbols(repo_id, since_sha=sha, storage_path=storage)
    assert "error" not in result, result
    assert [(s["name"], s["line"]) for s in result["added_symbols"]] == [("GIT", 1)], result
    assert not result["removed_symbols"] and not result["changed_symbols"], result


THREE_GITS = 'GIT = "one"\nGIT = "two"\nGIT = "three"\n'


def test_deleting_the_first_of_three_siblings_is_one_removal_and_no_modification(tmp_path):
    # an interior renumbering: ~1/~2/~3 -> ~1/~2 with the survivors' bodies intact
    repo_path, repo_id, storage, sha = _make_git_repo(tmp_path, {"src/cfg.py": THREE_GITS})
    _commit(repo_path, {"src/cfg.py": 'GIT = "two"\nGIT = "three"\n'})
    result = get_changed_symbols(repo_id, since_sha=sha, storage_path=storage)
    assert "error" not in result, result
    assert [(s["name"], s["line"]) for s in result["removed_symbols"]] == [("GIT", 1)], result
    assert not result["added_symbols"] and not result["changed_symbols"], result


def test_inserting_a_sibling_before_two_is_one_addition_and_no_modification(tmp_path):
    repo_path, repo_id, storage, sha = _make_git_repo(tmp_path, {"src/cfg.py": 'GIT = "two"\nGIT = "three"\n'})
    _commit(repo_path, {"src/cfg.py": THREE_GITS})
    result = get_changed_symbols(repo_id, since_sha=sha, storage_path=storage)
    assert "error" not in result, result
    assert [(s["name"], s["line"]) for s in result["added_symbols"]] == [("GIT", 1)], result
    assert not result["removed_symbols"] and not result["changed_symbols"], result


def test_editing_both_siblings_is_two_modifications(tmp_path):
    repo_path, repo_id, storage, sha = _make_git_repo(tmp_path, {"src/cfg.py": TWO_GITS})
    _commit(repo_path, {"src/cfg.py": 'GIT = "uno"\nGIT = "dos"\n'})
    result = get_changed_symbols(repo_id, since_sha=sha, storage_path=storage)
    assert "error" not in result, result
    assert sorted((s["name"], s["line"]) for s in result["changed_symbols"]) == [("GIT", 1), ("GIT", 2)], result
    assert not result["added_symbols"] and not result["removed_symbols"], result


def test_a_byte_identical_body_moved_to_another_parent_stays_removed_plus_added(tmp_path):
    # A.f -> B.f: the method's own bytes do not change, its qualified name does.
    before = "class A:\n    def f(self):\n        return 1\n"
    after = "class B:\n    def f(self):\n        return 1\n"
    b, a = _parse_symbols_from_content(before, "src/m.py"), _parse_symbols_from_content(after, "src/m.py")
    fb = next(v for v in b.values() if v["name"] == "f")
    fa = next(v for v in a.values() if v["name"] == "f")
    assert fb["content_hash"] == fa["content_hash"] and fb["qualified_name"] != fa["qualified_name"]  # fixture validity
    repo_path, repo_id, storage, sha = _make_git_repo(tmp_path, {"src/m.py": before})
    _commit(repo_path, {"src/m.py": after})
    result = get_changed_symbols(repo_id, since_sha=sha, storage_path=storage)
    assert "error" not in result, result
    assert {s["qualified_name"] for s in result["removed_symbols"]} == {"A", "A.f"}, result
    assert {s["qualified_name"] for s in result["added_symbols"]} == {"B", "B.f"}, result
    assert not result["changed_symbols"]


def test_control_an_untouched_pair_of_siblings_reports_nothing(tmp_path):
    repo_path, repo_id, storage, sha = _make_git_repo(tmp_path, {"src/cfg.py": TWO_GITS, "src/other.py": "def f():\n    return 1\n"})
    _commit(repo_path, {"src/other.py": "def f():\n    return 2\n"})
    result = get_changed_symbols(repo_id, since_sha=sha, storage_path=storage)
    assert "error" not in result, result
    assert {s["name"] for s in result["changed_symbols"]} == {"f"}
    assert not result["added_symbols"] and not result["removed_symbols"]


def test_a_rename_surfaces_as_removed_plus_added_and_the_tip_says_so(tmp_path):
    repo_path, repo_id, storage, sha = _make_git_repo(tmp_path, {"src/engine.py": "def foo():\n    return 1\n"})
    _commit(repo_path, {"src/engine.py": "def bar():\n    return 1\n"})
    result = get_changed_symbols(repo_id, since_sha=sha, storage_path=storage)
    assert "error" not in result, result
    assert {s["name"] for s in result["removed_symbols"]} == {"foo"}
    assert {s["name"] for s in result["added_symbols"]} == {"bar"}
    assert all(s["change_type"] != "renamed" for s in result["changed_symbols"])
    tip = result["_meta"]["tip"]
    assert "renamed = same body" not in tip and "rename" in tip and "removed + added" in tip, tip
