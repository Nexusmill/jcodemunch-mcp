"""Build symbol tree hierarchy for file outlines."""

from dataclasses import dataclass, field
from typing import Optional

from .symbols import Symbol


@dataclass
class SymbolNode:
    """A node in the symbol tree with children."""
    symbol: Symbol
    children: list["SymbolNode"] = field(default_factory=list)


def build_symbol_tree(symbols: list[Symbol]) -> list[SymbolNode]:
    """Build a hierarchical tree from flat symbol list.
    
    Methods become children of their parent classes.
    Returns top-level symbols (classes and standalone functions).
    """
    # Create a map of symbol ID to node
    node_map = {s.id: SymbolNode(symbol=s) for s in symbols}
    
    # Build parent-child relationships
    roots = []
    for symbol in symbols:
        node = node_map[symbol.id]
        # A parent chain that loops back (a symbol that is its own ancestor,
        # or two symbols naming each other) used to attach every node in the
        # loop under another and reach no root: the whole loop vanished from
        # the outline, silently. A cyclic link is broken at the node that
        # closes it, which becomes a root instead.
        if (
            symbol.parent
            and symbol.parent in node_map
            and not _closes_a_cycle(symbol.id, symbol.parent, node_map)
        ):
            parent_node = node_map[symbol.parent]
            parent_node.children.append(node)
        else:
            roots.append(node)
    
    return roots


def _closes_a_cycle(symbol_id: str, parent_id: str, node_map: dict) -> bool:
    """True if linking ``symbol_id`` under ``parent_id`` would create a cycle.

    Walks the raw ``.parent`` chain upward from ``parent_id``: reaching
    ``symbol_id`` again is a direct cycle; reaching a node already visited is
    a cycle further up that this link would join. Either way the caller makes
    ``symbol_id`` a root instead of dropping it.
    """
    seen: set[str] = set()
    current: Optional[str] = parent_id
    while current is not None and current in node_map:
        if current == symbol_id or current in seen:
            return True
        seen.add(current)
        current = node_map[current].symbol.parent or None
    return False


def flatten_tree(nodes: list[SymbolNode], depth: int = 0) -> list[tuple[Symbol, int]]:
    """Flatten symbol tree with depth information.
    
    Returns list of (symbol, depth) tuples for indentation.
    """
    result = []
    for node in nodes:
        result.append((node.symbol, depth))
        result.extend(flatten_tree(node.children, depth + 1))
    return result
