"""Preview mode: a scripted, offline stand-in for the LLM (the air-conditioner scenario).

Used ONLY to look at / test the UI without an API key, and as a demo fallback if the
network fails. The UI shows a clear banner whenever it is active; it never pretends to
be the real agent. The Planner, Rules, QA and rendering are the real code paths; only
the four LLM calls (extract / interview / draft / judge) are scripted.
"""

from __future__ import annotations

import json

from .drafter import DraftContent, LegalGround, Paragraph
from .extractor import ExtractionResult, FieldUpdate
from .gap_finder import GapResult
from .judge import CriterionScore, JudgeReport
from .llm import UsageTracker
from .state import Contact, DamageItem, EvidenceItem, Event

PREVIEW_BANNER = "🧪 מצב תצוגה מקדימה: התשובות של המודל מדומות (תרחיש המזגן). זה לא הסוכן האמיתי."

# What the user types, turn by turn (the UI offers them as "next message" suggestions)
SCRIPT_USER_MESSAGES = [
    "קניתי מזגן בסכום 3,200 ₪ בחנות X, המזגן התקלקל אחרי שבועיים, פניתי לחנות 3 פעמים והם מסרבים להחזיר כסף או לתקן. אני רוצה לתבוע אותם.",
    "קניתי ב-3 ביולי. יש לי קבלה וגם תעודת אחריות.",
    "השם המלא זה א.ב. מיזוג וחשמל בע\"מ, רחוב הרצל 10, ראשון לציון. ח.פ. אין לי מושג.",
    "ב-16.7 הוא הפסיק לקרר. ב-17.7 התקשרתי ואמרו שישלחו טכנאי ולא הגיע אף אחד. ב-24.7 הגעתי לחנות ואמרו שזה לא באחריות שלהם. ב-2.8 שלחתי וואטסאפ ולא ענו, יש לי צילום מסך.",
    "אני רוצה את כל ה-3,200 בחזרה, וגם 250 ₪ על מאוורר שקניתי, וגם 1,000 ₪ עוגמת נפש. יש צילום מסך של הוואטסאפ ותעודת אחריות.",
    "ישראל ישראלי, ת\"ז 000000000, רח' הדוגמה 1, תל אביב, 050-0000000, example@example.com. תובע.",
    "מאשר, הכל נכון",
]


def _u(key, value, status="provided"):
    return FieldUpdate(key=key, value=value, status=status, source_quote=value or "אין לי מושג")


def _x(**kw) -> ExtractionResult:
    base = dict(claim_type=None, out_of_scope_reason=None, plaintiff_is_company=False, field_updates=[],
                events=None, contacts=None, damages=None, evidence=None, conflicts=[],
                user_intent="provide_info", user_question=None, injection_attempt=False, ceiling_choice=None)
    base.update(kw)
    return ExtractionResult(**base)


_EVENTS = [Event(date="3 ביולי", description="רכישת המזגן", source_quote="קניתי ב-3 ביולי")]
_EVIDENCE = [EvidenceItem(label="קבלה על רכישת המזגן", exists=True, source_quote="יש לי קבלה"),
             EvidenceItem(label="תעודת אחריות", exists=True, source_quote="תעודת אחריות")]
_CONTACTS = [
    Contact(date="17.7", channel="טלפון", summary="הובטח שיישלח טכנאי; טכנאי לא הגיע", documented=False, source_quote="ב-17.7 התקשרתי"),
    Contact(date="24.7", channel="הגעה לחנות", summary="נמסר שהתקלה אינה באחריות החנות", documented=False, source_quote="ב-24.7 הגעתי לחנות"),
    Contact(date="2.8", channel="וואטסאפ", summary="לא התקבלה תשובה", documented=True, source_quote="ב-2.8 שלחתי וואטסאפ"),
]

SCRIPT_EXTRACTIONS = [
    _x(claim_type="defective_product", field_updates=[
        _u("product_name", "מזגן"), _u("price_ils", "3200"), _u("defendant_name", "חנות X"),
        _u("incident_summary", "המזגן התקלקל כשבועיים לאחר הרכישה"),
        _u("relief_requested", "החזר כספי או תיקון")]),
    _x(field_updates=[_u("purchase_date", "3 ביולי"), _u("receipt_exists", "כן")],
       events=_EVENTS, evidence=_EVIDENCE),
    _x(field_updates=[_u("defendant_legal_name", 'א.ב. מיזוג וחשמל בע"מ'),
                      _u("defendant_address", "רחוב הרצל 10, ראשון לציון"),
                      _u("defendant_id_number", None, "unknown")]),
    _x(field_updates=[_u("incident_date", "16.7"), _u("technician_visit", "הובטח טכנאי, לא הגיע")],
       events=_EVENTS + [Event(date="16.7", description="המזגן הפסיק לקרר", source_quote="ב-16.7 הוא הפסיק לקרר")],
       contacts=_CONTACTS),
    _x(field_updates=[_u("relief_requested", "החזר מלא + הוצאות + עוגמת נפש"), _u("warranty_exists", "כן")],
       damages=[DamageItem(label="השבת מחיר המזגן", amount_ils=3200, basis="קבלה", source_quote="כל ה-3,200"),
                DamageItem(label="הוצאות: רכישת מאוורר", amount_ils=250, basis=None, source_quote="250 ₪ על מאוורר"),
                DamageItem(label="עוגמת נפש", amount_ils=1000, basis=None, source_quote="1,000 ₪ עוגמת נפש")],
       evidence=_EVIDENCE + [EvidenceItem(label="צילום מסך של הודעת הוואטסאפ מיום 2.8", exists=True,
                                          source_quote="יש צילום מסך")]),
    _x(field_updates=[_u("plaintiff_full_name", "ישראל ישראלי"), _u("plaintiff_id_number", "000000000"),
                      _u("plaintiff_address", "רח' הדוגמה 1, תל אביב"), _u("plaintiff_phone", "050-0000000"),
                      _u("plaintiff_email", "example@example.com"), _u("plaintiff_gender", "male")]),
    _x(user_intent="confirm"),
]


