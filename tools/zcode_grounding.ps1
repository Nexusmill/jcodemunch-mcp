# jcodemunch-mcp ZCode SessionStart grounding hook (ported 2026-10-18 from the Nexusmill
# apparatus, owner order: fully arm this repo zcode-side). Twin of Nexusmill
# tools/zcode_grounding.ps1 (via the 3DPrinting port pattern): re-injects the hard grounding
# rules + health ledger + forced HIGH summaries + the AGENT_STATE snapshot into context at
# every session start (startup / resume / clear / compact) so a compaction cannot leave the
# agent a blank slate. Registered in this repo's .zcode/config.json under
# hooks.events.SessionStart. The additionalContext payload keeps the Claude-compatible
# hookSpecificOutput shape the ZCode hook runner accepts, and is \uXXXX-escaped to pure ASCII
# (Windows PowerShell 5.1 writes stdout in the OEM console code page; a non-ASCII payload can
# arrive JSON-illegal - HOOK-JSON-CODEPAGE, 2026-09-03). AGENT_STATE_JCM overrides the state
# path (tests).

$ErrorActionPreference = 'SilentlyContinue'
$repo  = Split-Path $PSScriptRoot -Parent
$state = Join-Path $repo 'docs\AGENT_STATE.md'
if ($env:AGENT_STATE_JCM) { $state = $env:AGENT_STATE_JCM }

$directive = @"
JCODEMUNCH-MCP SESSION GROUNDING (auto-injected by .zcode/config.json SessionStart hook).
You are in the jcodemunch-mcp repo ($repo) on ZCode - the source repo of the jCodemunch
code-retrieval MCP server itself (a heavily diverged fork of jgravelle/jcodemunch-mcp).
Do NOT act as a blank slate or re-derive known facts.
HARD RULES: (1) docs/AGENT_STATE.md is the repo state file - read it before any task and
WRITE decisions back to it as they happen (snapshot below; open the file for the full state).
(2) docs/GLOBAL_RULES.md (G1-G44 canon) and docs/GLOBAL_MEMORY.md are COPIES - the canonical
masters live in Nexusmill/docs/ (G34); Read GLOBAL_MEMORY.md before mutating work. docs/ is
GITIGNORED in this repo: the canon copies and the state file are LOCAL-ONLY and never
published. (3) Commit via plain git - the adversary review gate (G39) fires AUTOMATICALLY
through git config hooks on every commit (externally reviewed, notarized); never --no-verify.
_git_do.py is the layer-1 driver (its scratch _commit_msg.txt/_git_out.txt/_git_notary_pending are gitignored).
(4) jCodemunch FIRST for code search (G6) - this repo IS jCodemunch, use its own tools:
mcp__plugin_jcodemunch_jcodemunch__search_symbols / search_text / get_symbol_source /
get_file_outline (resolve_repo by path; indexed as phantom-man/jcodemunch-mcp); Read only
right before editing a located file. The tracked AGENTS.md carries the full policy.
(5) The G38 skill gate is LIVE: harness Edit/Write on tracked code files is denied - use
mcp__plugin_universal-tools_universal-tools__safe_write / safe_replace (G8); the first source
edit needs a process entry skill; after a failure signal, systematic-debugging or
colibri-review; commits need verification-before-completion after the last source edit.
(6) Memory: the repo's semantic store is PRIMARY (jcodemunch_mcp-memory MCP /
E:/repo-memory/jcodemunch_mcp; CLI fallback via the repo-memory package; .md memory files are
the offline backup - owner order 2026-09-19, G40). Look for a store and use it before
re-deriving anything. (7) The push remote github.com/Nexusmill/jcodemunch-mcp is PUBLIC
(fork of a public upstream; owner ruling 2026-10-18: repo contents publishable) - private
canon and machine-local material stay under gitignored docs/ ONLY; re-check what a commit
stages in a fork shared with upstream merges.
The multi-repo HEALTH LEDGER + forced HIGH summaries follow immediately (owner order
2026-10-16: stats visible at payload start); the AGENT_STATE START-HERE snapshot is LAST.
"@

$ctx = $directive

