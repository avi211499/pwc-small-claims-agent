"""Quality control, layer 2: an LLM judge with a decomposed rubric.

Research on legal-writing evaluation shows rubric-item scoring tracks expert judgement
better than a single overall grade. The judge sees only the final document + the
confirmed facts, not the drafter's prompt, which reduces self-preference bias.
"""

from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel

from .drafter import facts_payload
from .llm import LLM, load_prompt
from .state import ClaimState

Criterion = Literal["faithfulness", "clarity", "hebrew", "tone", "relief_link"]
CRITERIA: tuple[str, ...] = ("faithfulness", "clarity", "hebrew", "tone", "relief_link")
CRITERIA_HE = {"faithfulness": "נאמנות לעובדות", "clarity": "בהירות ומבנה", "hebrew": "עברית תקינה",
               "tone": "מקצועיות וטון", "relief_link": "קשר עובדות-סעד"}
PASS_SCORE = 4


class JudgeFinding(BaseModel):
    quote: str
    problem: str
    suggestion: str


class CriterionScore(BaseModel):
    criterion: Criterion
    score: int
    findings: list[JudgeFinding]


class JudgeReport(BaseModel):
    scores: list[CriterionScore]
    summary: str

    def normalized(self) -> "JudgeReport":
        """Clamp scores to 0..5 and make sure every criterion is present exactly once."""
        by = {}
        for s in self.scores:
            s.score = max(0, min(5, s.score))
            by.setdefault(s.criterion, s)
        missing = [c for c in CRITERIA if c not in by]
        for c in missing:      # a criterion the judge skipped is not a pass
            by[c] = CriterionScore(criterion=c, score=0, findings=[JudgeFinding(
                quote="", problem="הבודק לא החזיר ציון לקריטריון זה", suggestion="")])
        self.scores = [by[c] for c in CRITERIA]
        return self

    @property
    def average(self) -> float:
        return round(sum(s.score for s in self.scores) / len(self.scores), 2)

    def failing(self) -> list[CriterionScore]:
        return [s for s in self.scores if s.score < PASS_SCORE]


class Judge:
    def __init__(self, llm: LLM):
        self.llm = llm
        self.system = load_prompt("judge")

    def evaluate(self, state: ClaimState, claim_md: str) -> JudgeReport:
        user = json.dumps({"DRAFT": claim_md, "FACTS": facts_payload(state)}, ensure_ascii=False, indent=1)
        report = self.llm.parse(system=self.system, user=user, output_model=JudgeReport,
                                effort="high", purpose="judge")
        return report.normalized()
