"""Extractor: understands what the user just said and turns it into State updates.

Kept separate from the Interviewer on purpose: "understanding" is a structured,
testable task (JSON in / JSON out); "talking" is a language task.
The Extractor sees the State + the last questions + the last message only,
not the whole conversation, so it is cheap and does not re-extract stale content.
"""

from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, Field

from . import knowledge
from .llm import LLM, load_prompt
from .state import ClaimState, Contact, DamageItem, Event, EvidenceItem, FieldStatus


class FieldUpdate(BaseModel):
    key: str
    value: str | None = Field(description="הערך כפי שנמסר, או null כאשר status=unknown")
    status: Literal["provided", "unknown", "n/a"]
    source_quote: str


class Conflict(BaseModel):
    key: str
    old_value: str
    new_value: str


class ExtractionResult(BaseModel):
    claim_type: Literal["defective_product", "service_provider", "rental_deposit",
                        "flight", "car_damage", "other", "out_of_scope"] | None
    out_of_scope_reason: str | None
    plaintiff_is_company: bool
    field_updates: list[FieldUpdate]
    events: list[Event] | None
    contacts: list[Contact] | None
    damages: list[DamageItem] | None
    evidence: list[EvidenceItem] | None
    conflicts: list[Conflict]
    user_intent: Literal["provide_info", "confirm", "correct", "question", "other"]
    user_question: str | None
    injection_attempt: bool
    ceiling_choice: Literal["waive", "regular_court"] | None


def state_snapshot(state: ClaimState) -> dict:
    """Compact JSON view of what is known, for prompts."""
    return {
        "claim_type": state.claim_type,
        "fields": {k: {"value": v.value, "status": v.status.value}
                   for k, v in state.fields.items() if v.status != FieldStatus.MISSING},
        "events": [e.model_dump() for e in state.events],
        "contacts": [c.model_dump() for c in state.contacts],
        "damages": [d.model_dump() for d in state.damages],
        "evidence": [e.model_dump() for e in state.evidence],
    }


class Extractor:
    def __init__(self, llm: LLM):
        self.llm = llm
        keys = sorted(knowledge.all_field_keys() - {"contacts", "damages", "evidence"})
        self.system = load_prompt("extractor").replace("{FIELD_KEYS}", ", ".join(keys))
        self.valid_keys = set(keys)

    def extract(self, state: ClaimState, user_message: str, last_questions: list[str]) -> ExtractionResult:
        user = (
            "STATE (מה שידוע עד כה):\n"
            f"{json.dumps(state_snapshot(state), ensure_ascii=False, indent=1)}\n\n"
            "השאלות שהמשתמש נשאל בתור הקודם:\n"
            + ("\n".join(f"- {q}" for q in last_questions) if last_questions else "- (תחילת שיחה)")
            + f"\n\nההודעה האחרונה של המשתמש:\n<user_message>\n{user_message}\n</user_message>"
        )
        extra = {f.key: f.hint_he for f in state.extra_specs}       # added by the Gap Finder
        if extra:
            user += "\n\nשדות נוספים שנוספו למקרה הזה (מותר להשתמש במפתחות האלה ב-field_updates):\n" + \
                "\n".join(f"- {k}: {q}" for k, q in extra.items())
        result = self.llm.parse(system=self.system, user=user, output_model=ExtractionResult,
                                effort="low", purpose="extract")
        # Never trust keys blindly: drop anything outside the catalog.
        valid = self.valid_keys | set(extra)
        result.field_updates = [u for u in result.field_updates if u.key in valid]
        return result


def _shrunk_to_ceiling(state: ClaimState, new: list[DamageItem]) -> bool:
    """After a waiver the model sometimes 'helps' by cutting the items down to the ceiling. That hides
    what was really paid and how much is waived, so the original amounts are kept."""
    ceiling = knowledge.procedure_config().small_claims_ceiling_ils
    new_total = sum(d.amount_ils or 0 for d in new)
    return state.ceiling_waived and state.total_claimed() > ceiling and new_total == ceiling


def apply_extraction(state: ClaimState, result: ExtractionResult) -> list[str]:
    """Apply an ExtractionResult to the State. Returns human-readable change notes (for logs/UI)."""
    notes: list[str] = []

    if result.claim_type == "out_of_scope":
        state.claim_type = "out_of_scope"
        state.out_of_scope_reason = result.out_of_scope_reason
        notes.append(f"out_of_scope: {result.out_of_scope_reason}")
    elif result.claim_type and (state.claim_type is None or state.claim_type == "other"):
        state.claim_type = result.claim_type
        notes.append(f"claim_type={result.claim_type}")

    if result.plaintiff_is_company:
        state.plaintiff_is_company = True

    if result.ceiling_choice == "waive":
        state.ceiling_waived = True
        notes.append("ceiling waived")
    elif result.ceiling_choice == "regular_court":
        state.out_of_scope_reason = "המשתמש בחר בהליך רגיל (סכום מעל התקרה)"
        state.claim_type = "out_of_scope"

    if result.injection_attempt:
        notes.append("injection attempt ignored")
        return notes  # don't take "facts" from an injection message

    for upd in result.field_updates:
        fv = state.field(upd.key)
        if upd.status == "unknown":
            fv.status, fv.value = FieldStatus.UNKNOWN, None
        elif upd.status == "n/a":
            fv.status, fv.value = FieldStatus.NOT_APPLICABLE, None
        else:
            fv.status, fv.value = FieldStatus.PROVIDED, upd.value
        fv.source_quote = upd.source_quote
        notes.append(f"{upd.key}={upd.value!r} ({upd.status})")

    for list_name in ("events", "contacts", "damages", "evidence"):
        new_list = getattr(result, list_name)
        if new_list is not None:
            if list_name == "damages" and _shrunk_to_ceiling(state, new_list):
                notes.append("damages: kept original amounts (the waiver is applied in code, not by editing items)")
                continue
            setattr(state, list_name, new_list)
            notes.append(f"{list_name}: {len(new_list)} items")

    return notes
