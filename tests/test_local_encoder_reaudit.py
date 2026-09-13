"""local_encoder: a tokenizer that stalls on one long token, and a lazy
singleton that two threads could initialise into a half-built pair.

From the 2026-09-11 re-audit: ``WordPieceTokenizer._wordpiece`` had no
``max_input_chars_per_word`` guard, so one long token with no vocab match
(a hex blob, a minified bundle, a CJK run) degraded to worse-than-quadratic
backoff - 4 s for a 4,000-char token, 27 s for 8,000; and ``_get_session``
published ``_session`` before ``_tokenizer`` with no lock, so a second
thread's fast path could return ``(session, None)`` and ``encode_batch``
crashed with AttributeError.
"""

from __future__ import annotations

import sys
import threading
import time
import types

import pytest

import jcodemunch_mcp.embeddings.local_encoder as le


@pytest.fixture
def tokenizer(tmp_path):
    vocab = tmp_path / "vocab.txt"
    vocab.write_text("\n".join(["[PAD]", "[UNK]", "[CLS]", "[SEP]", "hello", "world", "##ab", "ab"]) + "\n", encoding="utf-8")
    return le.WordPieceTokenizer(vocab)


def test_a_long_unmatched_token_is_one_unk_not_a_stall(tokenizer):
    token = "zq" * 2000  # 4,000 chars, nothing in the vocab
    started = time.perf_counter()
    ids, mask, types_ = tokenizer.encode(token)
    assert time.perf_counter() - started < 1.0
    assert ids[1] == tokenizer.unk_id and ids[2] == tokenizer.vocab["[SEP]"], "one [UNK], as BERT emits"
    assert len(ids) == len(mask) == len(types_) == tokenizer.max_length


def test_ordinary_tokens_still_segment(tokenizer):
    assert tokenizer._wordpiece("hello") == [tokenizer.vocab["hello"]]
    assert tokenizer._wordpiece("abab") == [tokenizer.vocab["ab"], tokenizer.vocab["##ab"]]
    # at the cap the pre-existing per-position backoff still runs; past it, one [UNK]
    assert tokenizer._wordpiece("a" * 100) == [tokenizer.unk_id] * 100
    assert tokenizer._wordpiece("a" * 101) == [tokenizer.unk_id]


@pytest.fixture
def fake_runtime(tmp_path, monkeypatch):
    """A stand-in onnxruntime + model dir so _get_session runs its real body."""
    (tmp_path / le.ONNX_FILENAME).write_bytes(b"onnx")
    (tmp_path / le.VOCAB_FILENAME).write_text("[PAD]\n[UNK]\n[CLS]\n[SEP]\n", encoding="utf-8")
    monkeypatch.setattr(le, "model_dir", lambda: tmp_path)
    inits = []

    class _Session:
        def __init__(self, path, sess_options=None):
            inits.append(threading.get_ident())
            time.sleep(0.05)  # widen the window a real load has

    ort = types.SimpleNamespace(
        InferenceSession=_Session,
        SessionOptions=lambda: types.SimpleNamespace(),
        GraphOptimizationLevel=types.SimpleNamespace(ORT_ENABLE_ALL=99),
    )
    monkeypatch.setitem(sys.modules, "onnxruntime", ort)
    le.reset_session()
    yield inits
    le.reset_session()


def test_concurrent_first_calls_never_see_a_half_built_pair(fake_runtime):
    results, errors = [], []

    def worker():
        try:
            results.append(le._get_session())
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert len(results) == 8
    assert all(s is not None and tok is not None for s, tok in results)
    assert len({id(s) for s, _ in results}) == 1, "every thread got the same session"
    assert len(fake_runtime) == 1, "the model was loaded more than once"


def test_the_pair_is_published_tokenizer_first(fake_runtime, monkeypatch):
    seen = []
    real_init = le.WordPieceTokenizer.__init__

    def slow_init(self, vocab_path, max_length=le.MAX_SEQ_LENGTH):
        real_init(self, vocab_path, max_length)
        seen.append(("tokenizer_built", le._session))

    monkeypatch.setattr(le.WordPieceTokenizer, "__init__", slow_init)
    le._get_session()
    assert seen == [("tokenizer_built", None)], "the session must not be visible before the tokenizer exists"
