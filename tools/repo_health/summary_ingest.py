#!/usr/bin/env python
"""G44 forced-ingestion fetcher for the grounding hook (owner order 2026-10-15).

Reads the CURRENT repo's memory store, selects every summary row whose topic starts
with [HIGH], and prints them for injection into the SessionStart payload - so HIGH
summaries are ingested by the agent at every conversation start, enforced by wiring
rather than habit. Fail-open: any error prints a note and exits 0.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RM_ROOT = Path("C:/Users/User/source/repos/repo-memory")
RM_PY = RM_ROOT / ".venv" / "Scripts" / "python.exe"
CAP_CHARS = 3000
ROW_CAP = 50   # r36: 'every [HIGH]' - 10 silently capped; 50 + an explicit notice when reached


def main() -> int:
    try:
        reg = json.loads((HERE / "repos.json").read_text(encoding="utf-8"))
        cur = next((e for e in reg["repos"] if e.get("current")), None)
        if not cur or not cur.get("store"):
            print("FORCED INGESTION (G44): no current-repo store configured.")
            return 0
        rpc = "\n".join([
            '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"ingest","version":"0"}}}',
            '{"jsonrpc":"2.0","method":"notifications/initialized"}',
            '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"%s_memory_search","arguments":{"query":"[HIGH] summary","n":%d,"category":"summary"}}}' % (cur["name"].replace("-", "_").lower(), ROW_CAP),
        ])
        env = dict(os.environ)
        env.update({
            "PYTHONPATH": str(RM_ROOT),
            "REPO_MEMORY_NAME": cur["name"],
            "REPO_MEMORY_DB": cur["store"],
        })
        # r8 MEDIUM: this child runs synchronously INSIDE the grounding hook's budget
        # (after the health ledger's own budget) - TimeoutExpired falls to the fail-open
        # handler below (a missing ingestion must never take the payload with it).
        # 2026-10-17 budget fix, backported to the SOURCE twin 2026-10-18 after 3DPrinting
        # 15ae7fb proved it live: bound raised 8s -> 30s, hook window 45s -> 75s to match.
        # The server's eager torch import is MANDATED (lazy-load deadlocks FastMCP worker
        # threads on Windows - launch_wrapper.py docstring), and the OBSERVED time to first
        # JSON response is 8.4-10.4s (E:/repo-memory/_launch_diag.log, 2026-10-17), so the
        # old 8s bound failed EVERY session-start ingestion before the search even ran.
        # EV-230 (2026-10-18, caught on the colibri twin port): decode the server's UTF-8
        # stdout EXPLICITLY - text=True rides the locale codec (cp1252-strict on Windows
        # hosts without the UTF-8 system locale; this machine measures utf-8 via
        # getpreferredencoding, so the loss is latent here but live on cp1252 hosts), and
        # 0x8D-class UTF-8 continuation bytes (U+200D et al) then raise UnicodeDecodeError
        # inside communicate(), which the fail-open handler converts into a permanently
        # "unavailable" G44 ingestion.
        r = subprocess.run([str(RM_PY), "-B", "-m", "repo_memory.server"],
                           input=rpc, capture_output=True, encoding="utf-8",
                           errors="replace", env=env, timeout=30)
        # r46 MEDIUM: distinguish retrieval FAILURE from a genuinely-empty store - every
        # failure channel (non-zero exit, JSON-RPC error object, isError:true, empty
        # content, absent id:2 line) previously collapsed to text="" and printed the
        # AFFIRMATIVE "no HIGH-rated summaries on record" (the r36 vacuous-green class,
        # total-failure variant). Only a VALID id:2 result may claim the empty store.
        fail = None
        if r.returncode != 0:
            fail = "memory server exited rc=%d" % r.returncode
        text = None
        for line in r.stdout.splitlines():
            if line.startswith("{") and '"id":2' in line:
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if "error" in obj:
                    fail = "rpc error: %s" % (obj.get("error"),)
                    break
                res = obj.get("result") or {}
                if res.get("isError"):
                    fail = "tool error result"
                    break
                content = res.get("content") or []
                if not content or not isinstance(content[0], dict) or "text" not in content[0]:
                    fail = "empty rpc content"
                    break
                text = content[0].get("text", "")
        if fail is None and text is None:
            fail = "no id:2 response line (stdout=%r stderr=%r)" % (r.stdout[:120], r.stderr[:120])
        if fail is not None:
            print("FORCED INGESTION (G44): unavailable (%s)." % fail)
            return 0
        # rows render as '### N. <topic>' sections; keep the [HIGH]-rated ones
        # (r32 LOW: the rating badge must head the TOPIC - strip the store's 'N. ' index
        # prefix first, so a [LOW] title that merely MENTIONS '[HIGH]' cannot ride along)
        keep = []
        for sec in text.split("### ")[1:]:
            lines = sec.splitlines()
            head = lines[0] if lines else ""
            topic = re.sub(r"^\s*\d+\.\s*", "", head)
            if not topic.startswith("[HIGH]"):
                continue
            body = sec.strip()
            keep.append(body[:700])
        if not keep:
            base = "FORCED INGESTION (G44): no HIGH-rated summaries on record for this repo."
            # r56 F3: the cap signal must fire on the EMPTY branch too - a capped window
            # with zero [HIGH] rows silently skipped a HIGH row beyond it while the
            # payload asserted the affirmative empty claim.
            if len(text.split("### ")[1:]) >= ROW_CAP:
                base += "\n...(row cap reached - query the store for later [HIGH] rows)"
            print(base)
        else:
            out = "FORCED INGESTION (G44) - HIGH summaries, required context at session start:"
            out += "\n\n" + "\n\n".join(keep)
            if len(text.split("### ")[1:]) >= ROW_CAP:
                # r36: the 'every [HIGH]' contract needs a visible signal when the store
                # query itself was capped - silent partial ingestion is the vacuous-green
                # class this protocol exists to kill.
                out += "\n\n...(row cap reached - query the store for later [HIGH] rows)"
            if len(out) > CAP_CHARS:
                out = out[:CAP_CHARS] + "\n...(ingestion truncated - query the store for the rest)"
            print(out)
        return 0
    except Exception as exc:
        print(f"FORCED INGESTION (G44): unavailable ({exc}).")
        return 0


if __name__ == "__main__":
    sys.exit(main())
