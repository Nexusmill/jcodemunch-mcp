"""redact.py: a redactor that leaves the key material behind is not a redactor.

From the 2026-09-11 re-audit: the PEM pattern matched only the ``-----BEGIN …
PRIVATE KEY-----`` banner, so the base64 body and END banner passed through
untouched; PKCS#8 ``ENCRYPTED PRIVATE KEY`` and PGP ``PRIVATE KEY BLOCK``
exports were not matched at all; a JSON- or dict-quoted ``"Authorization":
"Bearer …"`` header slipped the bearer pattern (the quote between the key and
the colon); and ``redact_dict`` never descended into tuples.
"""

from __future__ import annotations

from jcodemunch_mcp.redact import _redact_string, redact_dict

# Synthetic key material built at runtime (never a real secret, never a literal
# that trips a secret scanner).
_B64 = "".join(chr(65 + (i * 7) % 26) for i in range(64))
_PEM = (
    "-----BEGIN RSA PRIVATE KEY-----\n"
    + "\n".join(_B64 for _ in range(4))
    + "\n-----END RSA PRIVATE KEY-----\n"
)
_PKCS8 = (
    "-----BEGIN ENCRYPTED PRIVATE KEY-----\n" + _B64 + "\n" + _B64 + "\n-----END ENCRYPTED PRIVATE KEY-----"
)
_PGP = (
    "-----BEGIN PGP PRIVATE KEY BLOCK-----\n\n" + _B64 + "\n" + _B64 + "\n=abcd\n-----END PGP PRIVATE KEY BLOCK-----"
)
_TOKEN = "tok" + "".join(chr(97 + (i * 5) % 26) + str(i % 10) for i in range(14))  # 31 chars


def test_pem_block_is_redacted_whole():
    out, n = _redact_string("config:\n" + _PEM + "trailer")
    assert n == 1
    assert _B64 not in out, "key body survived redaction"
    assert "-----END RSA PRIVATE KEY-----" not in out
    assert "[REDACTED:private_key]" in out
    assert out.startswith("config:\n") and out.endswith("trailer")


def test_pkcs8_encrypted_and_pgp_blocks_are_redacted():
    out, n = _redact_string(_PKCS8)
    assert n == 1 and _B64 not in out and "[REDACTED:private_key]" in out
    out, n = _redact_string(_PGP)
    assert n == 1 and _B64 not in out and "[REDACTED:pgp_private_key]" in out


def test_quoted_authorization_headers_are_redacted():
    for text in (
        '{"Authorization": "Bearer %s"}' % _TOKEN,
        "{'authorization': 'Bearer %s'}" % _TOKEN,
        "Authorization: Bearer %s" % _TOKEN,
        "authorization=Bearer %s" % _TOKEN,
    ):
        out, n = _redact_string(text)
        assert n == 1 and _TOKEN not in out and "[REDACTED:bearer_token]" in out, text


def test_bare_bearer_in_prose_still_not_redacted():
    # audit finding F9: the word Bearer without the header prefix is prose
    out, n = _redact_string("The bearer of this document may present it.")
    assert n == 0


def test_redact_dict_scans_tuples():
    data = {"headers": ("Authorization: Bearer %s" % _TOKEN, "x"), "pem": (_PEM,)}
    out, n = redact_dict(data)
    assert n == 2
    assert isinstance(out["headers"], tuple) and isinstance(out["pem"], tuple)
    assert _TOKEN not in out["headers"][0] and out["headers"][1] == "x"
    assert _B64 not in out["pem"][0]


def test_unterminated_banners_do_not_go_quadratic():
    # gate catch (round 2 of the tuple fix): a lazy `.*?` to the END banner is
    # linear per attempt, not per sub() - every BEGIN banner lacking an END
    # walked to EOF, so a file of repeated banners cost O(k*n) (5.4 s for
    # 224 KB on the round-2 bytes; minutes for 1 MB). The span now stops at
    # the next `-----`, which no real key body contains.
    import time
    bomb = "-----BEGIN PRIVATE KEY-----\n" * 8000
    started = time.perf_counter()
    out, n = _redact_string(bomb)
    assert time.perf_counter() - started < 1.0
    assert n == 0 and out == bomb


def test_a_stray_banner_does_not_swallow_the_text_up_to_a_later_key():
    stray = (
        "-----BEGIN RSA PRIVATE KEY----- is the banner format\n\n-----\n"
        + "legitimate source line\n" * 200
        + _PEM + "trailer"
    )
    out, n = _redact_string(stray)
    assert n == 1
    assert out.count("legitimate source line") == 200, "text before the real key was swallowed"
    assert _B64 not in out and out.endswith("trailer")


def test_depth_cap_collapses_a_tuple_like_any_container():
    # gate catch (round 1 of the tuple fix): the depth-cap sentinel enumerated
    # (str, dict, list) - a tuple past the cap came back raw, secrets and all.
    secret = "Authorization: Bearer %s" % _TOKEN
    deep_tuple: object = (secret,)
    deep_list: object = [secret]
    for _ in range(25):
        deep_tuple = (deep_tuple,)
        deep_list = [deep_list]
    out_t, _ = redact_dict({"k": deep_tuple})
    out_l, _ = redact_dict({"k": deep_list})
    assert _TOKEN not in repr(out_t), "tuple past the depth cap returned raw"
    assert _TOKEN not in repr(out_l)
