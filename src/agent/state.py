"""ClaimState: the single source of truth for a claim.

The conversation is only the interface; the State is what we know.
Every value carries the user's own words (source_quote) so that every fact in the
final document can be traced back to something the user actually said.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field

from . import knowledge


class FieldStatus(StrEnum):
    MISSING = "missing"            # not asked yet / not answered
    PROVIDED = "provided"          # user gave a value
    UNKNOWN = "unknown"            # user doesn't know -> placeholder in the document
    NOT_APPLICABLE = "n/a"         # irrelevant for this case


class Phase(StrEnum):
    INTERVIEW = "interview"
    CONFIRM = "confirm"            # human-in-the-loop gate before drafting
    DRAFT = "draft"
    DONE = "done"
    STOPPED = "stopped"            # out of scope / not eligible


class FieldValue(BaseModel):
    value: str | None = None
    status: FieldStatus = FieldStatus.MISSING
    source_quote: str | None = None
    asked_count: int = 0


class Event(BaseModel):
    date: str | None = Field(description="תאריך כפי שנמסר, או null")
    description: str
    source_quote: str


class Contact(BaseModel):
    date: str | None = Field(description="מועד הפנייה כפי שנמסר, או null")
    channel: str | None = Field(description="טלפון / הגעה פיזית / וואטסאפ / מייל / מכתב / אחר")
    summary: str = Field(description="מה נאמר או התבקש, ומה הייתה תגובת הנתבע")
    documented: bool | None = Field(description="האם יש תיעוד בכתב (הודעה, מייל, צילום מסך)")
    source_quote: str


class DamageItem(BaseModel):
    label: str = Field(description="למשל 'השבת מחיר המזגן', 'הוצאות: רכישת מאוורר', 'עוגמת נפש'")
    amount_ils: float | None = Field(description="סכום בשקלים. null רק אם המשתמש מבקש את הרכיב במפורש אבל אמר שאינו יודע את הסכום")
    basis: str | None = Field(description="על מה מבוסס הסכום (קבלה / הערכה), או null")
    source_quote: str


class EvidenceItem(BaseModel):
    label: str = Field(description="למשל 'קבלה על רכישת המזגן'")
    exists: bool = Field(description="האם המסמך בידי התובע")
    source_quote: str


class Flag(BaseModel):
    code: str
    severity: str                  # blocking | warning | info
    message_he: str


LIST_FIELDS = ("contacts", "damages", "evidence")


class ClaimState(BaseModel):
    claim_type: str | None = None
    out_of_scope_reason: str | None = None
    fields: dict[str, FieldValue] = Field(default_factory=dict)
    events: list[Event] = Field(default_factory=list)
    contacts: list[Contact] = Field(default_factory=list)
    damages: list[DamageItem] = Field(default_factory=list)
    evidence: list[EvidenceItem] = Field(default_factory=list)
    flags: list[Flag] = Field(default_factory=list)
    phase: Phase = Phase.INTERVIEW
    ceiling_waived: bool = False   # user chose to waive the amount above the ceiling
    plaintiff_is_company: bool = False
    extra_specs: list[knowledge.FieldSpec] = Field(default_factory=list)   # added by the Gap Finder
    gap_check_done: bool = False
    annex_order: list[int] = Field(default_factory=list)   # evidence indices, in order of first mention
    turns: int = 0
    questions_per_turn: list[int] = Field(default_factory=list)

    # ---- accessors -------------------------------------------------------
    def list_complete(self, key: str) -> bool:
        """A list counts as answered only when its items carry the details the document needs.
        ("I contacted them 3 times" creates 3 contacts with no date/channel: that is NOT an answer.)"""
        items = getattr(self, key)
        if not items:
            return False
        if key == "contacts":
            return all(c.date and c.channel for c in items)
        if key == "damages":
            # None = the user asked for this item but said they don't know the amount (rendered as a placeholder)
            return all(d.amount_ils is None or d.amount_ils > 0 for d in items)
        return True

    def field(self, key: str) -> FieldValue:
        if key not in self.fields:
            self.fields[key] = FieldValue()
        fv = self.fields[key]
        # list fields: status follows the list's completeness, unless the user explicitly
        # said "don't know" / "not relevant" (UNKNOWN / N/A are kept)
        if key in LIST_FIELDS and fv.status in (FieldStatus.MISSING, FieldStatus.PROVIDED):
            fv.status = FieldStatus.PROVIDED if self.list_complete(key) else FieldStatus.MISSING
        return fv

    def value(self, key: str) -> str | None:
        fv = self.fields.get(key)
        return fv.value if fv and fv.status == FieldStatus.PROVIDED else None

    @property
    def playbook(self) -> knowledge.Playbook:
        return knowledge.playbook(self.claim_type)

    def all_specs(self) -> list[knowledge.FieldSpec]:
        """Playbook fields + case-specific fields added by the Gap Finder."""
        return self.playbook.fields + self.extra_specs

    def spec(self, key: str) -> knowledge.FieldSpec | None:
        return next((f for f in self.all_specs() if f.key == key), None)

    def total_claimed(self) -> float:
        return round(sum(d.amount_ils or 0 for d in self.damages), 2)

    def unknown_damages(self) -> list["DamageItem"]:
        return [d for d in self.damages if d.amount_ils is None]

    def amount_in_claim(self) -> float:
        """Amount actually claimed: capped at the ceiling if the user waived the excess."""
        total = self.total_claimed()
        ceiling = knowledge.procedure_config().small_claims_ceiling_ils
        return min(total, ceiling) if self.ceiling_waived else total

    def gender(self) -> str | None:
        return self.value("plaintiff_gender")

    def missing_fields(self, priorities: tuple[str, ...] = ("critical", "important", "optional")
                       ) -> list[knowledge.FieldSpec]:
        return [f for f in self.all_specs()
                if f.ask and f.priority in priorities and self.field(f.key).status == FieldStatus.MISSING]

    def is_ready_for_confirmation(self) -> bool:
        """All fields are resolved, or were asked the maximum number of times."""
        return all(self.field(f.key).asked_count >= f.max_asks
                   for f in self.missing_fields())
