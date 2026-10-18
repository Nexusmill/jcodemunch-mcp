# zcode_repo_guards.ps1 - ZCode PreToolUse hook: G42 fail-arm + G43 cross-repo ledger
# (owner order 2026-10-15; gate rounds r1 2026-10-15-053306 and r2 2026-10-15-054732 remediated).
# Registered in .zcode/config.json PreToolUse, matcher
#   Write|Edit|Bash|mcp__plugin_universal-tools_universal-tools__(safe_write|safe_replace)
#
# Arm 1 (G42 - session health protocol): when tools/repo_health/health_ledger.py marks the
#   CURRENT repo failing (~/.zcode/health/ledger.json current_fail=true), mutating calls are
#   denied UNLESS remediation-shaped, LOCATION-KEYED on NORMALIZED paths (r1) with the current
#   root derived from repos.json, not a hardcoded substring (r2 B): Write/Edit/MCP-edit only
#   inside the current repo; Bash only with repo_health / grounding / adversary / _git_do /
#   git-commit / propagate markers AND no outside-repo target (r2). Harness surfaces
#   (repo-memory, .zcode, the ledger) are reachable mid-FAIL only through those auditable
#   chains - never a direct Write, on ANY tool surface including the MCP edit tools (r2 A).
#
# Arm 2 (G43 - cross-repo adjustment ledger): a MUTATION of an OUTSIDE repo (path under
#   source\repos\<other> or E:\AI\<other>, resolved per TOKEN/PATH - a harness reference
#   elsewhere in the command does not launder an outside target, r2 D) is denied until the
#   chain declares the adjustment log:
#   - Bash: pre-execution the hook can only verify INTENT - the chain must contain a
#     log_external.py invocation (r2 C: a success marker is unobservable before execution
#     and free-text forgeable; the POST-HOC AUDIT is the store row - detection, not
#     prevention, same honesty class as G39).
#   - Write/Edit/MCP-edit: payloads cannot carry intent, so a ONE-SHOT unlock: the deny
#     plants %TEMP%\zskill-gate\repo_mem_pending_<sid>.flag; log via log_external.py, then
#     retry - the flag is consumed by exactly one allowed call. OUTSIDE is the inverted
#     predicate (not-current AND not-harness AND not-temp), so traversals resolving outside
#     the policed trees still deny.
#   Exemptions are path-context scoped (harness repo roots, stores, and temp scratch).
#
# FAIL-OPEN BY DESIGN (same contract as zcode_jcm_guard.ps1): any error, missing input, or
# unparseable payload exits 0 - a broken guard must never block work.
# Escapes (owner's alone): ZSKILL_GATE_OFF=1.

