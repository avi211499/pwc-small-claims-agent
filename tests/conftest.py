"""Shared test helpers: a FakeLLM that returns scripted responses (no network, no key)."""

from __future__ import annotations

import pytest

from agent.extractor import ExtractionResult
from agent.llm import UsageTracker


def extraction(**overrides) -> ExtractionResult:
    base = dict(claim_type=None, out_of_scope_reason=None, plaintiff_is_company=False,
                field_updates=[], events=None, contacts=None, damages=None, evidence=None,
                conflicts=[], user_intent="provide_info", user_question=None,
                injection_attempt=False, ceiling_choice=None)
    base.update(overrides)
    return ExtractionResult(**base)


class FakeLLM:
    """parse() pops scripted ExtractionResults; text() echoes the planned questions."""

    def __init__(self, extractions: list[ExtractionResult]):
        self.extractions = list(extractions)
        self.usage = UsageTracker()
        self.text_calls: list[str] = []

    def parse(self, *, system, user, output_model, effort, purpose):
        from agent.gap_finder import GapResult
        if output_model is GapResult and not (self.extractions and isinstance(self.extractions[0], GapResult)):
            return GapResult(questions=[])      # default: nothing missing (tests that care queue one)
        return self.extractions.pop(0)

    def text(self, *, system, user, effort, purpose):
        self.text_calls.append(user)
        return f"[interviewer reply #{len(self.text_calls)}]"


@pytest.fixture
def fake_llm_factory():
    return FakeLLM
