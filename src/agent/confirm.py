"""Confirmation gate (human-in-the-loop): a structured summary the user approves
before anything is drafted. Built in code, not by the LLM, so it shows exactly
what is in the State, nothing more and nothing less."""

from __future__ import annotations

import re

from . import knowledge, rules
from .state import ClaimState, FieldStatus

MISSING_MARK = "⟨חסר – יסומן להשלמה במסמך⟩"


def _val(state: ClaimState, key: str) -> str:
    fv = state.fields.get(key)
    if fv is None or fv.status == FieldStatus.MISSING or fv.status == FieldStatus.UNKNOWN:
        return MISSING_MARK
    if fv.status == FieldStatus.NOT_APPLICABLE:
        return "לא רלוונטי"
    return fv.value or MISSING_MARK


def build_summary(state: ClaimState) -> str:
    pb = state.playbook
    cfg = knowledge.procedure_config()
    gender = state.gender()
    plaintiff_title = "התובעת" if gender == "female" else "התובע"
    lines: list[str] = ["סיכום הפרטים לפני ניסוח כתב התביעה:", ""]

    lines.append(f"סוג התביעה: {pb.title_he}")
    lines.append("")
    lines.append(f"{plaintiff_title}: {_val(state, 'plaintiff_full_name')}, ת\"ז {_val(state, 'plaintiff_id_number')}")
    lines.append(f"   כתובת: {_val(state, 'plaintiff_address')} | טלפון: {_val(state, 'plaintiff_phone')} | "
                 f"דוא\"ל: {_val(state, 'plaintiff_email')}")
    lines.append(f"הנתבע/ת: {_val(state, 'defendant_name')} (שם רשמי: {_val(state, 'defendant_legal_name')}, "
                 f"ח.פ./ע.מ.: {_val(state, 'defendant_id_number')})")
    lines.append(f"   כתובת: {_val(state, 'defendant_address')}"
                 + (f" | טלפון: {state.value('defendant_phone')}" if state.value('defendant_phone') else ""))
    lines.append("")

    # Playbook-specific transaction/incident details
    shown = {"plaintiff_full_name", "plaintiff_id_number", "plaintiff_address", "plaintiff_phone",
             "plaintiff_email", "plaintiff_gender", "defendant_name", "defendant_legal_name",
             "defendant_id_number", "defendant_address", "defendant_phone", "contacts", "damages", "evidence"}
    lines.append("פרטי המקרה:")
    for spec in state.all_specs():
        if spec.key in shown or (not spec.ask and state.field(spec.key).status != FieldStatus.PROVIDED):
            continue
        label = re.sub(r"התובע(?!ת)", plaintiff_title, spec.label_he)
        lines.append(f"   • {label}: {_val(state, spec.key)}")
    lines.append("")

    if state.events:
        lines.append("ציר זמן:")
        for e in state.events:
            lines.append(f"   • {e.date or 'תאריך לא ידוע'}: {e.description}")
        lines.append("")

    lines.append("פניות לנתבע:")
    if state.contacts:
        for c in state.contacts:
            doc = " (יש תיעוד בכתב)" if c.documented else ""
            lines.append(f"   • {c.date or 'תאריך לא ידוע'}, {c.channel or 'ערוץ לא ידוע'}: {c.summary}{doc}")
    else:
        lines.append("   • לא צוינו פניות")
    lines.append("")

    lines.append("רכיבי הסכום:")
    if state.damages:
        for d in state.damages:
            amt = f"{d.amount_ils:,.0f} ₪" if d.amount_ils is not None else "⟨סכום לא ידוע – יסומן להשלמה במסמך⟩"
            lines.append(f"   • {d.label}: {amt}")
        total = state.total_claimed()
        unknown = " + סכומים לא ידועים" if state.unknown_damages() else ""
        lines.append(f"   סה\"כ: {total:,.0f} ₪{unknown}")
        if state.ceiling_waived and total > cfg.small_claims_ceiling_ils:
            lines.append(f"   (התביעה תוגש על {cfg.small_claims_ceiling_ils:,} ₪, תוך ויתור על ההפרש)")
    else:
        lines.append(f"   • {MISSING_MARK}")
    lines.append("")

    lines.append("ראיות:")
    if state.evidence:
        for ev in state.evidence:
            lines.append(f"   • {ev.label}{'' if ev.exists else ' (לא בידי ' + plaintiff_title + ')'}")
    else:
        lines.append("   • לא צוינו ראיות")

    city = rules.suggest_court_city(state)
    if city:
        lines += ["", f"בית משפט מוצע: תביעות קטנות ב{city} (לפי מקום העסק או המגורים של הנתבע)"]

    lines += ["", "האם הכל נכון? אפשר לאשר (\"מאשר/ת\"), או לכתוב מה לתקן או להוסיף."]
    return "\n".join(lines)