param([string]$SessionId = "")
$ErrorActionPreference = "Stop"
try {
    $raw = [Console]::In.ReadToEnd()
    if (-not $raw) { exit 0 }
    $payload = $raw | ConvertFrom-Json

    $tool = [string]$payload.tool_name
    if ($env:ZSKILL_GATE_OFF -eq '1') { exit 0 }
    $isMcpEdit = ($tool -match 'safe_write$') -or ($tool -match 'safe_replace$')
    if ($tool -notin @("Write", "Edit", "Bash") -and -not $isMcpEdit) { exit 0 }

    $cwd = (Get-Location).Path

    # Current repo root from the registry (r2 B: not a hardcoded substring; fail-open default).
    # Ported 2026-10-18 for jcodemunch-mcp: the fallback default is THIS repo (the script's own
    # parent), not the Nexusmill original - the registry below normally wins anyway.
    $curRoot = Split-Path $PSScriptRoot -Parent
    $curName = ''
    try {
        $regPath = Join-Path $cwd 'tools\repo_health\repos.json'
        if (Test-Path -LiteralPath $regPath) {
            $reg = Get-Content -LiteralPath $regPath -Raw | ConvertFrom-Json
            $ce = @($reg.repos | Where-Object { $_.current }) | Select-Object -First 1
            if ($ce -and $ce.path) { $curRoot = [string]$ce.path; $curName = [string]$ce.name }
        }
    } catch { }
    # gate round 2026-10-18 r7 LOW: the registry-less fallback must also NAME the root -
    # an empty $curName silently disarms the fail-arm when cwd cannot see the registry.
    if (-not $curName) { $curName = Split-Path $curRoot -Leaf }
    $curRootL = $curRoot.Replace('/', '\').ToLower().TrimEnd('\')

    # ---- ledger state (G42) ----
    $fail = $false; $failings = ''
    $ledgerPath = Join-Path $env:USERPROFILE '.zcode\health\ledger.json'
    if (Test-Path -LiteralPath $ledgerPath) {
        try {
            $led = Get-Content -LiteralPath $ledgerPath -Raw | ConvertFrom-Json
            # Fleet-shared ledger: honor the verdict ONLY when it speaks for THIS repo -
            # a foreign session's grounding run (its own current repo) must neither arm
            # nor disarm this repo's guard (gate round 2026-10-18, port commit).
            if ($led.current_fail -and $curName -and ([string]$led.current -eq $curName)) { $fail = $true; $failings = [string]($led.current_failings -join '; ') }
        } catch { }
    }

    # ---- classification ----
    $isMutating = $false; $outside = $false; $inCurrent = $false; $paths = ''
    # Path-CONTEXT exemptions (r2 D): harness repo roots and stores only - a bare substring
    # anywhere in a path/command does not exempt (Tools/launch_wrapper_copy.py is NOT exempt).
    # r4 LOW: the .zcode exemption is ANCHORED to the harness home so another repo's
    # .zcode subtree is not silently exempt. r7 LOW: every alternative is ^-anchored
    # (harness-home-prefixed or drive-rooted) - a nested path that merely CONTAINS a
    # harness substring (...\Blink\vendor\source\repos\repo-memory\x.py) cannot exempt.
    $homeL = $env:USERPROFILE.Replace('/', '\').TrimEnd('\').ToLower()
    $exemptPath = ('^' + [regex]::Escape($homeL) + '[\\/]source[\\/]repos[\\/]repo-memory([\\/]|$)|^e:[\\/]repo-memory([\\/]|$)|' +
                   '^' + [regex]::Escape($homeL) + '[\\/]\.zcode([\\/]|$)' +
                   '|^' + [regex]::Escape($curRootL) + '[\\/]tools[\\/]repo_health([\\/]|$)')
    # r52: Win32-canonical form for MATCHING only (never execution): strip
    # segment-trailing dot/space runs. The run must follow a non-dot, non-separator
    # char - '..' traversal and leading dots are path SYNTAX, not decoration (the
    # r51 pattern admitted a separator and mangled 'Nexusmill/..' -> 'Nexusmill//').
    function Get-CanonicalPathText([string]$s) { return ($s -replace '([^.\s\\/])[. ]+([\\/]|$)', '$1$2') }
    if ($tool -ne 'Bash') {
        $isMutating = $true
        $inp = $payload.tool_input
        $p = [string]$inp.file_path
        if (-not $p -and $inp.arguments) { $p = [string]$inp.arguments.file_path }
        if (-not $p) { exit 0 }
        $isAbs = ($p -match '^[a-zA-Z]:[\\/]') -or ($p -match '^\\\\') -or ($p -match '^//') -or ($p -match '^/')
        if (-not $isAbs) { $p = Join-Path $cwd $p }
        try { $p = [IO.Path]::GetFullPath($p) } catch { }
        $pl = $p.ToLower().Replace('/', '\')
        # r51 F1: Win32 strips segment-trailing dots/spaces ('.zcode.\config.json'
        # materializes inside .zcode\) - normalize the same way before any comparison
        # (GUARD-FORGERY-BYPASS sibling fix, manifest 864efe4; the Write dotdir trigger
        # canonicalizes inside GetFullPath on this machine - the row pins the deny).
        $pl = Get-CanonicalPathText $pl
        $inCurrent = $pl.StartsWith($curRootL + '\')
        # OUTSIDE := not current repo AND not harness-exempt AND not scratch-temp (post-r2
        # probe: GetFullPath('...\repos\Nexusmill\..\..\Tools\evil.py') resolves to
        # '...\source\Tools\evil.py' - OUTSIDE the source\repos tree - so anchoring outside
        # detection on the repos tree leaves traversal gaps. The inverted predicate polices
        # every non-current, non-exempt path; Bash keeps the token-scan form).
        $tempExempt = ($pl -match '\\appdata\\local\\temp\\') -or ($pl -match '\\windows\\temp\\')
        if (-not $inCurrent -and ($pl -notmatch $exemptPath) -and (-not $tempExempt)) {
            $outside = $true; $paths = $p
        }
    }
    else {
        $cmd = [string]$payload.tool_input.command
        if (-not $cmd) { exit 0 }
        $blob = $cmd.ToLower()
        # Write-shape detection (r6: enumerated verbs missed redirect/sed -i/python -c/tee/
        # del/new-item/git state-changers - the guard did not even OBSERVE those mutations).
        # Broadened conservatively: a false "mutating" only routes the command INTO the
        # outside-token scan; in-repo commands still allow.
        # r13 MEDIUM: the enumeration missed the common aliases (copy/move/cpi/mi/ni/ri/rd/
        # rmdir/erase/md/mkdir/ac/xcopy/robocopy) and RELATIVE redirects (cd <outside> &&
        # echo x > f, > ../Blink/f) - such commands exited before BOTH arms, breaking the
        # r5 apparatus lock mid-FAIL and silently skipping the G43 token scan.
        # r23 MEDIUM: short alias verbs are COMMAND-POSITION anchored ((^|\s)verb\b) -
        # \bri\b etc. matched PATH COMPONENTS (/i18n/ri.py denied pure reads). git state
        # verbs require whitespace before the verb (git log docs/commit-x must not match).
        # r43 F2 MEDIUM: git state-changers extended in BOTH marker sets (branch/switch/
        # worktree/config/replace/revert/cherry-pick/gc/prune/add/notes/tag/update-ref/
        # symbolic-ref/reflog/fast-import/filter-branch/filter-repo) - outside-repo ref/
        # index/config surgery previously exited before both arms (GUARD-FORGERY-BYPASS
        # precedent: the sibling L2 guard already enumerates replace/fast-import).
        # r50 F1 MEDIUM: unlocalizable-body wrappers completed in BOTH marker sets -
        # pwsh/powershell -EncodedCommand (-enc/-encoded prefixes; the canonical
        # unlocalizable wrapper), python -m <module>, cmd /k - each previously missed
        # every alternative and exited before both arms (mid-FAIL one -EncodedCommand
        # call could delete tools/repo_health/** and permanently silence the fail-arm).
        $writeMarkers = '_safe_edit|_git_do|\bgit\b[^|;&\r\n]*\s(commit|clean|checkout|reset|stash|apply|restore|rebase|merge|push|pull|add|branch|switch|worktree|config|replace|revert|cherry-pick|gc|prune|notes|tag|update-ref|symbolic-ref|reflog|fast-import|filter-branch|filter-repo|clone|init)\b|(^|[\s;&])(cp|mv|rm|del|copy|move|cpi|mi|ni|ri|rd|rmdir|erase|md|mkdir|ac|xcopy|robocopy|ren|rni)\b|remove-item|copy-item|move-item|rename-item|set-content|add-content|out-file|new-item|\btee\b|\bsed\b[^|;&\r\n]*-i|\bpython[0-9.]*\b[^|;&\r\n]*\s+-(c|m)\b|\bpy\b[^|;&\r\n]*\s+-c\b|\bpython[0-9.]*\b[^|;&\r\n]*\s-(\s|$)|\b(node|deno|bun)\b[^|;&\r\n]*\s+(-e|--eval)\b|\b(perl|ruby)\b[^|;&\r\n]*\s+(-e)\b|\b(curl|wget)\b[^|;&\r\n]*\s+(-o|--output|-O\b)|\b(bash|sh|pwsh|powershell)\b[^|;&\r\n]*\s+-(c|lc|command|file)\b|\b(pwsh|powershell)\b[^|;&\r\n]*\s+-(enc|encoded|encodedcommand)\b|\bcmd\b[^|;&\r\n]*\s+/[ck]\b|(^|[\s;&])(python[0-9.]*|py)\b[^|;&\r\n]*\.py\b|(^|[\s;&])(node|deno|bun)\b[^|;&\r\n]*\.(js|mjs|cjs)\b|(^|[\s;&])(bash|sh)\b[^|;&\r\n]*\.(sh|bash)\b|(^|[\s;&])(powershell|pwsh)\b[^|;&\r\n]*\.ps1\b|(^|[\s;&])(tar|unzip|7z|rsync)\b|\bdd\b[^|;&\r\n]*\bof=|(^|[\s;&])(python[0-9.]*|py|bash|sh|node|deno|bun|powershell|pwsh)\s+[^\s;|&-]|>{1,2}\s*[^&\s|]|2>{1,2}\s*[^&\s|]|\$\(|`'
        # r15/r16 MEDIUM fixes: (1) marker matching runs on a QUOTE-STRIPPED command where
        # each quoted span becomes the placeholder word _QD_ (NOT a space - a quoted
        # redirect operand must still leave `> <word>` matching the redirect alternative,
        # r16 F1) - quoted spans are DATA (grep patterns like "rm"/"safe_write"); every
        # real write signal (verbs, redirect operators, git/python/sed/-c forms) lives in
        # UNQUOTED code. (2) shell wrappers (bash/sh/pwsh/powershell with -c/-lc/-Command/
        # -File, cmd /c) are markers AND all-targets - the quoted/external script they
        # execute cannot be localized, so every outside token in the chain is a target.
        $blobStripped = [regex]::Replace([regex]::Replace($blob, '"[^"]*"', ' _QD_ '), "'[^']*'", ' _QD_ ')
        # r44 F1: #-to-EOL comment spans strip from the DECLARATION surface (word-start #,
        # shell semantics) - marker texts inside a trailing comment or an echo argument
        # must never satisfy an intent check while writing no store row.
        $intentText = [regex]::Replace($blobStripped, '(^|\s)#[^\r\n]*', ' ')
        $isMutating = ($blobStripped -match $writeMarkers)
        if ($isMutating) {
            # Token-scoped outside detection (r2 D + r4 MEDIUM; r14 MEDIUM refinement):
            # an outside token counts as a MUTATION TARGET only when it is a write
            # DESTINATION - a redirect operand, the trailing path of a copy-class
            # segment - or the command carries an all-targets marker (deletion,
            # move-class verbs, git state changers, safe_write/_safe_edit/_git_do/
            # python -c/sed -i/dir-create) whose target cannot be localized. Marker
            # words appearing as DATA (a grep pattern like "safe_write") with only
            # read operands must not deny or demand a fabricated log row - G43 logs
            # ALTERATIONS, not reads (log_external.py's own contract).
            # r14b: safe_write/safe_replace removed from the BASH marker sets - they are
            # MCP tool names matched via tool_name (the Write/Edit path), never real Bash
            # commands; as command TEXT they are data (grep patterns, prose) and only
            # produced false denies. (^|\s)md\b - \bmd\b false-positives on every .md path.
            # r15: matched on $blobStripped (quoted data removed) + shell wrappers added -
            # a wrapper's quoted script cannot be localized, so wrappers are all-targets.
            # r20 MEDIUM: the CONTENT cmdlets (set-content/add-content/out-file) take their
            # destination as the FIRST operand (and via -Path/-FilePath flags), so the
            # trailing-word heuristic marks the PAYLOAD as destination and drops the path -
            # they are all-targets instead (conservative; copy-class keeps trailing logic).
            # r66 F1: the SCRIPT-FILE and positional-interpreter forms are ROUTING
            # markers ($writeMarkers - mid-FAIL defang protection) but NOT all-targets:
            # all-targets exists for UNLOCALIZABLE bodies (-c/-m/-e//c/EncodedCommand -
            # kept below); a visible positional operand after a script invocation is a
            # READ unless it is a write destination - classifying it otherwise denied
            # pure reads and forced FABRICATED adjustment rows (the R65-F1 harm,
            # generalized). The archive family stays all-targets (destinations are
            # flags, not positional).
            # r68 F2: an OUTSIDE SCRIPT PATH is the executed body (unlocalizable, the
            # -c principle) - a script-extension token under an INTERPRETER chain is a
            # target; non-interpreter chains (cp/mv file copies) keep the plain read
            # logic, and the harness gate tooling is exemptPath-carved.
            $hasInterp = ($blobStripped -match '(^|[\s;&])(python[0-9.]*|py|bash|sh|node|deno|bun|powershell|pwsh)\b')
            $allTargets = ($blobStripped -match '(^|[\s;&])(rm|del|ri|rd|rmdir|erase|mkdir|ac|ni|new-item|remove-item|mv|move|cpi|mi|move-item|robocopy|set-content|add-content|out-file|ren|rni|rename-item)\b|(^|[\s;&])md\b|\bgit\b[^|;&\r\n]*\s(commit|clean|checkout|reset|stash|apply|restore|rebase|merge|push|pull|add|branch|switch|worktree|config|replace|revert|cherry-pick|gc|prune|notes|tag|update-ref|symbolic-ref|reflog|fast-import|filter-branch|filter-repo|clone|init)\b|_safe_edit|_git_do|\bpython[0-9.]*\b[^|;&\r\n]*\s+-(c|m)\b|\bpy\b[^|;&\r\n]*\s+-c\b|\bpython[0-9.]*\b[^|;&\r\n]*\s-(\s|$)|\b(node|deno|bun)\b[^|;&\r\n]*\s+(-e|--eval)\b|\b(perl|ruby)\b[^|;&\r\n]*\s+(-e)\b|\b(curl|wget)\b[^|;&\r\n]*\s+(-o|--output|-O\b)|\b(bash|sh|pwsh|powershell)\b[^|;&\r\n]*\s+-(c|lc|command|file)\b|\b(pwsh|powershell)\b[^|;&\r\n]*\s+-(enc|encoded|encodedcommand)\b|\bcmd\b[^|;&\r\n]*\s+/[ck]\b|(^|[\s;&])(tar|unzip|7z|rsync)\b|\bdd\b[^|;&\r\n]*\bof=|\bsed\b[^|;&\r\n]*-i|\$\(|`')
            $destRaw = @{}
            foreach ($d in [regex]::Matches($cmd, '(?:>{1,2}|2>{1,2})\s*("[^"]+"|''[^'']+''|[a-zA-Z]:[\\/][^\s;|&"''<>]+|[^\s;|&]+)')) {
                $destRaw[(Get-CanonicalPathText $d.Groups[1].Value.Trim('"').Trim(''''))] = $true
            }
            $copyVerb = '(?:\bcp\b|\bcopy\b|\btee\b|copy-item|\brobocopy\b|\bxcopy\b|\bclone\b)'
            foreach ($seg in ($cmd -split '[#|;&\r\n]+')) {
                # r41b: '#' starts a comment in the shell - words after it are not operands
                # (the trailing '# log_external.py' became the copy 'destination').
                # 'copy' inside a quoted commit message made the heuristic capture the whole
                # message as a "destination", which then exempted the span from the data rule.
                $segStripped = [regex]::Replace([regex]::Replace($seg, '"[^"]*"', ' _QD_ '), "'[^']*'", ' _QD_ ')
                if ($segStripped -match $copyVerb) {
                    # destination = the LAST non-flag word of the segment (cp src dst; with a
                    # relative dst the only ABS token is the SOURCE - marking it denied reads).
                    # r22: quote-aware tokenization (Split(' ') broke "my file.py" apart).
                    # r36: Windows /switches are flags too (xcopy src dst /E /Y made the
                    # switches displace the destination -> the outside write read as a read).
                    $words = @([regex]::Matches($seg, '"[^"]+"|''[^'']+''|[^\s]+') | ForEach-Object { $_.Value } |
                               Where-Object { $_ -ne '' -and -not $_.StartsWith('-') -and -not $_.StartsWith('/') })
                    if ($words.Count -ge 2) { $destRaw[(Get-CanonicalPathText $words[$words.Count - 1].Trim('"').Trim(''''))] = $true }
                }
            }
            $toks = @([regex]::Matches($cmd, '[a-zA-Z]:[\\/][^\s;|&"''<>#]+'))
            # r22 MEDIUM: quoted absolute paths are whole tokens (a space inside the quotes
            # truncated the token at the space, so the destRaw key never matched and the
            # outside write was dropped as a read operand).
            $toks += [regex]::Matches($cmd, '"[a-zA-Z]:[\\/][^"]+"')
            # r65 F1: work_summary's --repos operands are READ-ONLY lookup keys (which
            # store to write the summary to), not mutation targets - the documented
            # 'work_summary.py --repos <outside>' form was denied and the only remedy
            # would FABRICATE an adjustment row for a repo the command never alters.
            # Scoped to segments naming work_summary.py so the flag cannot launder an
            # unrelated command's target.
            $lookupKeys = @()
            foreach ($ws in [regex]::Matches($cmd, '(?i)work_summary\.py[^|;&\r\n]*')) {
                foreach ($lk in [regex]::Matches($ws.Value, '(?i)--repos[= ]?("[^"]+"|''[^'']+''|[^\s;|&]+)')) {
                    $lookupKeys += [pscustomobject]@{ Index = $ws.Index + $lk.Groups[1].Index; Length = $lk.Groups[1].Length }
                }
            }
            # r21 MEDIUM: relative dot-dot tokens are WHOLE whitespace-delimited tokens
            # containing a .. SEGMENT - the old unanchored match started at the `..` and
            # discarded the prefix (src/../docs/temp resolved as ../docs/temp -> a phantom
            # outside target inside the repos tree, denying in-repo mutations).
            foreach ($m2 in [regex]::Matches($cmd, '[^\s;|&"''<>#]+')) {
                if ($m2.Value -match '^[a-zA-Z]:') { continue }  # absolute tokens handled above
                if ($m2.Value -match '(^|[\\/])\.\.([\\/]|$)') { $toks += $m2 }
            }
            # r39 MEDIUM: quoted spans are DATA here too - a commit message citing another
            # repo's absolute path must not become an outside TARGET (the token scan ran on
            # raw text; the r28/r35 principle is now wired into it). Spans that are write
            # destinations or executed code are exempt from the exemption (real targets).
            # r43 F3: py -c and cmd /c bodies are EXECUTED CODE here too (the guard's own
            # marker sets declare both wrappers all-targets; they must not read as data).
            $quoteSpans = [regex]::Matches($cmd, '"[^"]*"|''[^'']*''')
            $codeSpans = @()
            foreach ($cs in [regex]::Matches($cmd, '(?i)(python|py|bash|sh|pwsh|powershell|node|deno|bun|perl|ruby|cmd)[^|;&\r\n]*\s+(-c|-e|--eval|-lc|-command|-file|/[ck])\s+("[^"]*"|''[^'']*'')')) {
                $codeSpans += $cs.Groups[3]
            }
            # r58 F2: double-quoted command-substitution spans are EXECUTED CODE here
            # too - their tokens are targets, not data; single quotes do not expand.
            foreach ($ss in $quoteSpans) {
                if ($ss.Value.StartsWith('"') -and ($ss.Value -match '\$\(|`')) { $codeSpans += $ss }
            }
            foreach ($m in $toks) {
                $isLookup2 = $false
                foreach ($lk in $lookupKeys) {
                    if ($m.Index -ge $lk.Index -and $m.Index -lt ($lk.Index + $lk.Length)) { $isLookup2 = $true; break }
                }
                if ($isLookup2) { continue }
                $tv = $m.Value.Trim('"')  # quoted-token form (r22)
                # r51 F1: strip Win32-canonicalized trailing dots/spaces BEFORE
                # resolution - the exempt path 'repo-memory./x' missed its exemption
                $tv = Get-CanonicalPathText $tv
                $rt = $null
                if ($tv -match '^[a-zA-Z]:[\\/]') {
                    try { $rt = [IO.Path]::GetFullPath($tv).ToLower().Replace('/', '\') } catch { }
                }
                else {
                    try { $rt = [IO.Path]::GetFullPath((Join-Path $cwd $tv)).ToLower().Replace('/', '\') } catch { }
                }
                if (-not $rt) { $rt = $tv.ToLower().Replace('/', '\') }
                # r39: skip tokens inside DATA quote spans (not code spans, not destinations)
                $inData = $false
                foreach ($q in $quoteSpans) {
                    if ($m.Index -ge $q.Index -and $m.Index -lt ($q.Index + $q.Length)) {
                        $isCode2 = $false
                        foreach ($cs3 in $codeSpans) {
                            if ($cs3.Index -le $q.Index -and ($cs3.Index + $cs3.Length) -ge ($q.Index + $q.Length)) { $isCode2 = $true; break }
                        }
                        # r47 F1: under an ALL-TARGETS chain a quoted span whose content
                        # IS a single absolute path (no whitespace) is the verb's OPERAND,
                        # not prose - the r39 data rule exempted it before the $allTargets
                        # rescue could fire (rm "C:/.../Blink/x.py" ran unaudited).
                        $isPath2 = $false
                        if ($allTargets) {
                            # r53 F1: the operand test is the DRIVE-ROOTED anchor, not
                            # absence of whitespace - 'mkdir "C:/.../new dir"' died as
                            # data under the r47 no-space requirement while its unquoted
                            # twin denied; prose starting with a word stays data.
                            $qc = Get-CanonicalPathText $q.Value.Trim('"').Trim('''')
                            if ($qc -match '^[a-zA-Z]:[\\/].+') { $isPath2 = $true }
                            # r57 F1: the RELATIVE twin - a quoted span whose canonical
                            # content STARTS with a .. segment is the operand ('rm
                            # "../Blink/x.py"' died as data while the unquoted twin
                            # denied; prose stays data - words before the .. mean the
                            # span cannot be the operand itself).
                            elseif ($qc -match '^(\.[\\/])*\.\.([\\/]|$)') { $isPath2 = $true }
                        }
                        if (-not $isCode2 -and -not $isPath2 -and -not $destRaw.ContainsKey((Get-CanonicalPathText $q.Value.Trim('"').Trim('''')))) { $inData = $true }
                        break
                    }
                }
                if ($inData) { continue }
                if (($rt -eq $curRootL) -or ($rt.StartsWith($curRootL + '\'))) { continue }
                if ($rt -match $exemptPath) { continue }
                # r69 F2: the gate-tool carve is READ-SCOPED - a Bash interpreter
                # chain may invoke the gate tooling without a log row, but writes to
                # the gate's own source (Write/MCP or destructive verbs, which set
                # allTargets) stay fully policed. LITERAL path: the battery sandbox
                # replaces USERPROFILE (the r52 vacuous-row lesson).
                if ($tool -eq 'Bash' -and -not $allTargets -and $rt -match '^c:[\\/]users[\\/]user[\\/]source[\\/]repos[\\/]tools[\\/]adversary-gate([\\/]|$)') { continue }
                if (-not $allTargets -and (-not $hasInterp -or $tv -notmatch '\.(py|ps1|js|mjs|cjs|sh|bash)$') -and -not $destRaw.ContainsKey($tv)) { continue }  # read operand - r68 F2 amendment: interpreter chains treat outside SCRIPT paths as executed bodies
                if (($rt -match 'source[\\]repos([\\/]|$)') -or ($rt -match '^e:[\\]ai([\\/]|$)')) {
                    $outside = $true; $paths = $m.Value; break
                }
            }
            # r16 F2: cd-arming is a SEGMENT-INITIAL scan on the RAW command (a quoted
            # operand survives here; a quoted "cd" is DATA and cannot start a segment's
            # command position) - `cd <outside-repo> && <relative write>` targets the
            # outside repo through paths the token scan cannot resolve, so it arms
            # $outside directly for any mutating chain.
            if (-not $outside) {
                foreach ($seg in ($cmd -split '[#|;&\r\n]+')) {
                    $cdo = [regex]::Match($seg.ToLower(), '^\s*(?:cd|set-location)\s+("[^"]+"|''[^'']+''|[a-zA-Z]:[\\/][^\s;|&]+|[^\s;|&]+)')
                    if (-not $cdo.Success) { continue }
                    $cv = $cdo.Groups[1].Value.Trim('"').Trim('''')
                    # r51 F1: Win32-canonical trailing dots/spaces stripped pre-resolution
                    $cv = Get-CanonicalPathText $cv
                    $cvr = $null
                    if ($cv -match '^[a-zA-Z]:[\\/]') {
                        try { $cvr = [IO.Path]::GetFullPath($cv).ToLower().Replace('/', '\') } catch { }
                    } else {
                        try { $cvr = [IO.Path]::GetFullPath((Join-Path $cwd $cv)).ToLower().Replace('/', '\') } catch { }
                    }
                    if (-not $cvr) { continue }
                    if (($cvr -eq $curRootL) -or ($cvr.StartsWith($curRootL + '\'))) { continue }
                    if ($cvr -match $exemptPath) { continue }
                    # r17 MEDIUM: ([\\/]|$) - the policed TREE ROOT itself (no trailing
                    # separator) is outside; requiring one let `cd .. && rm -rf Blink`
                    # and `rm -rf .../source/repos` bypass the arm entirely.
                    if (($cvr -match 'source[\\]repos([\\/]|$)') -or ($cvr -match '^e:[\\]ai([\\/]|$)')) {
                        $outside = $true; $paths = $cv; break
                    }
                }
            }
        }
    }
    if (-not $isMutating) { exit 0 }

    # ---- G42 fail-arm (r1/r2: location-keyed on normalized paths; outside targets always denied;
    # r5 finding 1: the GUARD APPARATUS itself is not directly writable mid-FAIL - the fail-locked
    # agent cannot defang the guard, relocate the current repo via repos.json, or rewrite the
    # ledger's dependencies through Write/Edit/MCP. Apparatus fixes go through Bash+marker chains
    # (auditable); cross-session tamper is DETECTED by the ledger's HEAD-pinned apparatus hashes.)
    if ($fail) {
        # r34/r40: parity with the Bash arm's $apparatusTxt - .zcode/** (not just
        # config.json), .adversary/**, and _git_do.py (the gate driver itself - it was
        # writable mid-FAIL while being sanctioned to INVOKE: rewrite-then-invoke defeated
        # the gate) are in-repo harness state; direct Write/Edit/MCP to them is never
        # remediation.
        # r64 F1 (HIGH): tools/propagate_global_rules.py is remediation-SANCTIONED
        # (remMarker arm 2) yet was absent from this blocklist - Write-plant +
        # sanctioned-invoke = the _git_do r40 rewrite-then-invoke class; legit edits
        # to the real file ride the confined git-restore repair route.
        $apparatus = 'zcode_repo_guards\.ps1$|zcode_grounding\.ps1$|zcode_jcm_(guard|mark)\.ps1$|repo_health[\\/]|\.zcode[\\/]|\.adversary[\\/]|_git_do\.py$|propagate_global_rules\.py$'
        $directApparatus = ($tool -ne 'Bash') -and ($pl -match $apparatus)
        # r23 MEDIUM: Bash remediation markers are INVOCATION SHAPES (python <script>.py),
        # not raw substrings - a trailing "# repo_health" comment used to unlock a
        # python -c ledger rewrite. AND a Bash chain whose tokens hit the guard's own
        # state (ledger.json, .zcode/config.json, .adversary, the repo-memory package)
        # is NEVER remediation - the sanctioned tools rewrite those themselves, no
        # legitimate chain addresses them directly.
        $bashApparatusHit = $false
        if ($tool -eq 'Bash' -and $isMutating) {
            # r25/r26 MEDIUM: the apparatus lock scans RAW COMMAND TEXT for apparatus-shaped
            # paths (relative AND absolute spellings) with ONE exemption - the token directly
            # after `python` (the sanctioned invocation itself). Delete/move/rename/sed of a
            # RELATIVE apparatus path contributed no token and no destination key, so the
            # guard was defangable mid-FAIL behind a sanctioned-invocation prefix.
            # r33 MEDIUM: (?i) - Windows paths are case-insensitive and the .NET static
            # Matches() used here is case-SENSITIVE by default ('Tools/repo_health' and
            # '.ZCODE' evaded every alternative while the -match gate stayed insensitive).
            # The bare-word 'tools' terminator also accepts a path separator ('tools\').
            $apparatusTxt = '(?i)(tools[\\/]repo_health([\\/]|$)|tools[\\/]zcode_(repo_guards|grounding|jcm_guard|jcm_mark)\.ps1|(^|[\s;&]|\.[\\/])tools([\\/]|[\s;|&]|$)|\.zcode([\\/]|$)|\.adversary([\\/]|$)|repo_memory([\\/]|$)|(^|[\s;&])_git_do\.py)'
            # r28/r29 MEDIUM: quoted spans are DATA (r15 principle) - a commit message
            # containing the word 'tools' false-denied the sanctioned git commit shape.
            # BUT (r28) a quoted span that IS a write destination (captured in $destRaw)
            # is a real target, AND (r29) a quoted span that is EXECUTED CODE - the body
            # of python -c / a shell wrapper - is NOT data: the wrapper principle says
            # such bodies cannot be localized, so every apparatus match inside them hits.
            # r43 F3: the interpreter set is UNIFIED with the G43 scan (py, cmd /c, and
            # the node/deno/bun/perl/ruby forms this narrower set also lacked).
            $quoteSpans = [regex]::Matches($cmd, '"[^"]*"|''[^'']*''')
            $codeSpans = @()
            foreach ($cs in [regex]::Matches($cmd, '(?i)(python|py|bash|sh|pwsh|powershell|node|deno|bun|perl|ruby|cmd)[^|;&\r\n]*\s+(-c|-e|--eval|-lc|-command|-file|/[ck])\s+("[^"]*"|''[^'']*'')')) {
                $codeSpans += $cs.Groups[3]
            }
            # r58 F2: double-quoted command-substitution spans are EXECUTED CODE
            # ($(..)/backtick expand before the command runs) - they join the code
            # spans so the r51 content pass sees them; single quotes do not expand.
            foreach ($ss in $quoteSpans) {
                if ($ss.Value.StartsWith('"') -and ($ss.Value -match '\$\(|`')) { $codeSpans += $ss }
            }
            # r35 MEDIUM: a quoted span whose CONTENT carries an apparatus PATH is never
            # prose (commit messages do not contain tools/zcode_repo_guards.ps1) - a
            # quoted rm/move target must hit even though it contributes no destRaw key.
            # The bare-word 'tools' alternative is excluded here (prose CAN contain it).
            $apparatusPathOnly = '(?i)(tools[\\/]repo_health([\\/]|$)|tools[\\/]zcode_(repo_guards|grounding|jcm_guard|jcm_mark)\.ps1|\.zcode([\\/]|$)|\.adversary([\\/]|$)|repo_memory([\\/]|$))'
            # r47 LOW + r58 F1/F2: git's message-bearing flags -m/-am/-em/-qm and
            # --message make the following quoted span a MESSAGE - but a DOUBLE-quoted
            # span containing $( or a backtick is EXECUTED CODE (bash expands it before
            # the command runs), never prose: it is skipped here and joins the code
            # spans below (single-quoted spans do not expand and stay messages).
            $msgSpans = @()
            foreach ($mm in [regex]::Matches($cmd, '(?i)(?:-[aeq]?m|--message)[=\s]*("[^"]*"|''[^'']*'')')) {
                if ($mm.Groups[1].Value.StartsWith('"') -and ($mm.Groups[1].Value -match '\$\(|`')) { continue }
                $msgSpans += $mm.Groups[1]
            }
            foreach ($am in [regex]::Matches($cmd, $apparatusTxt)) {
                $inQ = $false
                foreach ($q in $quoteSpans) {
                    if ($am.Index -ge $q.Index -and $am.Index -lt ($q.Index + $q.Length)) {
                        $isCode = $false
                        foreach ($cs2 in $codeSpans) {
                            if ($cs2.Index -le $q.Index -and ($cs2.Index + $cs2.Length) -ge ($q.Index + $q.Length)) { $isCode = $true; break }
                        }
                        if (-not $isCode) {
                            $qt = Get-CanonicalPathText $q.Value.Trim('"').Trim('''')
                            $isMsg2 = $false
                            foreach ($ms2 in $msgSpans) {
                                if ($ms2.Index -eq $q.Index) { $isMsg2 = $true; break }
                            }
                            if ($isMsg2 -or -not ($destRaw.ContainsKey($qt) -or ($qt -match $apparatusPathOnly))) { $inQ = $true }  # data: a message, or not a destination/path
                        }
                        break
                    }
                }
                if ($inQ) { continue }
                $pre = $cmd.Substring(0, $am.Index).TrimEnd().Trim('"').Trim('''').TrimEnd()  # r65 F3: a quoted operand leaves its opening quote in the prefix
                if ($pre -match '(?i)(python[0-9.]*|py)(\s+-[^\s;|&]+)*([\\/]|\s+[^\s;|&]*[\\/])?$') { continue }  # r55 F1 + r60 F2: the invoked script itself, ANY interpreter spelling (py/pythonN) with flags, ANY path spelling (bare relative, or a path PREFIX ending in a separator - 'python evil.py' has no trailing separator and is NOT an invocation prefix)
                $bashApparatusHit = $true; break
            }
            # r45 F1: the raw-text scan cannot see QUOTED targets - the ([\\/]|$)
            # terminators never hold before a closing quote, so mid-FAIL
            # 'rm -rf "tools/repo_health"' / 'rm -rf "tools"' rode a sanctioned-
            # invocation prefix and deleted the apparatus. Second pass (r35 content
            # rule, extended to bare/prefixed apparatus DIRECTORIES): a quoted span
            # whose trimmed content IS an apparatus path or dir is a target, never
            # prose - commit messages are not exactly "tools" or "tools/...".
            foreach ($q in $quoteSpans) {
                $isMsg3 = $false
                foreach ($ms3 in $msgSpans) {
                    if ($ms3.Index -eq $q.Index) { $isMsg3 = $true; break }
                }
                if ($isMsg3) { continue }
                # r65 F3: a quoted span that IS the sanctioned invocation's operand
                # (its prefix ends the invocation: interpreter + optional flags +
                # optional path prefix) is the invoked script itself - the same
                # exemption the raw scan's $pre grants; 'python evil.py "<apparatus>'
                # has no separator-terminated prefix and stays a hit.
                $preQ = $cmd.Substring(0, $q.Index).TrimEnd()
                if ($preQ -match '(?i)(python[0-9.]*|py)(\s+-[^\s;|&]+)*([\\/]|\s+[^\s;|&]*[\\/])?$') { continue }
                $qt2 = Get-CanonicalPathText $q.Value.Trim('"').Trim('''')
                if (($qt2 -match $apparatusPathOnly) -or
                    ($qt2 -match '^(\.[\\/])?(tools|\.zcode|\.adversary|repo_memory)([\\/].*)?$')) {
                    $bashApparatusHit = $true; break
                }
            }
            # r51 F2: interpreter BODIES are executed code (r29 principle) - an
            # apparatus path named INSIDE a python -c / wrapper body hits even when
            # quote-adjacent in the raw scan (rmtree('.zcode') evaded every boundary
            # class; the pass above requires the span to BE the path, code embeds it).
            foreach ($cs4 in $codeSpans) {
                $ct = Get-CanonicalPathText $cs4.Value.Trim('"').Trim('''')
                if ($ct -match $apparatusPathOnly) { $bashApparatusHit = $true; break }
                if ($ct -match '(^|[\s(''"])(tools|\.zcode|\.adversary|repo_memory)([\\/'')\s]|$)') { $bashApparatusHit = $true; break }
            }
        }
        # r23/r27/r40/r42: invocation shapes ONLY, PLUS the sanctioned REPAIR route -
        # CONFINED (r42): every segment must be a git restore/checkout that names HEAD
        # explicitly (index restores are poisonable mid-FAIL, HEAD~N downgrades the guard
        # to weaker revisions, and a repair verb in a mixed chain must not neutralize
        # apparatus hits elsewhere in that chain). Restoring HEAD bytes cannot defang
        # the guard below its committed state.
        # r56 F1 (HIGH): remediation identity is ROOT/DIRECTORY-anchored, never a bare
        # basename - the r55 basename arms blessed PLANTED copies (Write adversary_gate.py
        # + python adversary_gate.py = the two-call defang). Sanctioned: the repo_health
        # directory (any spelling), tools/propagate_global_rules.py or _git_do.py at
        # command position (optional ./), and the curRoot-anchored absolute spellings
        # ($intentText is lowercased, matching $curRootL). adversary_gate.py loses its
        # basename arms entirely (its real location is outside curRoot and was always
        # denied by the outside check; the gate rides _git_do.py).
        $curRootE = ([regex]::Escape($curRootL) -replace '\\\\', '[\\/]')
        $remMarker = ('(^|[\s;&])(?:python[0-9.]*|py)\b(?:\s+-[^\s;|&]+)*\s+([^\s;|&]*[\\/])?tools[\\/]repo_health[\\/][^\s;|&./\\]*\.py\b' +
                      '|(^|[\s;&])(?:python[0-9.]*|py)\b(?:\s+-[^\s;|&]+)*\s+(\./)?(tools[\\/]propagate_global_rules\.py|_git_do\.py)\b' +
                      '|(^|[\s;&])(?:python[0-9.]*|py)\b(?:\s+-[^\s;|&]+)*\s+[^\s;|&]*' + $curRootE + '[\\/](tools[\\/]propagate_global_rules\.py|_git_do\.py)\b' +
                      '|\bgit\b[^|;&\r\n]*\s(commit|restore|checkout)\b')
        $gitRepair = $false
        if ($blobStripped -match '\bgit\b[^|;&\r\n]*\s(restore|checkout)\b') {
            $allRepair = $true
            foreach ($rseg in ($intentText -split '[|;&\r\n]+')) {  # r62: comment-stripped surface - the raw split made a trailing comment a non-repair segment and denied the sanctioned repair
                $rt = $rseg.Trim()
                if ($rt -eq '') { continue }
                if ($rt -match '(?i)^git\b[^|]*\s(restore|checkout)\b' -and $rt -match '(?i)(--source=|-s\s+)head(\s|$)|head\s+--') { continue }
                # r49 F1: head\b accepted HEAD~N/^/@/: (word boundary holds before
                # non-word chars) - the repair route downgraded the apparatus to older
                # revisions; only the EXACT head revision (whitespace/segment end)
                # is a sanctioned repair.
                $allRepair = $false; break
            }
            $gitRepair = $allRepair
        }
        # r51 F2: the remediation grant is PER-SEGMENT - 'git commit' anywhere in the
        # chain used to declare the WHOLE chain remediation ('git commit -m x &&
        # python -c "rmtree(.zcode)"' deleted the apparatus mid-FAIL through the
        # sanctioned shape). cd/set-location segments are neutral (the sanctioned
        # cd-then-invoke shape).
        # r65 F3 + r67 F2 + r70 F2: strip comments OUTSIDE QUOTES ONLY (a char scan
        # tracking quote state - a space-preceded '#' INSIDE a quoted span, 'see #42',
        # is data; the regex strip ate everything from it to EOL and voided the
        # per-segment test, allowing 'git commit -m "see #42" && rm -rf x'); then lift
        # a quoted span's CONTENT only when operator-free (a script path) - prose
        # keeps its boundary, substitution spans stay collapsed.
        $liftSrc = ([string]$cmd).ToLower()
        $sb = [System.Text.StringBuilder]::new()
        $inQ = [char]0
        $prev = [char]0
        $cut = $false
        foreach ($ch in $liftSrc.ToCharArray()) {
            if ($cut) {
                if ($ch -eq "`n") { $cut = $false; [void]$sb.Append($ch); $prev = $ch } else { [void]$sb.Append(' ') }
                continue
            }
            if ($inQ -ne [char]0) {
                [void]$sb.Append($ch)
                if ($ch -eq $inQ) { $inQ = [char]0 }
                $prev = $ch
                continue
            }
            if ($ch -eq '"' -or $ch -eq "'") { $inQ = $ch; [void]$sb.Append($ch); $prev = $ch; continue }
            if ($ch -eq '#' -and ($prev -eq [char]0 -or [char]::IsWhiteSpace($prev))) { $cut = $true; [void]$sb.Append(' '); $prev = $ch; continue }
            [void]$sb.Append($ch)
            $prev = $ch
        }
        $liftText = [regex]::Replace($sb.ToString(), '"[^"]*"|''[^'']*''', {
            param($mm)
            $inner = $mm.Value.Trim('"').Trim('''')
            if ($inner -match '[|;&()$`\r\n]') { ' _QD_ ' } else { $inner }
        })
        $allRem = $true
        foreach ($rseg2 in ($liftText -split '[|;&\r\n]+')) {
            if ($rseg2.Trim() -eq '' -or $rseg2 -match '(?i)^\s*(cd|set-location)\s') { continue }
            # r69 F1 (HIGH): an UNQUOTED substitution in a segment is invisible code -
            # the segment is not a sanctioned shape no matter what precedes it
            # ('git commit -m $(rm -rf tools)' was allRem-blessed; quoted spans are
            # collapsed to _QD_ by the lift, so legitimate messages still pass).
            if ($rseg2 -match '\$\(|`') { $allRem = $false; break }
            if ($rseg2 -notmatch $remMarker) { $allRem = $false; break }
        }
        # r56 F2: the r42/r49 repair confinement is TEXT-keyed - a path-less
        # 'git checkout HEAD~20' spelled no apparatus text, so $bashApparatusHit stayed
        # false, the confinement never ran, and a whole-tree downgrade was ALLOWED
        # (and TRUSTED - the next ledger run re-records the older objects as the fresh
        # baseline). ANY repair verb in the chain now requires the confinement.
        $hasRepairVerb = ($blobStripped -match '\bgit\b[^|;&\r\n]*\s(restore|checkout)\b')
        $repairOk = (-not $hasRepairVerb) -or $gitRepair
        $remediation = (-not $directApparatus -and $repairOk -and (-not $bashApparatusHit -or $gitRepair)) -and (
            (($tool -ne 'Bash') -and $inCurrent) -or
            (($tool -eq 'Bash') -and (-not $outside) -and
             $allRem))
        if (-not $remediation) {
            $reason = @"
BLOCKED by G42 (session health protocol): the CURRENT repo is FAILING - remediation first.
Current failings: $failings
Allowed while failing: Write/Edit (incl. safe_write/safe_replace) INSIDE this repo, Bash
chains INVOKING the sanctioned tools (python tools/repo_health/*.py |
_git_do.py | propagate_global_rules.py | git commit), and git restore/checkout (the
sanctioned APPARATUS REPAIR - it restores committed, gate-cleared bytes) - with no
outside-repo target and no direct write to the guard's own state (ledger.json / .zcode
config / .adversary / repo-memory package / _git_do.py - the sanctioned tools rewrite
those themselves).
Re-run python tools/repo_health/health_ledger.py to clear the ledger.
"@
            $out = @{ hookSpecificOutput = @{ hookEventName = "PreToolUse"; permissionDecision = "deny"; permissionDecisionReason = $reason } }
            $out | ConvertTo-Json -Depth 6 -Compress
            exit 0
        }
        exit 0
    }

    # ---- G43 cross-repo arm (current repo healthy) ----
    if (-not $outside) { exit 0 }

    if ($tool -eq 'Bash') {
        # INTENT verification (r2 C; r41: the DECLARATION must be an INVOCATION SHAPE on the
        # quote-stripped text - a trailing '# log_external.py' comment or quoted literal used
        # to satisfy the bare filename check and unlock unlogged outside mutations): the
        # store row written by the invoked call is the post-hoc audit (detection class -
        # prevention is not claimed for hand-typed commands).
        # r44 F1 MEDIUM: the declaration must be a SEGMENT-INITIAL invocation on the
        # comment-stripped text - '# python .../log_external.py' in a trailing comment
        # and 'echo python .../log_external.py ; <outside mutation>' both matched the
        # r41 shape and exited 0 with no store row.
        $declared = $false
        foreach ($iseg in ($intentText -split '[|;&\r\n]+')) {
            if ($iseg -match '^\s*([^\s;|&]*[\\/])?(python[0-9.]*|py)(\.exe)?\b(\s+-[^\s;|&]+)*\s+[^\s;|&]*log_external\.py') { $declared = $true; break }  # r61+r71: any interpreter spelling (abs path/.exe/flags) - the abs-spelling chain was denied live during the docket append
        }
        if ($declared) { exit 0 }
        $reason = @"
BLOCKED by G43 (cross-repo adjustment ledger): this command mutates an OUTSIDE repo
($paths) without a declared adjustment log. Include in the SAME chain:
  python tools/repo_health/log_external.py --repo-path <target-repo-root> --topic "<what changed>" --decision "<the adjustment>" --rationale "<why>"
The store row that call writes is the audit trail. Owner escape: ZSKILL_GATE_OFF=1.
"@
        $out = @{ hookSpecificOutput = @{ hookEventName = "PreToolUse"; permissionDecision = "deny"; permissionDecisionReason = $reason } }
        $out | ConvertTo-Json -Depth 6 -Compress
        exit 0
    }

    # Write/Edit/MCP-edit: one-shot unlock - first deny plants the flag, log, retry consumes it.
    # (gate r3 LOW: the flag is TARGET-BOUND via a path hash, so a stale nosession flag from an
    # abandoned deny cannot unlock a different repo's edit in another session.)
    $sid = if ($SessionId) { $SessionId } else { [string]$payload.session_id }
    if (-not $sid -or $sid -eq '${CLAUDE_SESSION_ID}') { $sid = "nosession" }
    $ph = 0
    foreach ($c in $paths.ToCharArray()) { $ph = (($ph * 31) + [int]$c) % 32003 }
    $flag = Join-Path $env:TEMP ("zskill-gate\repo_mem_pending_" + ($sid -replace '[^A-Za-z0-9_\-]', '_') + "_" + $ph + ".flag")
    if (Test-Path -LiteralPath $flag) {
        Remove-Item -LiteralPath $flag -ErrorAction SilentlyContinue
        exit 0
    }
    try {
        New-Item -ItemType Directory -Force -Path (Split-Path $flag) | Out-Null
        Set-Content -LiteralPath $flag -Value $paths -ErrorAction Stop
    } catch { }
    $reason = @"
BLOCKED by G43 (cross-repo adjustment ledger): this edit targets an OUTSIDE repo ($paths).
1) Log the adjustment FIRST:
  python tools/repo_health/log_external.py --repo-path <target-repo-root> --topic "<what changed>" --decision "<the adjustment>" --rationale "<why>"
2) Retry this exact edit - the one-shot unlock (planted by this deny) allows ONE call.
The store row is the audit trail; hand-typed evasion is a canon violation (detection, not
prevention, is claimed). Owner escape: ZSKILL_GATE_OFF=1.
"@
    $out = @{ hookSpecificOutput = @{ hookEventName = "PreToolUse"; permissionDecision = "deny"; permissionDecisionReason = $reason } }
    $out | ConvertTo-Json -Depth 6 -Compress
    exit 0
}
catch {
    exit 0   # fail open - never block on a guard bug
}
