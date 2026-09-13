"""Get file tree for a repository."""

import os
import time
from collections import Counter
from typing import Optional

from .. import config as _config
from ..storage import IndexStore, record_savings, estimate_savings, cost_avoided
from ._utils import load_repo_index_or_error

# Fallback used only when config is not yet loaded (e.g. tests that bypass main()).
_DEFAULT_MAX_FILES = 500


def get_file_tree(
    repo: str,
    path_prefix: str = "",
    include_summaries: bool = False,
    max_files: Optional[int] = None,
    storage_path: Optional[str] = None
) -> dict:
    """Get repository file tree, optionally filtered by path prefix.

    Args:
        repo: Repository identifier (owner/repo or just repo name)
        path_prefix: Optional path prefix to filter
        include_summaries: Include file-level summaries in tree nodes
        max_files: Maximum number of files to include (default 500).
            When the result would exceed this, the tree is truncated and
            a ``truncated`` flag + ``hint`` are included in the response.
            Use ``path_prefix`` to scope the query to a subdirectory.
        storage_path: Custom storage path

    Returns:
        Dict with hierarchical tree structure
    """
    start = time.perf_counter()

    # Resolve cap: per-call override → config → hardcoded fallback.
    # Project-overridable (#301): per-repo caps are sensible.
    if max_files is None:
        max_files = _config.get("file_tree_max_files", _DEFAULT_MAX_FILES, repo=repo)
    max_files = max(1, max_files)  # guard against 0 or negative

    index, error, _status = load_repo_index_or_error(repo, storage_path)
    if error:
        return error
    owner, name = index.owner, index.name

    # Filter files by prefix - at a path-segment boundary, so "src" does not
    # also return a sibling "src_other/" (a bare startswith did).
    prefix_norm = path_prefix.rstrip("/")
    if prefix_norm:
        all_files = [
            f for f in index.source_files
            if f == prefix_norm or f.startswith(prefix_norm + "/")
        ]
    else:
        all_files = list(index.source_files)

    if not all_files:
        return {
            "repo": f"{owner}/{name}",
            "path_prefix": path_prefix,
            "tree": []
        }

    total_files = len(all_files)
    truncated = total_files > max_files
    files = all_files[:max_files] if truncated else all_files

    # Build tree structure
    # The slice inside _build_tree must use the same normalised prefix as the
    # filter: with the raw "src//" it cut one character too many off every
    # relative path and silently merged files that then collided.
    tree = _build_tree(files, index, prefix_norm, include_summaries)

    elapsed = (time.perf_counter() - start) * 1000

    # Token savings: sum of raw file sizes vs compact tree response
    store2 = IndexStore(base_path=storage_path)
    raw_bytes = 0
    for f in files:
        try:
            _p = store2.content_path(owner, name, f, index)
            if _p is not None:
                raw_bytes += os.path.getsize(_p)
        except OSError:
            pass
    response_bytes = len(str(tree).encode())
    tokens_saved = estimate_savings(raw_bytes, response_bytes)
    total_saved = record_savings(tokens_saved, tool_name="get_file_tree")

    result = {
        "repo": f"{owner}/{name}",
        "path_prefix": path_prefix,
        "tree": tree,
        "_meta": {
            "timing_ms": round(elapsed, 1),
            "file_count": len(files),
            "tokens_saved": tokens_saved,
            "total_tokens_saved": total_saved,
            **cost_avoided(tokens_saved, total_saved),
        },
    }

    if truncated:
        result["truncated"] = True
        result["total_file_count"] = total_files
        result["hint"] = (
            f"Result capped at {max_files} of {total_files} files. "
            f"Use path_prefix to scope the query to a subdirectory, "
            f"or pass max_files={total_files} to retrieve the full tree."
        )

    return result


def _build_tree(files: list[str], index, path_prefix: str, include_summaries: bool = False) -> list[dict]:
    """Build nested tree from flat file list."""
    # Group files by directory
    root = {}
    symbol_counts = Counter(sym.get("file") for sym in index.symbols if sym.get("file"))

    prefix_norm = path_prefix.rstrip("/")
    for file_path in files:
        # Remove prefix for relative path (normalised, never the raw prefix)
        rel_path = file_path[len(prefix_norm):].lstrip("/") if prefix_norm else file_path
        parts = rel_path.split("/")

        # Navigate/create tree
        current = root
        for i, part in enumerate(parts):
            is_last = i == len(parts) - 1

            # A composed/overlay index can list a path as both a file and a
            # directory (one filesystem cannot). The directory wins: its
            # subtree carries more, and a KeyError took the whole tool down.
            if is_last:
                # File node
                existing = current.get(part)
                if existing is not None and existing.get("type") == "dir":
                    continue
                node = {
                    "path": file_path,
                    "type": "file",
                    "language": index.file_languages.get(file_path, ""),
                    "symbol_count": symbol_counts.get(file_path, 0),
                }
                if include_summaries:
                    node["summary"] = index.file_summaries.get(file_path, "")
                current[part] = node
            else:
                # Directory node
                existing = current.get(part)
                if existing is None or existing.get("type") != "dir":
                    current[part] = {"type": "dir", "children": {}}
                current = current[part]["children"]

    # Convert to list format
    return _dict_to_list(root)


def _dict_to_list(node_dict: dict) -> list[dict]:
    """Convert tree dict to list format."""
    result = []

    for name, node in sorted(node_dict.items()):
        if node.get("type") == "file":
            result.append(node)
        else:
            result.append({
                "path": name + "/",
                "type": "dir",
                "children": _dict_to_list(node.get("children", {}))
            })

    return result
