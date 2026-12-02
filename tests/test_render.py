"""Drafter + template: the parts that must be exactly right are rendered from the State."""

import re

import pytest
from conftest import FakeLLM

from agent.drafter import DraftContent, Drafter, LegalGround, Paragraph, annexes, titles
from agent.orchestrator import Orchestrator, Session
from agent.render import render
from agent.state import (ClaimState, Contact, DamageItem, EvidenceItem, FieldStatus, FieldValue,
                         Phase)


def P(text, *src):
    return Paragraph(text=text, source_fields=list(src) or ["incident_summary"])


def ac_full_state(gender="male") -> ClaimState:
    """The golden-sample air-conditioner case, fully confirmed."""
    s = ClaimState(claim_type="defective_product")
    vals = dict(product_name="מזגן", purchase_date="3 ביולי", price_ils="3200", receipt_exists="כן",
                defendant_name="חנות X", defendant_legal_name='א.ב. מיזוג וחשמל בע"מ',
                defendant_address="רחוב הרצל 10, ראשון לציון", incident_summary="הפסיק לקרר",
                incident_date="16.7", relief_requested="החזר מלא + פיצוי",
                plaintiff_full_name="ישראל ישראלי", plaintiff_id_number="000000000",
                plaintiff_address="רח' הדוגמה 1, תל אביב", plaintiff_phone="050-0000000",
                plaintiff_email="example@example.com", plaintiff_gender=gender)
    for k, v in vals.items():
        s.fields[k] = FieldValue(value=v, status=FieldStatus.PROVIDED, source_quote=v)
    s.fields["defendant_id_number"] = FieldValue(status=FieldStatus.UNKNOWN)
    s.contacts = [Contact(date="17.7", channel="טלפון", summary="הובטח טכנאי, לא הגיע", documented=False, source_quote="x"),
                  Contact(date="2.8", channel="וואטסאפ", summary="לא נענה", documented=True, source_quote="x")]
    s.damages = [DamageItem(label="השבת מחיר המזגן", amount_ils=3200, basis="קבלה", source_quote="x"),
                 DamageItem(label="הוצאות: רכישת מאוורר", amount_ils=250, basis="קבלה", source_quote="x"),
                 DamageItem(label="עוגמת נפש", amount_ils=1000, basis=None, source_quote="x")]
    s.evidence = [EvidenceItem(label="קבלה על רכישת המזגן", exists=True, source_quote="x"),
                  EvidenceItem(label="תעודת אחריות", exists=True, source_quote="x"),
                  EvidenceItem(label="עדות שכן", exists=False, source_quote="x"),
                  EvidenceItem(label="צילום מסך וואטסאפ", exists=True, source_quote="x")]
    return s


def ac_content(settlement=True) -> DraftContent:
    return DraftContent(
        summary_line="תביעה כספית בגין מכירת מזגן פגום",
        parties=[P("התובע הוא אדם פרטי.", "plaintiff_full_name")],
        facts=[P("ביום 03.07.2026 רכש התובע מזגן. העתק הקבלה מצורף ומסומן **נספח 1**.", "purchase_date")],
        settlement_attempts=[P("ביום 17.07.2026 פנה התובע לנתבעת.", "contacts[0]")] if settlement else [],
        legal_grounds=[LegalGround(source_id="sale_law_s11", text='בניגוד לסעיף 11 לחוק המכר, התשכ"ח-1968.')],
        damages_explanation=[],
        assumptions=["הונחה שנת 2026 בתאריך הרכישה"],
    )


def test_amount_is_consistent_everywhere():
    md = render(ac_full_state(), ac_content()).claim_md
    assert md.count("4,450") >= 3                  # header, table total, relief paragraph
    assert "**סכום התביעה:** 4,450 ₪" in md


def test_annexes_numbered_only_for_evidence_in_hand():
    s = ac_full_state()
    assert [a["n"] for a in annexes(s)] == [1, 2, 3]
    md = render(s, ac_content()).claim_md
    assert "| 3 | צילום מסך וואטסאפ |" in md
    assert "עדות שכן" not in md


def test_unknown_field_becomes_visible_placeholder():
    r = render(ac_full_state(), ac_content())
    assert "[יש להשלים: ח.פ. של הנתבעת]" in r.claim_md
    assert "ח.פ. של הנתבעת" in r.placeholders
    assert "ח.פ. של הנתבעת" in r.guide_md          # and listed in the filing checklist


