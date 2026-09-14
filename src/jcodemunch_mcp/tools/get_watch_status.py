"""get_watch_status — surface watch-all state to agents.

Reports every locally-indexed repo the watch-all daemon would cover, each
repo's current reindex state (fresh / in-progress / stale / failing), and
the OS-level service status. Intended for agents to consult before relying
on a potentially stale index.

v1.106.0: also surfaces multi-process holder info. When another MCP server
(Claude Code + Cursor + Codex on the same repo) holds the watcher slot, the
``watcher_holder`` field reports {pid, client_id, started_at, age_seconds}
so the agent knows a parallel session is live and our watcher is intentionally
idle for this repo.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Optional

from ..reindex_state import get_reindex_status, has_any_reindex_state
from ..service_installer import service_status
from ..storage import process_locks
from ..watch_all import discover_local_repos

logger = logging.getLogger(__name__)


def _reindex_key(folder: str, storage_path: Optional[str]) -> str:
    """Resolve the reindex_state key a watch task registers for ``folder``.

    Watcher tasks key reindex_state by the repo_id (``local/<name>-<hash>``)
    that ``index_folder`` would use — NOT the folder path. Reading by folder
    path returned a phantom default state, so get_watch_status could never see a
    real reindex failure or crash (#353).

    Raises when identity resolution fails. It used to fall back to the folder
    path - a key nobody ever registered, which reads as the fresh-and-healthy
    default - so the one moment a crash-looping watcher was invisible again
    was the moment the git identity probe broke. The caller reports an
    unresolved key as unresolved, never as healthy.
    """
    from ..storage import IndexStore
    from ..path_map import parse_path_map, remap
    from ..watcher import _local_repo_id

    store = IndexStore(base_path=storage_path)
    return _local_repo_id(remap(folder, parse_path_map(), reverse=True), store=store)


def get_watch_status(storage_path: Optional[str] = None) -> dict:
    """Return a summary of watch-all coverage and health."""
    discovered = discover_local_repos(storage_path)
    repos_out = []
    any_stale = False
    any_in_progress = False
    any_failing = False
    any_watched_by_another_process = False
    any_unresolved = False
    my_pid = os.getpid()
    # get_reindex_status reads in-memory per-repo state. A process that never
    # tracked a reindex (notably a cold `list-repos` CLI) has none, so resolving
    # each folder's repo_id key — a git identity probe via _reindex_key — is pure
    # waste: one git subprocess per repo, which scaled list-repos to 60s+ on
    # many-repo hosts. Only pay that resolution when there's state to look up; a
    # process with no reindex state always returns the defaults below anyway.
    track_reindex = has_any_reindex_state()
    for folder in discovered:
        unresolved: Optional[str] = None
        status = {"index_stale": False, "reindex_in_progress": False, "stale_since_ms": None}
        if track_reindex:
            # reindex_state is keyed by the repo_id watcher._watch_single registers
            # (local/<name>-<hash>), not the folder path. Resolve the same key so a
            # failing/crash-looping watcher task is actually visible here (#353).
            try:
                status = get_reindex_status(_reindex_key(folder, storage_path))
            except Exception as exc:  # noqa: BLE001
                # No key, no lookup: reading the default state for a key nobody
                # registered is how a fatal watcher read as healthy. Say what
                # happened and count it as failing - an agent consulting this
                # before trusting an index must not read "fresh".
                logger.debug("Failed to resolve reindex key for %s", folder, exc_info=True)
                unresolved = f"{type(exc).__name__}: {exc}"
        entry = {
            "source_root": folder,
            "exists": Path(folder).is_dir(),
            **status,
        }
        if unresolved:
            entry["reindex_state_unresolved"] = True
            entry["reindex_error"] = f"watch state could not be resolved for this repo ({unresolved})"
            any_unresolved = True
        # Multi-process holder info: which process currently owns the watcher
        # slot for this folder. Holder == None means lock file is absent OR
        # holder PID is dead (stale lock — inspect() filters those out).
        holder = process_locks.inspect("watcher", folder, storage_path)
        if holder is not None and holder.pid != my_pid:
            entry["watched_by_another_process"] = True
            entry["watcher_holder"] = holder.as_dict()
            any_watched_by_another_process = True
        elif holder is not None:
            entry["watched_by_another_process"] = False
            entry["watcher_holder"] = holder.as_dict()  # us — still useful context
        if status.get("index_stale"):
            any_stale = True
        if status.get("reindex_in_progress"):
            any_in_progress = True
        if status.get("reindex_failures") or status.get("reindex_fatal") or unresolved:
            any_failing = True
        repos_out.append(entry)

    try:
        svc = service_status()
    except Exception as exc:
        logger.debug("service_status failed", exc_info=True)
        svc = {"active": False, "error": str(exc)}

    return {
        "service": svc,
        "repo_count": len(repos_out),
        "any_stale": any_stale,
        "any_in_progress": any_in_progress,
        "any_failing": any_failing,
        "any_watched_by_another_process": any_watched_by_another_process,
        "any_unresolved": any_unresolved,
        "repos": repos_out,
    }
