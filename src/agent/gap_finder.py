"""Gap Finder: a bounded, dynamic layer on top of the static interview schema.

Playbooks cover the common claim types, but no fixed schema covers every case
("a second fault", "the insurer paid part of it", a neighbour dispute...). Before the
personal-details step, one LLM call looks at THIS case and may add up to 3
case-specific questions. Bounds that keep it from becoming open-ended:
- runs at most once per conversation
- at most 3 questions, each asked once (optional priority -> max_asks=1)
- never re-asks known / unknown / n/a fields
- an empty list is a valid (and common) result
"""

from __future__ import annotations

import json
import re

from pydantic import BaseModel

from .extractor import state_snapshot
from .knowledge import FieldSpec
from .llm import LLM, load_prompt
from .state import ClaimState

MAX_GAP_QUESTIONS = 3
GAP_GROUP = "gap"


class GapQuestion(BaseModel):
    key: str
    label_he: str
    question_he: str
    why_he: str


class GapResult(BaseModel):
    questions: list[GapQuestion]


def _slug(text: str) -> str:
    slug = re.sub(r"[^a-z0-9_]+", "_", text.lower()).strip("_")
    return slug[:40] or "detail"


class GapFinder:
    def __init__(self, llm: LLM):
        self.llm = llm
        self.system = load_prompt("gap_finder")

    def find(self, state: ClaimState) -> list[FieldSpec]:
        payload = {
            "CLAIM_TYPE": state.playbook.title_he,
            "KNOWN": state_snapshot(state),
            "ASKED_FIELDS": [{"key": f.key, "label": f.label_he} for f in state.all_specs()
                             if state.field(f.key).asked_count > 0 or state.field(f.key).value],
        }
        result = self.llm.parse(system=self.system, user=json.dumps(payload, ensure_ascii=False, indent=1),
                                output_model=GapResult, effort="medium", purpose="gap_finder")
        existing = {f.key for f in state.all_specs()}
        specs: list[FieldSpec] = []
        for q in result.questions[:MAX_GAP_QUESTIONS]:
            key = f"gap_{_slug(q.key)}"
            if key in existing:
                continue
            existing.add(key)
            specs.append(FieldSpec(key=key, label_he=q.label_he, group=GAP_GROUP, priority="optional",
                                   hint_he=q.question_he, why_he=q.why_he))
        return specs
