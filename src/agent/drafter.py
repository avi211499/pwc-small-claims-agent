"""Drafter: writes ONLY the narrative parts of the statement of claim.

Structure vs. content:
- the template (code) renders everything that must be exactly right: header, parties'
  details, amounts table, annex list, closing, jurisdiction.
- the LLM writes only the narrative (facts, settlement attempts, legal grounds), and
  every paragraph returns the State keys it relies on (source_fields), so QA can verify
  that nothing was invented.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date

from pydantic import BaseModel, Field

from . import knowledge
from .llm import LLM, load_prompt
from .state import ClaimState, FieldStatus

FEMALE_VALUES = {"female", "נקבה", "אישה", "תובעת"}
COMPANY_MARKERS = ('בע"מ', "בעמ", "בע״מ", "חברת", "חברה", "Ltd", "ltd")


class Paragraph(BaseModel):
    text: str
    source_fields: list[str] = Field(description="מפתחות FACTS שעליהם הפסקה נשענת, למשל purchase_date, contacts[0]")


class LegalGround(BaseModel):
    source_id: str = Field(description="מזהה מקור מתוך LEGAL_SOURCES")
    text: str


class DraftContent(BaseModel):
    summary_line: str
    parties: list[Paragraph]
    facts: list[Paragraph]
    settlement_attempts: list[Paragraph]
    legal_grounds: list[LegalGround]
    damages_explanation: list[Paragraph]
    assumptions: list[str]


@dataclass
class Titles:
    """Grammatical forms for the parties (Hebrew is gendered)."""
    plaintiff: str            # התובע / התובעת
    plaintiff_verb_suffix: str  # "" / "ה"  (רכש / רכשה)
    defendant: str            # הנתבע / הנתבעת
    defendant_is_company: bool

    def as_dict(self) -> dict:
        return {
            "plaintiff": self.plaintiff,
            "plaintiff_example": f"{self.plaintiff} רכש{self.plaintiff_verb_suffix}, פנ{'תה' if self.plaintiff_verb_suffix else 'ה'}",
            "defendant": self.defendant,
            "defendant_example": "הנתבעת סירבה" if self.defendant == "הנתבעת" else "הנתבע סירב",
        }


def titles(state: ClaimState) -> Titles:
    female = (state.value("plaintiff_gender") or "").strip() in FEMALE_VALUES
    names = " ".join(filter(None, [state.value("defendant_legal_name"), state.value("defendant_name")]))
    is_company = any(m in names for m in COMPANY_MARKERS) or state.claim_type in (
        "defective_product", "service_provider", "flight")
    if state.claim_type == "rental_deposit" and not any(m in names for m in COMPANY_MARKERS):
        is_company = False
    return Titles(
        plaintiff="התובעת" if female else "התובע",
        plaintiff_verb_suffix="ה" if female else "",
        defendant="הנתבעת" if is_company else "הנתבע",
        defendant_is_company=is_company,
    )


def annexes(state: ClaimState) -> list[dict]:
    """Annex numbering is decided in code: evidence the plaintiff actually has, in order."""
    return [{"n": i, "label": ev.label}
            for i, ev in enumerate([e for e in state.evidence if e.exists], start=1)]


def allowed_sources(state: ClaimState) -> list[knowledge.LegalSource]:
    cfg = knowledge.procedure_config()
    all_src = knowledge.legal_sources()
    return [all_src[sid] for sid in state.playbook.legal_source_ids
            if sid in all_src and (all_src[sid].verified or cfg.allow_unverified_legal_sources)]


def facts_payload(state: ClaimState) -> dict:
    """The confirmed facts, keyed so paragraphs can cite them."""
    facts: dict[str, object] = {}
    for spec in state.playbook.fields:
        if spec.kind == "list":
            continue
        fv = state.field(spec.key)
        if fv.status == FieldStatus.PROVIDED:
            facts[spec.key] = {"label": spec.label_he, "value": fv.value}
        elif fv.status in (FieldStatus.UNKNOWN, FieldStatus.MISSING):
            facts[spec.key] = {"label": spec.label_he, "value": "UNKNOWN"}
    for i, e in enumerate(state.events):
        facts[f"events[{i}]"] = e.model_dump(exclude={"source_quote"})
    for i, c in enumerate(state.contacts):
        facts[f"contacts[{i}]"] = c.model_dump(exclude={"source_quote"})
    for i, d in enumerate(state.damages):
        facts[f"damages[{i}]"] = d.model_dump(exclude={"source_quote"})
    for i, ev in enumerate(state.evidence):
        facts[f"evidence[{i}]"] = ev.model_dump(exclude={"source_quote"})
    return facts


class Drafter:
    def __init__(self, llm: LLM):
        self.llm = llm
        self.system = load_prompt("drafter")
        self.revise_system = self.system + load_prompt("reviser")   # same iron rules + revision task

    @staticmethod
    def _payload(state: ClaimState, today: date | None) -> dict:
        today = today or date.today()
        return {
            "CLAIM_TYPE": state.playbook.title_he,
            "SUMMARY_HINT": state.playbook.summary_line_hint_he,
            "FACTS": facts_payload(state),
            "TITLES": titles(state).as_dict(),
            "ANNEXES": annexes(state),
            "LEGAL_SOURCES": [s.model_dump(include={"id", "cite_he", "summary_he", "use_when"})
                              for s in allowed_sources(state)],
            "TODAY": today.strftime("%d.%m.%Y"),
        }

    @staticmethod
    def _guard(state: ClaimState, content: DraftContent) -> DraftContent:
        # Hard guard (QA re-checks too): drop any legal ground outside the allowlist.
        allowed = {s.id for s in allowed_sources(state)}
        content.legal_grounds = [g for g in content.legal_grounds if g.source_id in allowed]
        return content

    def draft(self, state: ClaimState, today: date | None = None) -> DraftContent:
        payload = self._payload(state, today)
        content = self.llm.parse(system=self.system,
                                 user=json.dumps(payload, ensure_ascii=False, indent=1),
                                 output_model=DraftContent, effort="high", purpose="draft")
        return self._guard(state, content)

    def revise(self, state: ClaimState, content: DraftContent, problems: list[dict],
               today: date | None = None) -> DraftContent:
        """Fix only the listed problems; everything else must come back unchanged."""
        payload = self._payload(state, today)
        payload["CURRENT_DRAFT"] = content.model_dump()
        payload["PROBLEMS"] = problems
        revised = self.llm.parse(system=self.revise_system,
                                 user=json.dumps(payload, ensure_ascii=False, indent=1),
                                 output_model=DraftContent, effort="high", purpose="revise")
        return self._guard(state, revised)
