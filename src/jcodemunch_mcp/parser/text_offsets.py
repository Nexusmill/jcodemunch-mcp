"""Map indexes into a decoded ``str`` back to byte offsets in the source bytes.

Regex-based extractors run over ``source_bytes.decode("utf-8")`` and get
CHARACTER indexes from ``m.start()``; ``Symbol.byte_offset`` is read back by
``get_symbol_content`` as a BYTE offset into the file. The two agree only while
everything before the index is ASCII — one multi-byte character in an earlier
comment shifts every later offset (and the byte-indexed line table with it).
"""

from __future__ import annotations


class CharToByte:
    """Incremental char-index → UTF-8 byte-offset converter.

    Amortised O(n) over a sequence of non-decreasing indexes (the order regex
    matches arrive in); a smaller index restarts the scan from the beginning.

    Text decoded with ``errors="replace"`` re-encodes an undecodable byte as
    the 3-byte U+FFFD, so offsets after invalid UTF-8 are best-effort.
    """

    __slots__ = ("_text", "_char", "_byte")

    def __init__(self, text: str) -> None:
        self._text = text
        self._char = 0
        self._byte = 0

    def __call__(self, char_index: int) -> int:
        if char_index < self._char:
            self._char = 0
            self._byte = 0
        if char_index > self._char:
            self._byte += len(self._text[self._char:char_index].encode("utf-8"))
            self._char = char_index
        return self._byte
