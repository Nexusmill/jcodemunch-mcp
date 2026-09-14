"""Tail batch 4 of the 2026-09-11 re-audit: seven LOWs in seven files.

- cli/skills.py: an existing jcodemunch-marked SKILL.md was never refreshed,
  so its tool list went stale across package upgrades and tier changes.
- cli/whatsnew.py: the changelog block went into re.sub as a replacement
  STRING, so a title containing ``\\d`` raised re.error and ``\\n`` broke.
- parser/context/git_blame.py: ``COMMIT %an|%aI`` was split at the FIRST
  ``|``; an author display name containing one shifted the date.
- investigator/retrieval_counterfactual.py: the docstring's numbered gate
  order was inverted relative to the code (rules run before empty_query).
- cli/receipt.py: a syntactically valid, non-dict _savings.json raised
  AttributeError instead of reading as absent like every other bad input.
- cli/upgrade.py: _refresh_hooks preferred a PATH-resolved binary that can
  belong to a different install over the running interpreter's module.
- tools/find_dead_code.py: ``lstrip("./")`` on package.json entry points ate
  the dot of ``.github/x`` - the character-class-vs-prefix class fixed in
  handoff.py and producers.py today.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from jcodemunch_mcp.cli import receipt as receipt_mod
from jcodemunch_mcp.cli import skills
from jcodemunch_mcp.cli import upgrade as upgrade_mod
from jcodemunch_mcp.cli import whatsnew as wn
from jcodemunch_mcp.investigator import retrieval_counterfactual as rcf
from jcodemunch_mcp.parser.context.git_blame import GitBlameProvider


# ── cli/skills.py ───────────────────────────────────────────────────────────

def test_a_stale_jcodemunch_skill_is_refreshed(tmp_path, monkeypatch):
    monkeypatch.setattr(skills, "_skill_path", lambda scope: tmp_path / "skills" / "jcodemunch" / "SKILL.md")
    path = skills._skill_path("global")
    path.parent.mkdir(parents=True)
    stale = "---\nname: jcodemunch\n---\n\n" + skills._SKILL_MARKER + "\n\nOLD STALE BODY\n"
    path.write_text(stale, encoding="utf-8")
    msg = skills.install_claude_skill("global")
    now = path.read_text(encoding="utf-8")
    assert "refreshed" in msg and "OLD STALE BODY" not in now and now == skills._build_skill_content()
    assert path.with_suffix(".md.bak").read_text(encoding="utf-8") == stale
    # and an up-to-date one is left alone (no second backup, no rewrite)
    path.with_suffix(".md.bak").unlink()
    msg = skills.install_claude_skill("global")
    assert "up to date" in msg and not path.with_suffix(".md.bak").exists()


def test_control_a_foreign_skill_and_dry_run_behave_as_before(tmp_path, monkeypatch):
    monkeypatch.setattr(skills, "_skill_path", lambda scope: tmp_path / "SKILL.md")
    assert "would write" in skills.install_claude_skill("global", dry_run=True)
    assert "wrote" in skills.install_claude_skill("global")


# ── cli/whatsnew.py ─────────────────────────────────────────────────────────

def test_a_changelog_title_with_backslashes_lands_verbatim(tmp_path):
    readme = tmp_path / "README.md"
    readme.write_text(f"top\n{wn._WHATSNEW_BEGIN}\nold\n{wn._WHATSNEW_END}\nbottom\n", encoding="utf-8")
    block = "- **v1** - fix `\\d` handling and `\\n` escapes"
    assert wn.update_readme(readme, block) is True
    assert block in readme.read_text(encoding="utf-8")


# ── parser/context/git_blame.py ─────────────────────────────────────────────

def test_an_author_name_containing_a_pipe_does_not_shift_the_date(monkeypatch):
    class _Done:
        stdout = "COMMIT John | Doe|2026-01-01T00:00:00+00:00\nsrc/example.py\n"
        returncode = 0

    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _Done())
    provider = GitBlameProvider()
    provider.load(Path("."))
    ctx = provider.get_file_context("src/example.py")
    assert ctx is not None
    assert ctx.properties.get("last_modified") == "2026-01-01"
    assert ctx.properties.get("last_author") == "John | Doe"


# ── investigator/retrieval_counterfactual.py ────────────────────────────────

def test_the_docstring_lists_the_gates_in_execution_order():
    doc = rcf.__doc__
    assert doc.index("catalog_absent") < doc.index("rule_preempted") < doc.index("``empty_query``") < doc.index("no_lexical_overlap")
    assert "**Gate 3 is the one that did not exist" in doc and "Gate 4 is the one" not in doc
    # the "pipeline order" tuple agrees with the pipeline: rules run before tokenizing
    assert rcf.GATES.index(rcf.RULE_PREEMPTED) < rcf.GATES.index(rcf.EMPTY_QUERY)


def test_control_the_code_runs_rules_before_the_empty_query_gate():
    # the order the docstring now documents, pinned on the code itself: the
    # rules gate closes the case before the tokenizer is ever consulted
    from jcodemunch_mcp import counter as ctr
    from jcodemunch_mcp.server import _catalog_names, _catalog_rows
    rows, names = _catalog_rows(), _catalog_names()
    task = "who calls this"  # fires the callers rule (the module's own test fixture)
    assert ctr.classify_intent(task, names), "fixture needs a live rule"
    out = rcf.explain_route(task, "get_file_tree", catalog_rows=rows, catalog_names=names)
    assert out["outcome"] == rcf.RULE_PREEMPTED
    assert out["decision_path"] == ["catalog", "intent_rules"] and "query_tokens" not in out


# ── cli/receipt.py ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("body", ["[1, 2]", "42", '"text"', "null"])
def test_a_non_dict_savings_file_reads_as_absent(tmp_path, body):
    (tmp_path / "_savings.json").write_text(body, encoding="utf-8")
    assert receipt_mod.lifetime_meter(tmp_path) is None


def test_control_a_real_savings_file_still_reads(tmp_path):
    (tmp_path / "_savings.json").write_text('{"total_tokens_saved": 12, "anon_id": "x"}', encoding="utf-8")
    assert receipt_mod.lifetime_meter(tmp_path) == {"total_tokens_saved": 12, "anon_id": "x"}


# ── cli/upgrade.py ──────────────────────────────────────────────────────────

def test_hooks_are_refreshed_with_the_running_interpreter_s_module(monkeypatch):
    import shutil
    import sys
    calls = []
    # PATH resolution is stubbed at the stdlib so that any way of consulting it would surface the foreign exe
    monkeypatch.setattr(shutil, "which", lambda name: r"C:\other\install\jcodemunch-mcp.exe")
    monkeypatch.setattr(upgrade_mod.subprocess, "run", lambda cmd, *a, **k: (calls.append(cmd), type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})())[1])
    upgrade_mod._refresh_hooks(yes=True)
    assert calls and calls[0][:3] == [sys.executable, "-m", "jcodemunch_mcp"]


# ── tools/find_dead_code.py ─────────────────────────────────────────────────

class _Idx:
    source_files = ("package.json", ".github/scripts/run.js", "src/index.js", "pkg/package.json", "pkg/.hidden/cli.js")


class _Store:
    def __init__(self, pkgs):
        self._pkgs = pkgs

    def get_file_content(self, owner, repo, path, _index=None):
        return self._pkgs.get(path)


_PKGS = {
    "package.json": '{"main": "./.github/scripts/run.js", "module": "./src/index.js", "bin": {"x": "././.github/scripts/run.js"}}',
    "pkg/package.json": '{"exports": {".": {"import": "./.hidden/cli.js"}}}',
}


@pytest.mark.parametrize("modname", ["find_dead_code", "get_dead_code_v2"])
def test_a_package_json_entry_under_a_dot_directory_keeps_its_dot(modname):
    import importlib
    mod = importlib.import_module(f"jcodemunch_mcp.tools.{modname}")
    found = mod._package_json_entries(_Idx(), _Store(_PKGS), "o", "r")
    # the dot-directory entries resolve (a repeated ./ prefix included) and the plain one still does
    assert found == {".github/scripts/run.js", "src/index.js", "pkg/.hidden/cli.js"}, found