# ---- Multi-repo health protocol (G42, owner order 2026-10-15) ----
# Assess every repo registered in tools/repo_health/repos.json and display the ledgers.
# The ledger text itself carries the verdict: "CURRENT REPO: PASS" (informational display)
# or "!! CURRENT REPO HEALTH: FAIL" (remediation first - zcode_repo_guards.ps1 enforces;
# persistent state in ~/.zcode/health/ledger.json). Fail-open: a broken ledger run must
# never break grounding.
$healthTool = Join-Path $repo 'tools\repo_health\health_ledger.py'
if (Test-Path $healthTool) {
    $hout = @()
    try { $hout = @(& python -B $healthTool 2>$null) } catch { $hout = @('(health ledger run failed: ' + $_.Exception.Message + ')') }
    if (-not $hout) { $hout = @('(health_ledger.py produced no output)') }
    $health = ($hout -join "`n")
    if ($health.Length -gt 4200) {
        $health = $health.Substring(0, 4200)
        # never end the slice on a lone high surrogate (the ASCII emitter escapes each
        # UTF-16 unit alone; a slice ending on a high surrogate would emit an unpaired
        # \udXXX escape into the payload)
        $lastCode = [int][char]$health[$health.Length - 1]
        if ($lastCode -ge 0xD800 -and $lastCode -le 0xDBFF) { $health = $health.Substring(0, $health.Length - 1) }
        $health = $health + "`n...(ledger truncated - run tools/repo_health/health_ledger.py directly)"
    }
    $ctx = $ctx + "`n`n" + $health
}

# ---- Forced HIGH-summary ingestion (G44, owner order 2026-10-15) ----
# Every [HIGH]-rated work summary in the CURRENT repo's store is injected into the
# payload so the agent ingests it at session start - enforced by wiring, not habit.
# Fail-open: a broken ingestion must never break grounding.
$ingestTool = Join-Path $repo 'tools\repo_health\summary_ingest.py'
if (Test-Path $ingestTool) {
    $iout = @()
    try { $iout = @(& python -B $ingestTool 2>$null) } catch { $iout = @('(summary ingestion failed: ' + $_.Exception.Message + ')') }
    if (-not $iout) { $iout = @('(summary_ingest.py produced no output)') }
    $ing = ($iout -join "`n")
    if ($ing.Length -gt 3200) {
        $ing = $ing.Substring(0, 3200)
        # same lone-high-surrogate hazard + fix as the two sibling slices above
        $lastCode = [int][char]$ing[$ing.Length - 1]
        if ($lastCode -ge 0xD800 -and $lastCode -le 0xDBFF) { $ing = $ing.Substring(0, $ing.Length - 1) }
        $ing = $ing + "`n...(ingestion truncated)"
    }
    $ctx = $ctx + "`n`n" + $ing
}

# ---- AGENT_STATE snapshot LAST, inside a total-payload budget (owner order 2026-10-16) ----
# The health ledgers + forced HIGH summaries ride FIRST (the display contract); the snapshot
# is appended last and gets whatever remains of the 10000-char payload budget. The newest
# blocks sit at the top of AGENT_STATE.md, so trimming the slice tail loses the OLDEST state -
# the least lossy cut.
$snapHeader = 'Current START-HERE snapshot from docs/AGENT_STATE.md follows:'
$cap = 10000 - $ctx.Length - $snapHeader.Length - 6
if ($cap -lt 200) { $cap = 200 }
$snapshot = ''
if (Test-Path $state) {
    $raw = Get-Content -Path $state -Raw -Encoding UTF8
    # PS 5.1 quirk: Get-Content -Raw returns $null on a ZERO-byte file (and on a transient
    # read failure); $null.Substring would terminate past SilentlyContinue
    if (-not $raw) { $raw = '' }
    $take = [Math]::Min($cap, $raw.Length)
    $willMark = $raw.Length -gt $take
    if ($willMark) { $take = [Math]::Max(200, $take - 74) }  # room for the marker line below
    $snapshot = $raw.Substring(0, $take)
    # never end the slice on a lone high surrogate (an astral char straddling the boundary):
    # the escape would emit an unpaired \udXXX that breaks UTF-8 consumers downstream
    if ($snapshot.Length -gt 0) {
        $lastCode = [int][char]$snapshot[$snapshot.Length - 1]
        if ($lastCode -ge 0xD800 -and $lastCode -le 0xDBFF) { $snapshot = $snapshot.Substring(0, $snapshot.Length - 1) }
    }
    $snapshot = $snapshot.TrimEnd()
    if ($willMark) {
        $snapshot += "`n...[snapshot truncated - read docs/AGENT_STATE.md for the full state]"
    }
} else {
    $snapshot = '(docs/AGENT_STATE.md not found - read it directly.)'
}
$ctx = $ctx + "`n`n" + $snapHeader + "`n`n" + $snapshot

$payload = [ordered]@{
    hookSpecificOutput = [ordered]@{
        hookEventName     = 'SessionStart'
        additionalContext = $ctx
    }
}
$json = $payload | ConvertTo-Json -Depth 5 -Compress

# Pure-ASCII emission: \uXXXX-escape every UTF-16 code unit outside printable ASCII (each half of
# a surrogate pair separately - valid JSON), so no console code page can corrupt the payload.
$ascii = [regex]::Replace($json, '[^\x20-\x7E]', [System.Text.RegularExpressions.MatchEvaluator]{
    param($m) '\u{0:x4}' -f [int][char]$m.Value })
Write-Output $ascii
