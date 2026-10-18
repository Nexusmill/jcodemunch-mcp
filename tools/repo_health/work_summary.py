#!/usr/bin/env python
"""G44 work-summary writer (owner order 2026-10-15).

Every completed task list in a repo (caveats included) ends with a summary written the
SAME SESSION to the memory store of the repo the work was generated in AND every repo
worked on. Rating scale (owner-defined):
  low    - nice-to-have context
  medium - load when the topic comes up
  high   - future agents MUST know it at conversation start; the grounding hook's
           summary_ingest.py force-injects every [HIGH] row of the current repo
Obsolescence: --obsoletes <substring> flags a prior summary as superseded; the flag is
presented to the OWNER for downgrade approval - agents never downgrade unilaterally.

Usage:
  python work_summary.py --rating high --title "..." --body "..." [--rationale ...]
                         [--repos C:/path ...] [--obsoletes "<old topic substring>"]
The home repo (repos.json current=true) is always a target; --repos adds worked-on repos.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RM_ROOT = Path("C:/Users/User/source/repos/repo-memory")
RM_PY = RM_ROOT / ".venv" / "Scripts" / "python.exe"
GENERAL = ("general", "E:/repo-memory/general")


def _targets(extra: list) -> list:
    reg = json.loads((HERE / "repos.json").read_text(encoding="utf-8"))
    rows = {str(Path(e["path"]).resolve()).replace("\\", "/").lower(): e
            for e in reg["repos"] if e.get("path")}
    out, seen = [], set()

    def add(e):
        key = (e.get("name"), e.get("store"))
        if key in seen:
            return
        seen.add(key)
        out.append(e)

    cur = next((e for e in reg["repos"] if e.get("current")), None)
    if cur:
        add(cur)
    for p in extra:
        rp = str(Path(p).resolve()).replace("\\", "/").lower()
        if rp in rows:
            add(rows[rp])
        else:
            add({"name": Path(p).name, "path": p, "store": None,
                 "notes": "unregistered target - general-store fallback"})
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="G44 work-summary writer")
    ap.add_argument("--rating", required=True, choices=["low", "medium", "high"])
    ap.add_argument("--title", required=True)
    ap.add_argument("--body", required=True)
    ap.add_argument("--rationale", default="")
    ap.add_argument("--repos", nargs="*", default=[], help="worked-on repo roots")
    ap.add_argument("--obsoletes", default="", help="substring of a prior summary topic now superseded")
    a = ap.parse_args()

    meta = (f"rating:{a.rating}; ingest-rule: HIGH rows are force-injected at session start "
            f"(G44); downgrade only with owner approval")
    if a.obsoletes:
        meta += (f"; OBSOLESCENCE PROPOSED: supersedes '{a.obsoletes}' - present to owner "
                 f"for downgrade approval, do not unilaterally downgrade")
    content = a.body + f"\n\n[{meta}]"
    topic = f"[{a.rating.upper()}] {a.title}"

    rc = 0
    for t in _targets(a.repos):
        if t.get("store"):
            name, db = t["name"], t["store"]
        else:
            name, db = GENERAL
            print(f"(no store for {t.get('name', '?')} - general-store fallback)", file=sys.stderr)
        cmd = [str(RM_PY), "-B", "-m", "repo_memory.cli", "--name", name, "--db", db,
               "write", "--topic", topic, "--decision", a.body[:2000],
               "--rationale", a.rationale or "G44 work summary", "--category", "summary",
               "--content", content[:8000]]
        env = dict(os.environ)
        env["PYTHONPATH"] = str(RM_ROOT)
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=180)
        except Exception as exc:
            print(f"store write failed for {name}: {exc}", file=sys.stderr)
            rc = 1
            continue
        if r.returncode == 0:
            print(f"REPO_MEM_LOGGED store={name} topic={topic}")
        else:
            print(f"store write rc={r.returncode} for {name}: {r.stderr[:200]}", file=sys.stderr)
            rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
