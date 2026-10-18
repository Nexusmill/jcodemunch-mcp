#!/usr/bin/env python
"""G43 cross-repo adjustment logger (owner order 2026-10-15).

Any behavior that alters files, config, or state in a repo OTHER than the active one
logs the adjustment to the TARGET repo's memory store (fallback: the harness general
store when the target has none) in the same working session. This tool wraps the
repo-memory CLI write path and prints REPO_MEM_LOGGED on success (a human/audit receipt;
the guard itself verifies the log_external.py NAME in the chain pre-execution - a success
marker is unobservable before the command runs, so the store row is the post-hoc audit).

Usage:
  python log_external.py --repo-path C:/Users/User/source/repos/Tools \
      --topic "..." --decision "..." [--rationale ...] [--category workflow] [--content ...]
  python log_external.py --db E:/repo-memory/general --name general --topic ... (direct)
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


def main() -> int:
    ap = argparse.ArgumentParser(description="G43 cross-repo adjustment logger")
    tgt = ap.add_mutually_exclusive_group(required=True)
    tgt.add_argument("--repo-path", help="target repo root (store resolved via repos.json)")
    tgt.add_argument("--db", help="direct store dir (with --name)")
    ap.add_argument("--name", help="store display name (with --db)")
    ap.add_argument("--topic", required=True)
    ap.add_argument("--decision", required=True)
    ap.add_argument("--rationale", default="")
    ap.add_argument("--category", default="workflow")
    ap.add_argument("--content", default="")
    a = ap.parse_args()
    if a.db and not a.name:
        ap.error("--db needs --name")

    if a.repo_path:
        reg = json.loads((HERE / "repos.json").read_text(encoding="utf-8"))
        rp = str(Path(a.repo_path).resolve()).replace("\\", "/").lower()
        hit = next((e for e in reg["repos"]
                    if str(Path(e["path"]).resolve()).replace("\\", "/").lower() == rp), None)
        if hit and hit.get("store"):
            name, db = hit["name"], hit["store"]
        else:
            name, db = GENERAL
            print(f"(no store registered for {a.repo_path}; general-store fallback per G43)",
                  file=sys.stderr)
    else:
        name, db = a.name, a.db

    cmd = [str(RM_PY), "-B", "-m", "repo_memory.cli", "--name", name, "--db", db,
           "write", "--topic", a.topic, "--decision", a.decision,
           "--rationale", a.rationale, "--category", a.category, "--content", a.content]
    env = dict(os.environ)
    env["PYTHONPATH"] = str(RM_ROOT)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=120)
    except Exception as exc:
        print(f"log_external: repo-memory CLI failed to run: {exc}", file=sys.stderr)
        return 1
    if r.stdout:
        sys.stdout.write(r.stdout)
    if r.stderr:
        sys.stderr.write(r.stderr)
    if r.returncode == 0:
        print(f"REPO_MEM_LOGGED store={name} topic={a.topic}")
        return 0
    return r.returncode or 1


if __name__ == "__main__":
    sys.exit(main())
