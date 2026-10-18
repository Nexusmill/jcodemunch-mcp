#!/usr/bin/env python
"""Multi-repo health ledger - the session grounding protocol engine (owner order 2026-10-15).

Assesses every repo registered in repos.json (existence, git state, dirty count, last-commit
age, state file, memory store), persists the ledger to ~/.zcode/health/ledger.json, and
prints a readable report for the grounding payload. Exit code 1 ONLY when the CURRENT repo
has failings - the blocking semantic: the display is always informational, but current-repo
failings make remediation the session's first task (zcode_repo_guards.ps1 enforces).
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import time
from datetime import date
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
REGISTRY = HERE / "repos.json"
LEDGER_DIR = Path.home() / ".zcode" / "health"
LEDGER = LEDGER_DIR / "ledger.json"
RM_VENV = Path("C:/Users/User/source/repos/repo-memory/.venv/Scripts/python.exe")
RM_PKG = Path("C:/Users/User/source/repos/repo-memory/repo_memory")
RM_WRAP = Path("C:/Users/User/source/repos/repo-memory/launch_wrapper.py")

# Guard apparatus (gate r5 finding 1): prevention of mid-FAIL direct writes lives in the
# guard; DETECTION of cross-session tampering lives here. (r7 MEDIUM fix: the tamper
# baseline is the GIT-HEAD OBJECT - `git show HEAD:<rel>` - NOT the working tree. The
# pre-r7 design pinned working-tree bytes, so a legitimate UNCOMMITTED apparatus edit
# plus any ledger re-run at the same HEAD (the grounding hook re-fires on resume/clear/
# compact) raised a sticky FALSE tamper that even outlived reverting the edit, because
# the baseline row had been rewritten to the post-edit bytes; the only exits were moving
# HEAD or deleting the ledger. Now: same HEAD + different HEAD-OBJECT bytes = tamper
# (that is git-history/.git surgery - stays STICKY until HEAD moves); working-tree
# divergence from HEAD is the informational APPARATUS DIRTY row - uncommitted apparatus
# edits are DISPLAYED in every payload, never a FAIL, matching the protocol's own
# "dirty git is NOT a failing" semantics. Honest trade-off, recorded here: an
# uncommitted working-tree edit made BETWEEN sessions is no longer a blocking alarm -
# it is a visible DIRTY row in every grounding payload for the owner to judge; the
# guard remains the prevention layer for harness-surface writes.)
APPARATUS = (
    "tools/zcode_grounding.ps1",
    "tools/zcode_repo_guards.ps1",
    "tools/zcode_jcm_guard.ps1",   # gate round 2026-10-18 r4 F1: wired hooks are apparatus
    "tools/zcode_jcm_mark.ps1",
    "tools/repo_health/health_ledger.py",
    "tools/repo_health/log_external.py",
    "tools/repo_health/repos.json",
    "tools/repo_health/summary_ingest.py",
    "tools/repo_health/work_summary.py",
    "tools/propagate_global_rules.py",
    ".zcode/config.json",
    "_git_do.py",
)

STATE_FILES = ("AGENT_STATE.md", "AGENT_PROTOCOL.md", "AGENT_ALMANAC.md", "AGENTS.md", "CLAUDE.md")

# Aggregate budget (gate r2 E: the grounding hook dies at its window and would take the
# WHOLE payload with it; N repos x 2 git calls must never sum past the window). Remaining
# repos are marked budget-skipped and reported, never silently dropped. (gate r3 LOW: an
# EMPTY env value must not kill the module at import - parse defensively. r8 MEDIUM: the
# default is 20 because the window must also hold the apparatus phase (git calls at a 1s
# per-call timeout, skipped entirely past the deadline) and the ingest child. gate round
# 2026-10-18 r8C: the wired era is the 75s hook window + 30s ingest (config timeoutMs
# 75000; 2026-10-17 budget fix) with 12 registry rows: default 20, clamp 30 -
# 20 + ~6s overshoot + ~11s apparatus + 30s ingest + overhead stays inside 75s.)
def _budget_s() -> float:
    raw = (os.environ.get("REPO_HEALTH_BUDGET") or "").strip() or "20"
    try:
        val = float(raw)
        # r9 LOW: a malformed value (including nan, which != itself, and inf) falls back
        # to the DOCUMENTED 20s default - never the stale 25.0, never an unbounded
        # deadline. gate round 2026-10-18 r8C: values above 30 are clamped - the loop
        # shares the hook's wired 75s window (config timeoutMs 75000; raised 45 -> 75
        # with the 2026-10-17 ingest fix) with the apparatus phase (~11s) and the ingest
        # child (30s): 30 + ~6s overshoot + ~11s + 30s + process overhead fits 75s.
        if math.isfinite(val):
            return max(1.0, min(val, 30.0))
    except ValueError:
        pass
    return 20.0


BUDGET_S = _budget_s()


# r43 F1 (gate_20261016-052513): git honors refs/replace/* by default - a local
# `git replace <apparatus-blob> <pristine>` would make `git show HEAD:<rel>` feed the
# tamper baseline substituted bytes. GATE-REPLACEREF-BLIND doctrine (manifest 864efe4):
# every git subprocess carries GIT_NO_REPLACE_OBJECTS=1; MERGED env, PATH survives.
_GIT_ENV = {**os.environ, "GIT_NO_REPLACE_OBJECTS": "1"}


def _git(path: Path, args: list, timeout: int = 3):
    try:
        r = subprocess.run(["git", "-C", str(path)] + args,
                           capture_output=True, text=True, timeout=timeout, env=_GIT_ENV)
        return r.stdout.strip() if r.returncode == 0 else None
    except Exception:
        return None


def _git_bytes(path: Path, args: list, timeout: int = 3):
    """Binary-safe git capture (r7: `git show HEAD:<rel>` must hash the blob verbatim -
    text=True would translate CRLF and silently change the baseline hash)."""
    try:
        r = subprocess.run(["git", "-C", str(path)] + args,
                           capture_output=True, timeout=timeout, env=_GIT_ENV)
        return r.stdout if r.returncode == 0 else None
    except Exception:
        return None


def assess(entry: dict) -> dict:
    name, path = entry["name"], Path(entry["path"])
    out = {"name": name, "path": str(path)}
    if not path.is_dir():
        out["status"] = "missing"
        out["exists"] = False
        return out
    out["exists"] = True
    out["git"] = (path / ".git").exists()
    if out["git"]:
        st = _git(path, ["status", "--porcelain"])
        out["dirty_files"] = len(st.splitlines()) if st is not None else None
        cs = _git(path, ["log", "-1", "--format=%cs"])
        if cs:
            try:
                y, m, d = (int(x) for x in cs.split("-"))
                out["last_commit_days"] = (date.today() - date(y, m, d)).days
            except ValueError:
                pass
    # r7 LOW fix: state files live at the repo root OR under docs/ (the grounding hook's
    # canonical is docs\AGENT_STATE.md; root-only probing misreported the current repo).
    out["state_file"] = next(
        (loc for f in STATE_FILES for loc in (f, "docs/" + f) if (path / loc).exists()), None)
    store = entry.get("store")
    out["store"] = ("present" if Path(store).exists() else "MISSING") if store else "n/a"
    out["status"] = "ok" if (out["git"] and out["state_file"]) else "degraded"
    return out


def assess_current(cur: dict) -> tuple:
    """Failing = session-critical IN-REPO infrastructure missing. Dirty git is NOT a
    failing. (r54 F2: SIBLING-repo store infrastructure - the repo-memory venv/package/
    wrapper and the store path - degrades to WARNINGS, never the guard-arming fail
    list: repo-memory sits outside curRoot and venv/clone/pip are not remediation-
    shaped, so the pre-r54 FAIL was uncleearable in-band (the r40 hard-brick class);
    every store consumer already fails open - ingest prints unavailable, log_external
    degrades - so the display note is the honest signal.) Returns (fails, warns)."""
    fails, warns = [], []
    repo = Path(cur["path"])
    for rel, label in (
        ("tools/zcode_grounding.ps1", "grounding hook script"),
        ("tools/zcode_repo_guards.ps1", "G42 guard script"),
        ("docs/GLOBAL_MEMORY.md", "G-MEM file"),
        ("docs/GLOBAL_RULES.md", "rules canon"),
        ("_git_do.py", "commit gate driver"),
        ("tools/repo_health/health_ledger.py", "this ledger"),
    ):
        if not (repo / rel).exists():
            fails.append(f"{label} missing: {rel}")
    if not RM_VENV.exists():
        warns.append("repo-memory venv missing (store features degrade; not a failing)")
    if not RM_PKG.is_dir():
        warns.append("repo-memory package missing (store features degrade; not a failing)")
    if not RM_WRAP.is_file():
        warns.append("launch_wrapper.py missing (nexusmill-memory MCP mount degrades; not a failing)")
    sp = cur.get("store")
    if sp and not Path(sp).exists():
        warns.append("nexusmill memory store missing (store features degrade; not a failing)")
    return fails, warns


def _apparatus_state(cur: dict, deadline: float | None = None) -> tuple[dict, list, str]:
    """(r7 MEDIUM fix) Pin each apparatus file's GIT-HEAD object hash + report working-tree
    divergence as informational dirty labels. Never raises: per-file failures degrade to
    labels; git failures degrade to no-baseline (excluded from tamper comparison).
    (r8 MEDIUM fix: this phase runs INSIDE the hook's 45s window - past the assessment
    deadline it is SKIPPED entirely (late > wrong; the ledger re-records on the next
    run), and its git calls carry a 1s per-call timeout so the tail is bounded at ~11s
    even when the skip-check passes at the last moment.)"""
    repo = Path(cur["path"])
    if deadline is not None and time.time() > deadline:
        return {}, ["(apparatus check budget-skipped - repo assessment consumed the window)"], ""
    head_hashes = {}
    dirty = []
    for rel in APPARATUS:
        try:
            _wt_bytes = (repo / rel).read_bytes()
            wt = sha256(_wt_bytes).hexdigest()[:16]
        except Exception:
            wt = None
            _wt_bytes = None
        blob = _git_bytes(repo, ["show", f"HEAD:{rel}"], timeout=1)
        try:
            hh = sha256(blob).hexdigest()[:16] if blob is not None else None
        except Exception:
            hh = None
        head_hashes[rel] = hh
        if hh is None:
            label = "not-at-HEAD (new/untracked)" if wt is not None else "no-baseline (missing from disk, not at HEAD)"
        elif wt is None:
            label = "missing-from-disk"
        elif wt != hh:
            # r36 LOW: under core.autocrlf=true the checkout is CRLF while the blob is LF -
            # a byte-hash mismatch that is only an EOL difference must not burn down the
            # DIRTY display's signal with permanent false 'edited' rows.
            if _wt_bytes is not None and blob is not None and sha256(_wt_bytes.replace(b"\r\n", b"\n")).hexdigest()[:16] == hh:
                label = "eol-only (autocrlf)"
            else:
                label = "edited (uncommitted)"
        else:
            continue
        dirty.append(f"{rel} ({label})")
    head = ""
    h = _git(repo, ["rev-parse", "HEAD"], timeout=1)
    if h:
        head = h[:16]
    return head_hashes, dirty, head


def _tamper_failings(prev: dict, head_hashes: dict, head: str) -> list:
    """Same HEAD + different HEAD-OBJECT apparatus bytes = tamper (git-history/.git
    surgery). A legacy pre-r7 baseline (no apparatus_mode) never compares - it was keyed
    on working-tree bytes and re-recording under the new mode is the migration."""
    if not prev or prev.get("head") != head or head == "":
        return []
    if prev.get("apparatus_mode") != "head":
        return []
    out = []
    for rel, h in head_hashes.items():
        if h is None:
            continue
        ph = (prev.get("apparatus_head_hashes") or {}).get(rel)
        if ph is not None and ph != h:
            out.append(f"apparatus tamper (git object at unchanged HEAD rewritten): {rel}")
    return out


def _sticky_tamper(prev: dict, head: str) -> list:
    """r6 LOW: the alarm must not be erasable by rerunning the ledger - the flag is STICKY
    until git HEAD actually moves, and every detection appends to an append-only log.
    r7: mode-gated - a legacy (pre-r7, working-tree-keyed) flag drops on the next run
    instead of bricking the session; only mode-'head' flags persist."""
    sticky = prev.get("tamper_flag")
    if (sticky and sticky.get("head") and sticky.get("head") == head
            and prev.get("apparatus_mode") == "head"):
        files = ", ".join(sticky.get("files") or ["unknown"])
        return [f"apparatus tamper STICKY (HEAD {head} unchanged since flag): {files}"]
    return []


def _resolve_apparatus_record(prev: dict, head_hashes: dict, head: str) -> tuple[str, dict]:
    """(r9 MEDIUM fix) An UNMEASURABLE apparatus phase (budget skip, git unavailable) is a
    NO-OP on the tamper record: inherit prev's head + HEAD-pinned baseline. The r8 skip
    path returned head=''/empty hashes, which cleared a standing STICKY flag on the very
    next rerun and rewrote the ledger with an empty baseline - the following run then
    re-recorded the tampered HEAD objects as truth. Inheriting keeps the alarm armed (the
    sticky check fires against prev's own head) and the baseline intact for the next
    measurable run.
    (r11 MEDIUM fix) The no-op is PER-FILE too: a git-show timeout for one apparatus file
    while rev-parse still succeeds yields head != '' with hh=None - persisting that None
    overwrote a good baseline hash, and a later tamper at the unmoved HEAD then compared
    against nothing. Fresh-None entries inherit prev's hash for the SAME head only (a
    moved HEAD's hashes belong to different git objects - inheriting across heads would
    fabricate a baseline and raise false tamper)."""
    if head:
        same_head = prev.get("head") == head and prev.get("apparatus_mode") == "head"
        prev_hashes = prev.get("apparatus_head_hashes") if same_head else None
        if prev_hashes:
            head_hashes = {rel: (h if h is not None else prev_hashes.get(rel))
                           for rel, h in head_hashes.items()}
        return head, head_hashes
    return (prev.get("head") or ""), (prev.get("apparatus_head_hashes") or {})


def main() -> int:
    deadline = time.time() + BUDGET_S
    repos = []
    cur = None
    fails = []
    warns = []   # r54 F2: informational degradation rows (never arm the guard)
    try:
        reg = json.loads(REGISTRY.read_text(encoding="utf-8"))
        for e in reg["repos"]:
            if time.time() > deadline:
                row = {"name": e["name"], "path": e["path"], "status": "budget-skipped", "exists": False}
                repos.append(row)
                continue
            repos.append(assess(e))
        cur = next((e for e in reg["repos"] if e.get("current")), None)
        # r54 F2: sibling-repo store infra degrades to WARNINGS (see assess_current).
        if cur:
            _cf, _cw = assess_current(cur)
            fails.extend(_cf)
            warns.extend(_cw)
        else:
            fails.append("no current repo marked in repos.json")
    except Exception as exc:
        # r17 LOW: a malformed/missing registry must not leave a STALE ledger silently
        # governing the guard (a previously-PASS ledger stayed permissive while the engine
        # was dead, with no row reporting the outage). Fail CLOSED: the outage itself is a
        # current-repo failing -> remediation is the session's first task, by design.
        cur = None
        fails.append(f"health registry unreadable/malformed ({exc.__class__.__name__}: {exc})")
        repos = [{"name": "registry", "path": str(REGISTRY), "status": "missing",
                  "exists": False, "git": False, "state_file": None, "store": "n/a"}]

    head_hashes, dirty, head = _apparatus_state(cur, deadline) if cur else ({}, [], "")
    # gate round 2026-10-18 (port commit): a budget-SKIPPED apparatus check is not DIRTY
    # state - the skip note riding the dirty slot rendered "APPARATUS DIRTY (uncommitted
    # apparatus edits)" for edits that did not exist and hid that the tamper check did
    # not run. Split the two displays; the skip note string is the stable marker.
    apparatus_skipped = bool(dirty) and all(
        d.startswith("(apparatus check budget-skipped") for d in dirty)
    if apparatus_skipped:
        dirty = []
    prev = {}
    try:
        prev = json.loads(LEDGER.read_text(encoding="utf-8"))
    except Exception:
        pass
    if not isinstance(prev, dict):
        # r19 LOW: valid-JSON NON-OBJECT ledger content (null/[]/string - a hand edit or
        # an external overwrite) must not crash main() before the write, freezing the
        # guard on the stale file - same class the r17 fix closed for the registry.
        prev = {}
    if not isinstance(prev.get("apparatus_head_hashes"), dict):
        prev["apparatus_head_hashes"] = {}   # r22 LOW: nested shape guard, same class
    if not isinstance(prev.get("tamper_flag"), dict):
        prev["tamper_flag"] = None
    head, head_hashes = _resolve_apparatus_record(prev, head_hashes, head)
    tamper = _tamper_failings(prev, head_hashes, head)
    if not tamper:
        tamper = _sticky_tamper(prev, head)   # r6 LOW: alarm survives reruns until HEAD moves
    if tamper:
        # append-only evidence: the alarm itself cannot be erased by re-running the ledger
        try:
            files = [t.split(": ", 1)[1] for t in tamper if ": " in t] or ["unknown"]
            with (LEDGER_DIR / "tamper_log.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                    "head": head, "files": files}) + "\n")
        except Exception:
            pass
    fails.extend(tamper)
    current_fail = bool(fails)
    tamper_flag = {"head": head, "files": sorted({t.split(": ", 1)[1] for t in tamper if ": " in t})} if tamper else None

    ledger = {
        "generated": time.strftime("%Y-%m-%dT%H:%M:%S"),
        # gate round 2026-10-18 r8A (MEDIUM): an outage row (registry unreadable /
        # no current entry) must STILL name the repo that produced it - a null current
        # can never match the guard's own-name equality test, disarming G42 exactly in
        # the fail-closed state this module promises. HERE = <repo>/tools/repo_health.
        "current": cur["name"] if cur else HERE.parent.parent.name,
        "current_fail": current_fail,
        "current_failings": fails,
        "current_warnings": warns,
        "head": head,
        "apparatus_mode": "head",
        "apparatus_head_hashes": head_hashes,
        "apparatus_dirty": dirty,
        "apparatus_skipped": apparatus_skipped,
        "tamper_flag": tamper_flag,
        "repos": repos,
    }
    # r24/r27/r31/r34: ATOMIC write, PER-PID scratch name, BOUNDED RETRY, and a WHOLE-PATH
    # guard - concurrent reader handles (PermissionError) and any other persistence failure
    # (locked dir, ENOSPC) must not escape main(): the STALE ledger silently governing in
    # the unsafe direction is the hazard. On retry exhaustion the run still prints its
    # verdict (the display is the contract); persistence defers to the next run.
    _tmp = LEDGER.with_suffix(".json.%d.tmp" % os.getpid())
    _payload = json.dumps(ledger, indent=1)
    _persisted = False
    try:
        LEDGER_DIR.mkdir(parents=True, exist_ok=True)
        for _attempt in range(4):
            try:
                _tmp.write_text(_payload, encoding="utf-8")
                os.replace(_tmp, LEDGER)
                _persisted = True
                break
            except PermissionError:
                time.sleep(0.2)
    except OSError:
        # r34 LOW: any other persistence failure (locked dir, ENOSPC, sharing-violation
        # OSError) must not escape main() either - same unsafe-stale direction as r31.
        pass
    if not _persisted:
        try:
            _tmp.unlink(missing_ok=True)
        except OSError:
            pass

    L = [f"REPO HEALTH LEDGER - {len(repos)} registered repos - {ledger['generated']}"]
    for r in repos:
        if r["status"] == "missing":
            L.append(f"  [MISSING ] {r['name']:<22} path missing: {r['path']}")
            continue
        if r["status"] == "budget-skipped":
            L.append(f"  [SKIPPED ] {r['name']:<22} aggregate budget exhausted before assessment")
            continue
        d = r.get("dirty_files")
        lc = r.get("last_commit_days")
        L.append(
            f"  [{r['status'].upper():<8}] {r['name']:<22} "
            f"git={'y' if r['git'] else 'N'} "
            f"dirty={d if d is not None else '?'} "
            f"last_commit={str(lc) + 'd' if lc is not None else '?'} "
            f"store={r['store']} state={r['state_file'] or 'NONE'}"
        )
    if apparatus_skipped:
        L.append("  [NOTE    ] APPARATUS CHECK SKIPPED (budget exhausted before the apparatus")
        L.append("              phase - tamper detection DID NOT RUN this pass; not a failing;")
        L.append("              re-recorded on the next run):")
    if dirty:
        L.append("  [NOTE    ] APPARATUS DIRTY (uncommitted apparatus edits - informational,")
        L.append("              NOT a failing; displayed until committed):")
        L.extend("      - " + d for d in dirty)
    if warns:
        L.append("  [NOTE    ] STORE INFRA DEGRADED (informational, NOT a failing - the guard")
        L.append("              stays unarmed; store features fail open per consumer):")
        L.extend("      - " + w for w in warns)
    L.append(f"  ledger: {LEDGER}")
    if current_fail:
        L.append("!! CURRENT REPO HEALTH: FAIL - remediation is the FIRST task of this session.")
        L.append("!! zcode_repo_guards.ps1 denies outside-repo mutations and banners every")
        L.append("!! mutating call until the ledger clears. Failings:")
        L.extend("      - " + f for f in fails)
    else:
        L.append("CURRENT REPO: PASS (functional; other-repo rows are informational)")
    print("\n".join(L))
    return 1 if current_fail else 0


if __name__ == "__main__":
    sys.exit(main())
