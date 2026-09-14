"""get_dead_code_v2's ``no_callers`` signal called live methods dead.

From the 2026-09-11 re-audit. The signal looks for a call BY NAME, in the
symbol's own file and its direct importers. Two shapes of live method are
structurally invisible to that:

- protocol (dunder) methods - ``__enter__``, ``__eq__``, ``__iter__``,
  ``__init__`` - are invoked by language syntax (``with``, ``==``, ``for``,
  ``Box()``), never by a literal name token, so the signal fired on every
  one of them;
- a method reached through an instance that travelled beyond the defining
  module's direct importers (``svc.make()`` returns ``Impl()``, ``main`` calls
  ``.run()`` without importing ``impl``) - the call IS in the AST index, in a
  file the import-graph scoping never looked at.

Both landed at 0.67 (``no_callers`` + ``not_barrel_exported``), above the
default threshold, i.e. the tool reported live code as dead. The signal now
abstains on protocol methods (it cannot measure them) and, for methods, looks
at every file's recorded calls (an instance can travel anywhere, and the
fallback ``call_graph_only`` mode already searched the whole graph).
"""

from __future__ import annotations

import os

from jcodemunch_mcp.tools.get_dead_code_v2 import get_dead_code_v2
from jcodemunch_mcp.tools.index_folder import index_folder


# enough barrel-exported, called functions that ``not_barrel_exported`` stays
# under the degeneracy cutoff (#408) - otherwise it stops voting and every
# reachable symbol tops out at 0.33, which would make these tests pass for
# the wrong reason on the old bytes
_API = ["api_one", "api_two", "api_three", "api_four", "api_five"]
_FILES = {
    "main.py": (
        f"from lib import {', '.join(_API)}\n"
        "from lib.models import Box\n"
        "from lib.svc import make\n\n"
        "def main():\n"
        f"    {'; '.join(f'{a}()' for a in _API)}\n"
        "    with Box(1) as b:\n"
        "        print(b == Box(2))\n"
        "        for _ in b:\n"
        "            pass\n"
        "    make().run()\n\n"
        "if __name__ == '__main__':\n    main()\n"
    ),
    "lib/__init__.py": f"from .api import {', '.join(_API)}\n",
    "lib/api.py": "".join(f"def {a}():\n    return 1\n\n" for a in _API) + "def dead_helper():\n    return 2\n",
    "lib/models.py": (
        "class Box:\n"
        "    def __init__(self, n):\n        self.n = n\n\n"
        "    def __enter__(self):\n        return self\n\n"
        "    def __exit__(self, *a):\n        return False\n\n"
        "    def __eq__(self, other):\n        return True\n\n"
        "    def __iter__(self):\n        return iter(())\n"
    ),
    "lib/svc.py": "from .impl import Impl\n\ndef make():\n    return Impl()\n",
    "lib/impl.py": "class Impl:\n    def run(self):\n        return 1\n\n    def never_called(self):\n        return 2\n",
    # an orphan module nobody imports: its dunders die with the file
    "lib/orphan.py": "class Ghost:\n    def __enter__(self):\n        return self\n\n    def __exit__(self, *a):\n        return False\n",
}


def _index(tmp_path, files):
    src = tmp_path / "src"
    for rel, body in files.items():
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    store = str(tmp_path / "store")
    r = index_folder(str(src), use_ai_summaries=False, storage_path=store)
    assert r.get("success"), r
    return r["repo"], store


def _dead(tmp_path, files=_FILES, **kw):
    repo, store = _index(tmp_path, files)
    out = get_dead_code_v2(repo=repo, storage_path=store, **kw)
    assert "error" not in out, out
    return out, {d["id"]: d for d in out["dead_symbols"]}


def test_protocol_methods_invoked_by_syntax_are_not_reported_dead(tmp_path):
    out, dead = _dead(tmp_path)
    for dunder in ("__init__", "__enter__", "__exit__", "__eq__", "__iter__"):
        sid = f"lib/models.py::Box.{dunder}#method"
        assert sid not in dead, dead.get(sid)


def test_no_callers_abstains_on_protocol_methods_even_at_zero_threshold(tmp_path):
    # the signal must not FIRE, not merely fall under the threshold
    out, dead = _dead(tmp_path, min_confidence=0.0)
    for dunder in ("__init__", "__enter__", "__eq__"):
        sid = f"lib/models.py::Box.{dunder}#method"
        assert "no_callers" not in dead[sid]["signals"], dead[sid]


def test_a_method_called_from_a_file_that_does_not_import_its_module_has_a_caller(tmp_path):
    out, dead = _dead(tmp_path, min_confidence=0.0)
    run = dead["lib/impl.py::Impl.run#method"]
    assert "no_callers" not in run["signals"], run


def test_the_call_graph_only_fallback_abstains_on_protocol_methods(tmp_path):
    # a single file has no import graph -> call_graph_only mode
    files = {
        "app.py": (
            "class Box:\n"
            "    def __init__(self):\n        self.n = 1\n\n"
            "    def __enter__(self):\n        return self\n\n"
            "    def __exit__(self, *a):\n        return False\n\n"
            "    def unused(self):\n        return 0\n\n"
            "def go():\n"
            "    with Box() as b:\n"
            "        return b\n"
        ),
    }
    out, dead = _dead(tmp_path, files)
    assert out["_meta"]["mode"] == "call_graph_only", out["_meta"]
    assert "app.py::Box.__init__#method" not in dead
    assert "app.py::Box.__enter__#method" not in dead
    assert "app.py::Box.__exit__#method" not in dead
    assert "app.py::Box.unused#method" in dead  # a plain method is still measured


def test_abstaining_is_per_signal_an_orphan_file_s_dunders_still_die_with_it(tmp_path):
    out, dead = _dead(tmp_path)
    for dunder in ("__enter__", "__exit__"):
        ghost = dead[f"lib/orphan.py::Ghost.{dunder}#method"]
        assert "unreachable_file" in ghost["signals"] and "no_callers" not in ghost["signals"], ghost


def test_controls_the_signal_still_measures_what_it_can(tmp_path):
    out, dead = _dead(tmp_path)
    # a function nobody calls is still reported ...
    assert "no_callers" in dead["lib/api.py::dead_helper#function"]["signals"]
    # ... and so is a method no file calls by name, even with the wider search
    assert "no_callers" in dead["lib/impl.py::Impl.never_called#method"]["signals"]