def test_paragraph_numbering_is_continuous():
    md = render(ac_full_state(), ac_content()).claim_md
    nums = [int(m) for m in re.findall(r"^(\d+)\. ", md, flags=re.M)]
    assert nums == list(range(1, len(nums) + 1))


def test_female_plaintiff_grammar():
    md = render(ac_full_state(gender="female"), ac_content()).claim_md
    assert "**התובעת:**" in md and "לשלם לתובעת" in md and "חתימת התובעת" in md
    assert "**התובע:**" not in md


def test_company_defendant_grammar_and_jurisdiction():
    md = render(ac_full_state(), ac_content()).claim_md
    assert "ולחייבה" in md
    assert "בבית משפט לתביעות קטנות בראשון לציון" in md
    assert "מנהלת את עסקה בראשון לציון" in md
    assert 'א.ב. מיזוג וחשמל בע"מ' in md


def test_section_letters_shift_without_settlement_section():
    md = render(ac_full_state(), ac_content(settlement=False)).claim_md
    assert "ג. ניסיונות" not in md
    assert "### ג. עילות התביעה" in md


def test_waived_ceiling_shows_capped_amount():
    s = ac_full_state()
    s.damages = [DamageItem(label="נזק", amount_ils=50000, basis=None, source_quote="x")]
    s.ceiling_waived = True
    md = render(s, ac_content()).claim_md
    assert "**סכום התביעה:** 39,900 ₪" in md
    assert "ויתור על ההפרש" in md


def test_guide_has_fee_and_unverified_sources_warning():
    g = render(ac_full_state(), ac_content()).guide_md
    assert "אגרה משוערת: **50 ₪** (1% מהסכום" in g
    assert "לא אומתו" not in g                      # the only cited source (sale_law_s11) is verified
    assert "הונחה שנת 2026" in g                    # assumptions surfaced to the user


def test_drafter_drops_legal_grounds_outside_allowlist():
    content = ac_content()
    content.legal_grounds.append(LegalGround(source_id="made_up_case_law", text="ע\"א 1234/20 פלוני"))
    drafter = Drafter(FakeLLM([content]))
    out = drafter.draft(ac_full_state())
    assert [g.source_id for g in out.legal_grounds] == ["sale_law_s11"]


def test_titles():
    assert titles(ac_full_state()).defendant == "הנתבעת"
    s = ClaimState(claim_type="rental_deposit")
    s.fields["defendant_name"] = FieldValue(value="משה כהן", status=FieldStatus.PROVIDED)
    assert titles(s).defendant == "הנתבע"


def test_draft_requires_confirmation():
    orch = Orchestrator(FakeLLM([]))
    session = Session(state=ac_full_state())
    with pytest.raises(RuntimeError):
        orch.draft(session)
    session.state.phase = Phase.DRAFT
    from test_qa import clean_content, judge_report
    orch.drafter.llm.extractions = [clean_content(), judge_report(5)]
    orch.draft(session)
    assert session.state.phase == Phase.DONE and session.draft is not None


def test_not_applicable_defendant_id_is_hidden():
    s = ac_full_state()
    s.fields["defendant_id_number"] = FieldValue(status=FieldStatus.NOT_APPLICABLE)
    md = render(s, ac_content()).claim_md
    assert "ח.פ." not in md.split("## כתב תביעה")[0]


def test_annexes_renumbered_by_first_mention():
    """Judge feedback: annexes were referenced 5, 4, 3, 2, 1. Renumber by first appearance."""
    from agent.drafter import renumber_annexes
    s = ac_full_state()                         # in hand: receipt(1), warranty(2), whatsapp(3)
    c = ac_content()
    c.facts = [P("צילום המסך מסומן **נספח 3**.", "contacts[1]"), P("הקבלה מסומנת **נספח 1**.", "purchase_date")]
    c.settlement_attempts = [P("תעודת האחריות **נספח 2**, וגם שוב **נספח 3**.", "contacts[0]")]
    c = renumber_annexes(s, c)
    assert c.facts[0].text.endswith("**נספח 1**.") and c.facts[1].text.endswith("**נספח 2**.")
    assert "**נספח 3**, וגם שוב **נספח 1**" in c.settlement_attempts[0].text
    md = render(s, c).claim_md
    assert "| 1 | צילום מסך וואטסאפ |" in md and "| 2 | קבלה על רכישת המזגן |" in md and "| 3 | תעודת אחריות |" in md
