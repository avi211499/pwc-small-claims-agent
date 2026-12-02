"""Rules Engine: every procedural rule that can be checked in code, is checked in code.

These rules can't be "forgotten" by the model and can't be overridden by prompt
injection. Values (ceiling, fee, limitation) come from procedure_config.yaml, so a
yearly update is a one-line YAML change, not a prompt change.
"""

from __future__ import annotations

import re
from datetime import date

from . import knowledge
from .state import ClaimState, Flag

NON_PECUNIARY_WORDS = ("עוגמת נפש", "עגמת נפש", "נזק לא ממוני", "סבל", "אי נוחות", "אי-נוחות")


def fee_ils(amount: float) -> float:
    cfg = knowledge.procedure_config()
    return max(cfg.fee_min_ils, round(amount * cfg.fee_percent / 100, 2))


def _years_mentioned(state: ClaimState) -> list[int]:
    texts = [e.date or "" for e in state.events]
    texts += [c.date or "" for c in state.contacts]
    for key in ("purchase_date", "incident_date", "agreement_date", "flight_date", "lease_period",
                "apartment_returned_date"):
        texts.append(state.value(key) or "")
    years: list[int] = []
    for t in texts:
        years += [int(y) for y in re.findall(r"\b(19\d{2}|20\d{2})\b", t)]
        # short dates like 3.7.19 / 03/07/19 -> 2019
        years += [2000 + int(y) for y in re.findall(r"\b\d{1,2}[./]\d{1,2}[./](\d{2})\b", t)]
    return years


def suggest_court_city(state: ClaimState) -> str | None:
    """Jurisdiction: defendant's place of residence/business (default suggestion).
    Takes the last comma-separated part of the address as the city."""
    addr = state.value("defendant_address")
    if not addr:
        return None
    # ignore parts that are phones / numbers / labels (users sometimes add "טלפון 054-...")
    parts = [p.strip() for p in re.split(r"[,;\n]", addr) if p.strip()]
    parts = [p for p in parts if not re.search(r"\d{2,}[-\s]?\d{3,}|טל|טלפון|נייד|@", p)]
    city = next((p for p in reversed(parts) if not re.fullmatch(r"[\d\s/-]+", p)), None)
    return re.sub(r"^(?:רח'|רחוב)\s+", "", city) if city else None


def evaluate(state: ClaimState, today: date | None = None) -> list[Flag]:
    cfg = knowledge.procedure_config()
    today = today or date.today()
    flags: list[Flag] = []

    # R2 – only a private person may file
    if state.plaintiff_is_company:
        flags.append(Flag(code="R2_PLAINTIFF_COMPANY", severity="blocking",
                          message_he="בבית משפט לתביעות קטנות רק אדם פרטי (כולל עוסק מורשה או פטור) רשאי לתבוע. "
                                     "חברה בע\"מ, שותפות או עמותה צריכות להגיש תביעה בהליך רגיל, ובדרך כלל מומלץ להיעזר בעורך דין."))

    # R8 – subject matter outside small-claims jurisdiction
    if state.claim_type == "out_of_scope":
        flags.append(Flag(code="R8_OUT_OF_SCOPE", severity="blocking",
                          message_he=f"נראה שהעניין אינו מתאים לבית משפט לתביעות קטנות ({state.out_of_scope_reason or 'נושא מחוץ לסמכות'}). "
                                     "מומלץ לבדוק את הערכאה המתאימה (למשל בית הדין לעבודה בענייני שכר, בית המשפט לעניינים מנהליים בהחלטות של רשות, "
                                     "או המפקח על רישום המקרקעין בסכסוכי בית משותף) או להתייעץ עם עורך דין."))

    # R1 – amount above the ceiling
    total = state.total_claimed()
    if total > cfg.small_claims_ceiling_ils and not state.ceiling_waived:
        flags.append(Flag(code="R1_OVER_CEILING", severity="blocking",
                          message_he=f"סכום התביעה ({total:,.0f} ₪) גבוה מהתקרה בתביעות קטנות ({cfg.small_claims_ceiling_ils:,} ₪). "
                                     f"אפשר לוותר על ההפרש ולתבוע {cfg.small_claims_ceiling_ils:,} ₪, "
                                     "או להגיש בהליך רגיל בבית משפט השלום (בדרך כלל עם עורך דין). מה תעדיף/י?"))
    elif state.ceiling_waived and total > cfg.small_claims_ceiling_ils:
        flags.append(Flag(code="R1_WAIVED", severity="info",
                          message_he=f"התביעה תוגש על סך {cfg.small_claims_ceiling_ils:,} ₪ (התקרה), תוך ויתור על ההפרש."))

    # R3 – limitation (7 years; flights: 4 years under the Aviation Services Law, s.19)
    years = _years_mentioned(state)
    if state.claim_type == "flight":
        limit, why = cfg.flight_limitation_years, "תביעה לפי חוק שירותי תעופה מתיישנת"
    else:
        limit, why = cfg.limitation_years, "תביעה אזרחית מתיישנת בדרך כלל"
    if years and min(years) <= today.year - limit:
        flags.append(Flag(code="R3_LIMITATION", severity="warning",
                          message_he=f"חלק מהאירועים התרחשו לפני כ-{today.year - min(years)} שנים. {why} "
                                     f"אחרי {limit} שנים, ולכן מומלץ לבדוק זאת לפני ההגשה."))

    # R9 – no attempt to resolve with the defendant
    contacts_fv = state.fields.get("contacts")
    if contacts_fv and contacts_fv.asked_count > 0 and not state.contacts:
        flags.append(Flag(code="R9_NO_CONTACT", severity="info",
                          message_he="לא צוינה פנייה לנתבע לפני התביעה. זה לא חובה, אבל מומלץ לשלוח לו מכתב דרישה לפני ההגשה."))

    # R10 – non-pecuniary damages unusually high relative to direct damages
    non_pec = sum(d.amount_ils or 0 for d in state.damages if any(w in d.label for w in NON_PECUNIARY_WORDS))
    direct = total - non_pec
    if non_pec > 0 and direct > 0 and non_pec > direct:
        flags.append(Flag(code="R10_HIGH_NON_PECUNIARY", severity="info",
                          message_he="סכום עוגמת הנפש גבוה מהנזק הישיר. זו ההחלטה שלך, אבל כדאי לדעת: בית המשפט קובע "
                                     "פיצוי כזה לפי שיקול דעתו, סכום מוגזם עלול לפגוע באמינות, והאגרה מחושבת מהסכום הכולל."))

    return flags


def is_blocked(flags: list[Flag]) -> bool:
    return any(f.severity == "blocking" for f in flags)


def must_stop(flags: list[Flag]) -> bool:
    """Blocking flags that end the session (vs. R1, which waits for a choice)."""
    return any(f.code in ("R2_PLAINTIFF_COMPANY", "R8_OUT_OF_SCOPE") for f in flags)
