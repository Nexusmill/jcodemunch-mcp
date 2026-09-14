"""deletion_safety: a text sweep that stopped early read as "appears only in its own file".

From the 2026-09-11 re-audit of investigator/deletion_safety.py. Obligation 3
(``no_textual_use``) exists to catch what the import graph cannot see - string
dispatch, reflection, config naming a symbol - through a ``search_text``
sweep. That sweep stops at its result cap (default 20 lines, hard maximum
100) or at its regex time budget and says so in ``_meta``; the obligation
only looked at ``hits["error"]``. So a target whose own file mentions its
name enough times consumed the whole budget before the scan reached the
file that references it, ``other_files`` came back empty for the wrong
reason, and the obligation was SATISFIED - the exact UNESTABLISHED-collapsed-
into-SATISFIED failure the module's docstring says it exists to prevent, and
the one the 2026-09-06 fix closed for the ``error`` case.

Now: the sweep runs at the 100-line maximum, a hit is a hit whether or not
the sweep finished, and a sweep that stopped early without a hit in a live
file leaves the obligation UNESTABLISHED.
"""

from __future__ import annotations

from jcodemunch_mcp.investigator import investigate_deletion_safety
from jcodemunch_mcp.tools.index_folder import index_folder
from jcodemunch_mcp.tools.search_text import search_text

NAME = "doWidgetThing"
# more mentions than search_text's hard 100-line cap, all in the target's own file
_PADDED_TARGET = f"def {NAME}():\n    return 1\n\n" + "\n".join(f"# mention {NAME} here {i}" for i in range(120)) + "\n"


def _index(tmp_path, files):
    for rel, body in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    store = str(tmp_path / ".index")
    r = index_folder(str(tmp_path), use_ai_summaries=False, storage_path=store)
    assert r.get("success"), r
    return r["repo"], store


def _ob(result, name):
    return next(o for o in result["obligations"] if o["obligation"] == name)


def test_a_sweep_that_stopped_inside_the_own_file_is_unestablished_not_satisfied(tmp_path):
    repo, store = _index(tmp_path, {
        "src/a_target.py": _PADDED_TARGET,
        # scanned AFTER the target - a live, non-import use the sweep never reached
        "src/zzz_dispatcher.py": f'ACTIONS = {{"{NAME}": None}}  # getattr dispatch\n',
    })
    sweep = search_text(repo, NAME, max_results=100, storage_path=store)
    assert sweep["_meta"]["truncated"] is True and {r["file"] for r in sweep["results"]} == {"src/a_target.py"}
    result = investigate_deletion_safety(repo, NAME, storage_path=store)
    ob = _ob(result, "no_textual_use")
    assert ob["status"] == "unestablished", ob
    assert "not scanned" in " ".join(ob["evidence"])
    assert result["verdict"] not in ("safe", "static_clear"), result["verdict"]
    assert "nothing in the code references this" not in result.get("recommended_next_action", "")


def test_a_hit_in_a_live_file_refutes_even_when_the_sweep_then_stopped_early(tmp_path):
    repo, store = _index(tmp_path, {
        # bin/ is a root by path shape (runs without importers) and sorts before src/
        "bin/dispatch.py": f'ACTIONS = {{"{NAME}": None}}\n',
        "src/a_target.py": _PADDED_TARGET,
    })
    sweep = search_text(repo, NAME, max_results=100, storage_path=store)
    assert sweep["_meta"]["truncated"] is True and sweep["results"][0]["file"] == "bin/dispatch.py"
    ob = _ob(investigate_deletion_safety(repo, NAME, storage_path=store), "no_textual_use")
    assert ob["status"] == "refuted", ob
    assert ob["detail"]["files"] == ["bin/dispatch.py"]


def test_only_unreachable_hits_plus_an_early_stop_is_unestablished(tmp_path):
    repo, store = _index(tmp_path, {
        # nobody imports this and it is not a root: unreachable by the module's rule
        "src/a_dead_loader.py": f'ACTIONS = {{"{NAME}": None}}\n',
        "src/b_target.py": _PADDED_TARGET,
    })
    ob = _ob(investigate_deletion_safety(repo, NAME, storage_path=store), "no_textual_use")
    assert ob["status"] == "unestablished", ob
    assert ob["detail"]["in_unreachable_files"] == ["src/a_dead_loader.py"]
    assert ob["detail"]["sweep_incomplete"] is True


def test_control_a_complete_sweep_with_no_other_mention_is_still_satisfied(tmp_path):
    repo, store = _index(tmp_path, {
        "src/a_target.py": f"def {NAME}():\n    return 1\n",
        "src/other.py": "def unrelated():\n    return 2\n",
    })
    ob = _ob(investigate_deletion_safety(repo, NAME, storage_path=store), "no_textual_use")
    assert ob["status"] == "satisfied", ob
    assert "appears only in its own file" in ob["evidence"][0]


def test_control_a_complete_sweep_with_only_unreachable_mentions_is_still_satisfied(tmp_path):
    repo, store = _index(tmp_path, {
        "src/a_dead_loader.py": f'ACTIONS = {{"{NAME}": None}}\n',
        "src/b_target.py": f"def {NAME}():\n    return 1\n",
    })
    ob = _ob(investigate_deletion_safety(repo, NAME, storage_path=store), "no_textual_use")
    assert ob["status"] == "satisfied", ob
    assert ob["detail"] == {"in_unreachable_files": ["src/a_dead_loader.py"]}