def _p(text, *src):
    return Paragraph(text=text, source_fields=list(src))


SCRIPT_DRAFT = DraftContent(
    summary_line="תביעה כספית בגין מכירת מזגן פגום וסירוב הנתבעת לתקנו או להשיב את התמורה",
    parties=[_p("התובע הוא אדם פרטי, אשר רכש מהנתבעת מזגן לשימוש ביתי.", "product_name")],
    facts=[
        _p("ביום 03.07.2026 רכש התובע מהנתבעת מזגן, בתמורה לסך של 3,200 ₪. העתק הקבלה מצורף ומסומן **נספח 1**, "
           "והעתק תעודת האחריות מצורף ומסומן **נספח 2**.", "purchase_date", "price_ils", "evidence[0]", "evidence[1]"),
        _p("ביום 16.07.2026, כשבועיים לאחר הרכישה, הפסיק המזגן לקרר.", "incident_date"),
    ],
    settlement_attempts=[
        _p("ביום 17.07.2026 פנה התובע לנתבעת בטלפון ודיווח על התקלה. נציג הנתבעת הודיע כי יישלח טכנאי, "
           "אולם טכנאי לא הגיע.", "contacts[0]"),
        _p("ביום 24.07.2026 הגיע התובע לחנות הנתבעת, ונמסר לו כי התקלה אינה מכוסה באחריות.", "contacts[1]"),
        _p("ביום 02.08.2026 פנה התובע לנתבעת בהודעת וואטסאפ, ולא נענה. צילום המסך מצורף ומסומן **נספח 3**.",
           "contacts[2]", "evidence[2]"),
    ],
    legal_grounds=[
        LegalGround(source_id="sale_law_s11",
                    text='הנתבעת מכרה לתובע מוצר שאינו תקין ואינו מתאים למטרה שלשמה נרכש, בניגוד לסעיף 11 לחוק המכר, התשכ"ח-1968.'),
        LegalGround(source_id="contracts_remedies",
                    text='הנתבעת הפרה את ההסכם עם התובע, ועל כן זכאי התובע להשבת התמורה ולפיצוי בגין נזקיו, '
                         'לפי חוק החוזים (תרופות בשל הפרת חוזה), התשל"א-1970.'),
    ],
    damages_explanation=[
        _p("בשל התקלה נאלץ התובע לרכוש מאוורר בסך 250 ₪, ונותר ללא מיזוג בחודשי הקיץ.", "damages[1]", "damages[2]"),
    ],
    assumptions=["בתאריכים שנמסרו בלי שנה (3 ביולי, 16.7, 17.7, 24.7, 2.8) הונחה שנת 2026"],
)

SCRIPT_JUDGE = JudgeReport(summary="הטיוטה ברורה, עובדתית ונאמנה לעובדות שאושרו.", scores=[
    CriterionScore(criterion=c, score=5, findings=[])
    for c in ("faithfulness", "clarity", "hebrew", "tone", "relief_link")])


class PreviewLLM:
    """Scripted LLM: extraction by turn, interviewer text from the real planned questions."""

    model = "preview (scripted)"

    def __init__(self):
        self.usage = UsageTracker()
        self.turn = 0

    def parse(self, *, system, user, output_model, effort, purpose):
        if output_model is ExtractionResult:
            idx = min(self.turn, len(SCRIPT_EXTRACTIONS) - 1)
            self.turn += 1
            return SCRIPT_EXTRACTIONS[idx].model_copy(deep=True)
        if output_model is DraftContent:
            return SCRIPT_DRAFT.model_copy(deep=True)
        if output_model is GapResult:
            return GapResult(questions=[])          # the scripted case is already complete
        if output_model is JudgeReport:
            return SCRIPT_JUDGE.model_copy(deep=True)
        raise ValueError(f"preview mode has no script for {output_model.__name__}")

    def text(self, *, system, user, effort, purpose):
        payload = json.loads(user)
        lines = ["(תגובה מדומה)"]
        lines += payload.get("NOTICES") or []
        questions = payload.get("QUESTIONS") or []
        if questions:
            lines.append("כמה שאלות כדי להמשיך:")
            lines += [f"{i}. {q['ask']}" + (f" ({q['why']})" if q.get("why") else "")
                      for i, q in enumerate(questions, start=1)]
        return "\n".join(lines)
