"""Offline check that the structured-output schema the SDK will send is valid for the API:
no recursion, every object closed with additionalProperties=false."""

from anthropic.lib._parse._transform import to_json_output_format

from agent.extractor import ExtractionResult


def _objects(node, path="$"):
    if isinstance(node, dict):
        if node.get("type") == "object":
            yield path, node
        for k, v in node.items():
            yield from _objects(v, f"{path}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _objects(v, f"{path}[{i}]")


import pytest

from agent.drafter import DraftContent
from agent.judge import JudgeReport
from agent.gap_finder import GapResult


@pytest.mark.parametrize("model", [ExtractionResult, DraftContent, JudgeReport, GapResult])
def test_structured_output_schemas_are_closed(model):
    fmt = to_json_output_format(model)
    objects = list(_objects(fmt["schema"]))
    assert objects, "schema has no objects?"
    for path, obj in objects:
        assert obj.get("additionalProperties") is False, f"open object at {path}"


def test_model_routing_per_stage(monkeypatch):
    """Interview phrasing runs on the fast model; everything that produces facts or text stays strong."""
    import sys
    import types

    from agent import llm as llm_mod

    fake = types.ModuleType("anthropic")
    fake.Anthropic = lambda **kw: object()
    monkeypatch.setitem(sys.modules, "anthropic", fake)
    monkeypatch.delenv("CLAIMS_MODEL", raising=False)
    monkeypatch.delenv("CLAIMS_FAST_MODEL", raising=False)

    client = llm_mod.AnthropicLLM()
    assert client.model_for("interview") == llm_mod.FAST_MODEL
    for purpose in ("extract", "gap_finder", "draft", "revise", "judge"):
        assert client.model_for(purpose) == llm_mod.DEFAULT_MODEL

    monkeypatch.setenv("CLAIMS_MODEL", "claude-haiku-5-5")
    forced = llm_mod.AnthropicLLM()
    assert forced.model_for("interview") == "claude-haiku-5-5"
    assert forced.model_for("judge") == "claude-haiku-5-5"
