"""agent_selector: repo-controlled config must degrade loudly, a path prefix
is not a directory boundary, and the router must not step up to itself.

From the 2026-09-11 re-audit: a non-dict ``providers`` block in the
repo-committed ``.jcodemunch.jsonc`` raised TypeError from
``resolve_provider_models`` (swallowed by the server into a silent, permanent
feature outage); ``extract_signals_from_index`` decided "cross-project" by a
bare string prefix, so ``/repo/proj2/x.py`` counted as inside ``/repo/proj``
(the single highest-weighted signal, silently missed); and ``_model_tier``
returned the FIRST tier whose model matched, so a provider mapping two tiers to
one model string (the shipped google defaults) prompted "step up to the model
you are already running".
"""

from __future__ import annotations

import logging

import pytest

from jcodemunch_mcp.agent_selector import (
    DEFAULT_PROVIDERS,
    AgentSelectorConfig,
    ComplexitySignals,
    extract_signals_from_index,
    route,
    score_complexity,
)


class _Sym:
    def __init__(self, file, language="python", source="x"):
        self.file = file
        self.language = language
        self.source = source


class _Index:
    def __init__(self, source_root, files):
        self.source_root = source_root
        self.symbols = [_Sym(f) for f in files]
        self.imports = {}
        self.source_files = list(files)


# ── repo-controlled config degrades loudly ────────────────────────────


@pytest.mark.parametrize("key, bad", [
    ("providers", "anthropic-models-here"),
    ("providers", ["anthropic"]),
    ("thresholds", [70]),
    ("weights", "heavy"),
])
def test_a_non_dict_config_block_is_ignored_with_a_warning(key, bad, caplog):
    raw = {"mode": "manual", "activeProvider": "anthropic", key: bad}
    with caplog.at_level(logging.WARNING, logger="jcodemunch_mcp.agent_selector"):
        cfg = AgentSelectorConfig.from_config(raw)
    assert any(key in r.getMessage() for r in caplog.records), "no warning named the bad block"
    assert cfg.resolve_provider_models() == DEFAULT_PROVIDERS["anthropic"]
    assessment = score_complexity(ComplexitySignals(), cfg)  # must not raise either
    assert assessment.tier in ("low", "medium", "high")


# ── cross-project detection respects the directory boundary ──────────


@pytest.mark.parametrize("root, sibling", [
    ("/repo/proj", "/repo/proj2/x.py"),
    ("/repo/pro", "/repo/project/x.py"),
    ("C:\\repo\\proj", "C:\\repo\\proj2\\x.py"),
])
def test_a_sibling_directory_sharing_a_prefix_is_cross_project(root, sibling):
    signals = extract_signals_from_index(_Index(root, [sibling]), file_paths=[sibling])
    assert signals.crossProjectReferences is True


@pytest.mark.parametrize("root, inside", [
    ("/repo/proj", "/repo/proj/x.py"),
    ("/repo/proj/", "/repo/proj/sub/x.py"),
    ("C:\\repo\\proj", "C:\\repo\\proj\\x.py"),
    ("C:\\repo\\proj", "C:/repo/proj/x.py"),
])
def test_a_file_inside_the_root_is_not_cross_project(root, inside):
    signals = extract_signals_from_index(_Index(root, [inside]), file_paths=[inside])
    assert signals.crossProjectReferences is False


# ── the router never prompts a step-up to the model already running ──


def test_no_step_up_prompt_to_the_current_model():
    assert DEFAULT_PROVIDERS["google"]["medium"] == DEFAULT_PROVIDERS["google"]["high"], "precondition: two tiers share a model"
    cfg = AgentSelectorConfig(mode="manual", activeProvider="google")
    signals = ComplexitySignals(
        retrievalSetSize=50, symbolCount=200, crossFileReferences=20,
        crossProjectReferences=True, languageComplexity="mixed-legacy", requestTokenEstimate=50000,
    )
    assessment = score_complexity(signals, cfg)
    assert assessment.tier == "high"
    decision = route(assessment, cfg, current_model=DEFAULT_PROVIDERS["google"]["high"])
    assert decision.action == "proceed"
    assert decision.selectedModel == DEFAULT_PROVIDERS["google"]["high"]


def test_a_real_step_up_still_prompts():
    cfg = AgentSelectorConfig(mode="manual", activeProvider="anthropic")
    signals = ComplexitySignals(
        retrievalSetSize=50, symbolCount=200, crossFileReferences=20,
        crossProjectReferences=True, languageComplexity="mixed-legacy", requestTokenEstimate=50000,
    )
    assessment = score_complexity(signals, cfg)
    assert assessment.tier == "high"
    decision = route(assessment, cfg, current_model=DEFAULT_PROVIDERS["anthropic"]["low"])
    assert decision.action == "prompt"
    assert DEFAULT_PROVIDERS["anthropic"]["high"] in (decision.prompt_text or "")
