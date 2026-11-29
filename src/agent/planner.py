"""Question Planner: decides WHAT to ask next. Deterministic, no LLM.

This is the answer to "focused, not flooding":
1. only fields that are still MISSING and were not asked too many times
2. topics follow the order of the story (transaction -> defendant -> incident ->
   contacts -> damages -> evidence), so the conversation flows like telling the story
3. a topic is opened by its critical/important fields; its optional fields ride along
   in the same turn (a topic with only optional fields left waits until the end)
4. at most MAX_QUESTIONS per turn, from the current topic (spilling over into the
   next topic only when that whole topic fits, so topics are never split)
5. personal details (ID, phone...) always last, as one short "form-like" request
"""

from __future__ import annotations

from dataclasses import dataclass

from . import knowledge
from .state import ClaimState, FieldStatus

MAX_QUESTIONS = 3
PERSONAL_GROUP = "personal"


@dataclass
class PlannedQuestion:
    key: str
    group: str
    text_he: str                 # the hint, the Interviewer rephrases it naturally
    why_he: str | None = None
    where_to_find_he: str | None = None


def retire_exhausted_fields(state: ClaimState) -> list[str]:
    """Fields asked max_asks times and still unanswered become UNKNOWN (placeholder),
    so the agent never loops on the same question."""
    retired = []
    for spec in state.playbook.fields:
        fv = state.field(spec.key)
        if fv.status == FieldStatus.MISSING and fv.asked_count >= spec.max_asks:
            fv.status = FieldStatus.UNKNOWN
            retired.append(spec.key)
    return retired


def _to_question(f: knowledge.FieldSpec) -> PlannedQuestion:
    return PlannedQuestion(key=f.key, group=f.group, text_he=f.hint_he,
                           why_he=f.why_he, where_to_find_he=f.where_to_find_he)


def plan_next_questions(state: ClaimState, max_questions: int = MAX_QUESTIONS) -> list[PlannedQuestion]:
    order = knowledge.group_order()
    rank = knowledge.PRIORITY_RANK
    candidates = [f for f in state.missing_fields()
                  if state.field(f.key).asked_count < f.max_asks]
    if not candidates:
        return []

    story = [f for f in candidates if f.group != PERSONAL_GROUP]
    if not story:
        # Personal details: one compact request (they are simple, form-like fields)
        personal = sorted(candidates, key=lambda f: rank[f.priority])
        return [_to_question(f) for f in personal]

    # Tier 1: critical + important story fields. Tier 2: optional story fields.
    tier = [f for f in story if f.priority != "optional"] or story
    tier.sort(key=lambda f: (order.index(f.group), rank[f.priority]))

    first_group = tier[0].group
    # optional fields of the *same* topic ride along (e.g. ח.פ. together with the store's name)
    same_topic_optional = [f for f in story if f.group == first_group
                           and f.priority == "optional" and f not in tier]
    chosen = ([f for f in tier if f.group == first_group] + same_topic_optional)[:max_questions]
    if len(chosen) < max_questions:
        # Spill over into the *next* topic, but only if that whole topic fits in this turn,
        # so a topic is never split across turns (no lonely leftover question later).
        # (any topic still open counts, including one with only optional fields left,
        #  otherwise such a topic would later be asked alone as a lonely question)
        next_groups = sorted({f.group for f in story if f.group != first_group}, key=order.index)
        if next_groups:
            nxt = next_groups[0]
            whole_next = [f for f in story if f.group == nxt]
            whole_next.sort(key=lambda f: rank[f.priority])
            if len(chosen) + len(whole_next) <= max_questions:
                chosen += whole_next

    return [_to_question(f) for f in chosen]


def question_load(questions: list[PlannedQuestion]) -> int:
    """How many questions the user perceives: the personal-details bundle counts as one."""
    story = [q for q in questions if q.group != PERSONAL_GROUP]
    return len(story) + (1 if len(story) < len(questions) else 0)


def mark_asked(state: ClaimState, questions: list[PlannedQuestion]) -> None:
    for q in questions:
        state.field(q.key).asked_count += 1
