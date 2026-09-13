"""tier_resolver: every layer compares in the same normalised space.

From the 2026-09-11 re-audit: the glob layer matched the normalised model id
against the RAW key (only lower-cased), so a provider-prefixed glob such as
``anthropic/claude-*`` never matched anything; and the substring layer's
"longest key wins" tie-break measured the raw key text, so an entry decorated
with a long provider prefix out-ranked a shorter key whose normalised match
was the more specific one - inverting the documented rule.
"""

from __future__ import annotations

import pytest

from jcodemunch_mcp.tier_resolver import normalize_model_id, resolve_model_to_tier


@pytest.mark.parametrize("key", ["anthropic/claude-*", "ANTHROPIC/Claude-*", "openrouter/anthropic/claude-*"])
def test_a_provider_prefixed_glob_matches(key):
    assert resolve_model_to_tier("anthropic/claude-haiku-4-5", {key: "core"}) == ("core", f"glob:{key}")


def test_a_bare_glob_still_matches():
    assert resolve_model_to_tier("anthropic/claude-haiku-4-5", {"claude-*": "core"})[0] == "core"


def test_a_glob_character_class_survives_normalisation():
    # normalize_model_id strips a trailing [..] suffix - a glob's trailing
    # character class must not be eaten.
    assert resolve_model_to_tier("gpt-4o", {"gpt-4[o]": "core"})[0] == "core"
    assert resolve_model_to_tier("openai/gpt-4o", {"openai/gpt-4[o]": "core"})[0] == "core"
    assert resolve_model_to_tier("gpt-4x", {"gpt-4[o]": "core"})[0] == "full"


def test_substring_specificity_is_measured_on_the_normalised_key():
    key_a = "vendor-prefix-that-is-really-long/claude"  # normalises to "claude"
    key_b = "claude-3-opus"                             # normalises to itself, more specific
    assert len(key_a) > len(key_b) and len(normalize_model_id(key_b)) > len(normalize_model_id(key_a))
    tier, reason = resolve_model_to_tier("claude-3-opus-xyz", {key_a: "wrong_broad", key_b: "right_specific"})
    assert tier == "right_specific" and reason == f"substring:{key_b}"


def test_substring_still_prefers_the_more_specific_of_two_bare_keys():
    assert resolve_model_to_tier("claude-haiku-4-5", {"claude": "full", "claude-haiku": "core"})[0] == "core"
    assert resolve_model_to_tier("claude-haiku-4-5", {"claude-haiku": "core", "claude": "full"})[0] == "core"
