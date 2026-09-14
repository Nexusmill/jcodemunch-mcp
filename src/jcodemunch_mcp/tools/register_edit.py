"""Register file edits to invalidate caches."""

import os
import time
import logging
from typing import Optional

from ..storage import IndexStore
from ._utils import index_status_to_tool_error, resolve_repo

_logger = logging.getLogger(__name__)


def register_edit(
    repo: str,
    file_paths: list[str],
    reindex: bool = False,
    storage_path: Optional[str] = None,
    _journal=None,  # For testing - inject journal
) -> dict:
    """Register file edits to invalidate caches.

    Call this after editing files to:
    1. Record the edit in the session journal
    2. Clear BM25 cache for the repo
    3. Invalidate search result cache for the repo

    Args:
        repo: Repository identifier.
        file_paths: List of file paths that were edited.
        reindex: If True, also reindex the files (calls index_file for each).
        storage_path: Custom storage path.

    Returns:
        Dict with registered count, invalidated_symbols, bm25_cache_cleared, and _meta;
        with ``reindex`` also ``reindexed`` (count) and ``reindex_errors``.

    Paths may be repo-relative or absolute. The symbol table is keyed by
    repo-relative path and ``index_file`` wants an absolute one, so each is
    resolved against the index's source_root for its own use: before this,
    a relative path invalidated the symbols but silently failed to reindex
    (index_file resolved it against the server's cwd), and an absolute path
    reindexed but invalidated nothing.
    """
    start = time.perf_counter()

    try:
        owner, name = resolve_repo(repo, storage_path)
    except ValueError as e:
        return {"error": str(e)}

    store = IndexStore(base_path=storage_path)
    index = store.load_index(owner, name)
    if not index:
        return index_status_to_tool_error(store.inspect_index(owner, name))

    # Get journal for recording
    if _journal is None:
        from .session_journal import get_journal
        journal = get_journal()
    else:
        journal = _journal

    # Record edits in journal
    for fp in file_paths:
        journal.record_edit(fp)

    # Resolve each path both ways against source_root (when the index has one)
    source_root = str(getattr(index, "source_root", "") or "")
    rel_paths: list[str] = []
    abs_paths: list[str] = []
    for fp in file_paths:
        norm = str(fp).replace("\\", "/")
        if os.path.isabs(norm) and source_root:
            try:
                rel = os.path.relpath(norm, source_root).replace("\\", "/")
            except ValueError:
                rel = norm  # different drive: keep as given
            rel_paths.append(rel)
            abs_paths.append(norm)
        else:
            rel_paths.append(norm)
            abs_paths.append(os.path.join(source_root, norm) if source_root and not os.path.isabs(norm) else norm)

    # Invalidate symbol tokens for edited files
    edited_set = set(rel_paths)
    invalidated_symbols = 0
    for sym in index.symbols:
        if sym.get("file") in edited_set:
            # Clear cached tokens
            sym.pop("_tokens", None)
            sym.pop("_tf", None)
            sym.pop("_dl", None)
            invalidated_symbols += 1

    # Clear BM25 cache (under the build lock so a concurrent cold build can't
    # interleave with the clear and leave stale entries, #370)
    _lock = getattr(index, "_bm25_lock", None)
    if _lock is not None:
        with _lock:
            index._bm25_cache.clear()
    else:
        index._bm25_cache.clear()
    bm25_cleared = True

    # Clear import name index
    index._import_name_index = None

    # Invalidate search result cache for this repo
    from .search_symbols import result_cache_invalidate_repo
    result_cache_invalidate_repo(f"{owner}/{name}")

    # Optionally reindex - by absolute path, and a failure is reported to the
    # caller, never only logged at debug.
    reindexed = 0
    reindex_errors: list[str] = []
    if reindex:
        from .index_file import index_file
        for fp, ap in zip(file_paths, abs_paths):
            try:
                out = index_file(path=ap, storage_path=storage_path)
            except Exception as e:  # noqa: BLE001
                out = {"success": False, "error": str(e)}
            if isinstance(out, dict) and out.get("success", not out.get("error")):
                reindexed += 1
            else:
                err = (out or {}).get("error", "unknown error") if isinstance(out, dict) else "unknown error"
                reindex_errors.append(f"{fp}: {err}")
                _logger.debug("Failed to reindex %s: %s", fp, err)

    elapsed = (time.perf_counter() - start) * 1000

    result = {
        "registered": len(file_paths),
        "invalidated_symbols": invalidated_symbols,
        "bm25_cache_cleared": bm25_cleared,
        "_meta": {
            "timing_ms": round(elapsed, 1),
        },
    }
    if reindex:
        result["reindexed"] = reindexed
        result["reindex_errors"] = reindex_errors
    return result
