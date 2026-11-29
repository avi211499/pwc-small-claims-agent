"""Interviewer: turns the Planner's decision into a natural Hebrew message.

The LLM decides HOW to ask; the Planner (code) already decided WHAT to ask.
"""

from __future__ import annotations

import json

from .extractor import Conflict, state_snapshot
from .llm import LLM, load_prompt
from .planner import PlannedQuestion
from .state import ClaimState


class Interviewer:
    def __init__(self, llm: LLM):
        self.llm = llm
        self.system = load_prompt("interviewer")

    def compose(self, state: ClaimState, recent: list[tuple[str, str]],
                questions: list[PlannedQuestion], notices: list[str],
                conflicts: list[Conflict] | None = None,
                user_question: str | None = None) -> str:
        gender = state.gender()
        payload = {
            "KNOWN": state_snapshot(state),
            "GENDER": {"male": "זכר", "female": "נקבה"}.get(gender or "", "לא ידוע"),
            "RECENT": [{"role": r, "text": t} for r, t in recent[-4:]],
            "QUESTIONS": [{"ask": q.text_he, "why": q.why_he, "where": q.where_to_find_he}
                          for q in questions],
            "CLARIFY": [c.model_dump() for c in (conflicts or [])],
            "NOTICES": notices,
            "USER_QUESTION": user_question,
        }
        return self.llm.text(system=self.system,
                             user=json.dumps(payload, ensure_ascii=False, indent=1),
                             effort="low", purpose="interview")
