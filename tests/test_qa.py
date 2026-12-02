"""QA: deterministic validators + the judge/revise loop."""

from conftest import FakeLLM
from test_render import P, ac_full_state

from agent import qa
from agent.drafter import DraftContent, LegalGround
from agent.judge import CriterionScore, JudgeFinding, JudgeReport
from agent.orchestrator import MAX_REVISIONS, Orchestrator, Session
from agent.render import render
from agent.state import Phase


def clean_content(**overrides) -> DraftContent:
    base = dict(
        summary_line="תביעה כספית בגין מכירת מזגן פגום וסירוב הנתבעת לתקנו",
        parties=[P("התובע הוא אדם פרטי אשר רכש מהנתבעת מזגן.", "product_name")],
        facts=[
            P("ביום 03.07.2026 רכש התובע מהנתבעת מזגן בתמורה לסך של 3,200 ₪. העתק הקבלה מצורף ומסומן **נספח 1**, "
              "ותעודת האחריות מסומנת **נספח 2**.", "purchase_date", "price_ils"),
            P("ביום 16.07.2026 הפסיק המזגן לקרר.", "incident_date"),
        ],
        settlement_attempts=[
            P("ביום 17.07.2026 פנה התובע לנתבעת בטלפון, והובטח לו כי יישלח טכנאי. טכנאי לא הגיע.", "contacts[0]"),
            P("ביום 02.08.2026 פנה התובע לנתבעת בוואטסאפ ולא נענה. צילום המסך מסומן **נספח 3**.", "contacts[1]"),
        ],
        legal_grounds=[LegalGround(source_id="sale_law_s11",
                                   text='הנתבעת מכרה לתובע מוצר שאינו תקין, בניגוד לסעיף 11 לחוק המכר, התשכ"ח-1968.')],
        damages_explanation=[P("בשל התקלה נאלץ התובע לרכוש מאוורר בסך 250 ₪.", "damages[1]")],
        assumptions=["הונחה שנת 2026"],
    )
    base.update(overrides)
    return DraftContent(**base)


def codes(content, state=None):
    state = state or ac_full_state()
    return [i.code for i in qa.validate(state, content, render(state, content))]


def judge_report(score=5, failing=None) -> JudgeReport:
    failing = failing or []
    return JudgeReport(summary="ok", scores=[
        CriterionScore(criterion=c, score=(2 if c in failing else score),
                       findings=[JudgeFinding(quote="x", problem="בעיה", suggestion="תקן")] if c in failing else [])
        for c in ("faithfulness", "clarity", "hebrew", "tone", "relief_link")])


# ---- deterministic validators -------------------------------------------------
def test_clean_content_has_no_errors_or_warnings():
    issues = qa.validate(ac_full_state(), clean_content(), render(ac_full_state(), clean_content()))
    assert [i.code for i in issues if i.severity != "info"] == []


def test_invented_amount_is_caught():
    c = clean_content(damages_explanation=[P("נגרמו לתובע הוצאות נסיעה בסך 800 ₪.", "damages[1]")])
    assert "V2_UNKNOWN_AMOUNT" in codes(c)


def test_unknown_annex_and_unreferenced_annex():
    c = clean_content(facts=[P("ביום 03.07.2026 רכש התובע מזגן. ראו **נספח 7**.", "purchase_date")])
    found = codes(c)
    assert "V3_UNKNOWN_ANNEX" in found
    assert "V3_UNREFERENCED_ANNEX" in found        # annexes 1, 2 no longer referenced


def test_case_law_is_forbidden():
    c = clean_content(legal_grounds=[LegalGround(source_id="sale_law_s11",
                                                 text='כפי שנפסק בע"א 1234/20 פלוני נ\' אלמוני, המוכר אחראי.')])
    assert "V4_CASE_LAW" in codes(c)


def test_law_outside_allowlist_is_caught():
    c = clean_content(legal_grounds=[LegalGround(source_id="sale_law_s11",
                                                 text='הנתבעת הפרה את חוק הגנת הפרטיות, התשמ"א-1981.')])
    assert "V4_UNKNOWN_LAW" in codes(c)


def test_section_outside_allowlist_is_caught():
    c = clean_content(legal_grounds=[LegalGround(source_id="sale_law_s11",
                                                 text='בניגוד לסעיף 22 לחוק המכר, התשכ"ח-1968.')])
    assert "V4_UNKNOWN_SECTION" in codes(c)


def test_allowed_section_range_passes():
    c = clean_content(legal_grounds=[LegalGround(source_id="sale_law_s14_15",
                                                 text='התובע הודיע לנתבעת מיד, כנדרש בסעיפים 14-15 לחוק המכר, התשכ"ח-1968.')])
    assert not [x for x in codes(c) if x.startswith("V4")]


def test_invented_date_is_caught():
    c = clean_content(facts=clean_content().facts + [P("ביום 25.07.2026 שלח התובע מכתב.", "contacts[0]")])
    assert "V5_UNKNOWN_DATE" in codes(c)


def test_paragraph_citing_nonexistent_fact():
    c = clean_content(facts=[P("ביום 03.07.2026 רכש התובע מזגן. **נספח 1** **נספח 2**", "credit_card_number")])
    assert "V5_BAD_SOURCE" in codes(c)


def test_chronology_warning():
    f = clean_content().facts
    assert "V7_CHRONOLOGY" in codes(clean_content(facts=[f[1], f[0]]))


def test_markdown_leftovers_and_english():
    c = clean_content(parties=[P("## התובע is a private person living here", "plaintiff_full_name")])
    found = codes(c)
    assert "V8_MARKDOWN" in found and "V8_ENGLISH" in found


def test_gender_mismatch_plaintiff_and_defendant():
    c = clean_content(parties=[P("התובעת היא אדם פרטי אשר רכשה מהנתבע מזגן.", "product_name")])
    msgs = [i.message_he for i in qa.validate(ac_full_state(), c, render(ac_full_state(), c))
            if i.code == "V9_GENDER"]
    assert any("התובעת" in m for m in msgs) and any("הנתבע\"" in m for m in msgs)


def test_prefixed_forms_are_checked_too():
    c = clean_content(parties=[P("התובע פנה לנתבע.", "product_name")])   # "לנתבע" (masc) vs company
    assert "V9_GENDER" in codes(c)


def test_placeholders_are_info_only():
    issues = qa.validate(ac_full_state(), clean_content(), render(ac_full_state(), clean_content()))
    ph = [i for i in issues if i.code == "V6_PLACEHOLDER"]
    assert ph and all(i.severity == "info" for i in ph)


# ---- judge / revise loop ------------------------------------------------------
def _draft_session(llm):
    orch = Orchestrator(llm)
    session = Session(state=ac_full_state())
    session.state.phase = Phase.DRAFT
    return orch, session


def test_clean_draft_passes_without_revision():
    llm = FakeLLM([clean_content(), judge_report(5)])
    orch, session = _draft_session(llm)
    orch.draft(session)
    assert session.qa.revisions == 0 and session.qa.passed
    assert "הערות בקרת איכות" not in session.draft.guide_md


def test_deterministic_error_is_revised_before_judging():
    bad = clean_content(damages_explanation=[P("הוצאות נסיעה בסך 800 ₪.", "damages[1]")])
    llm = FakeLLM([bad, clean_content(), judge_report(5)])     # draft, revise, judge
    orch, session = _draft_session(llm)
    orch.draft(session)
    h = session.qa.history
    assert h[0].errors == 1 and h[0].judge_avg is None       # judge skipped on a dirty draft
    assert h[1].errors == 0 and h[1].judge_avg == 5
    assert session.qa.passed


def test_judge_findings_trigger_revision():
    llm = FakeLLM([clean_content(), judge_report(5, failing=["tone"]), clean_content(), judge_report(5)])
    orch, session = _draft_session(llm)
    orch.draft(session)
    assert session.qa.revisions == 1 and session.qa.passed


def test_loop_is_bounded_and_leftovers_reach_the_user():
    bad = clean_content(damages_explanation=[P("הוצאות נסיעה בסך 800 ₪.", "damages[1]")])
    llm = FakeLLM([bad] * (MAX_REVISIONS + 1))
    orch, session = _draft_session(llm)
    orch.draft(session)
    assert session.qa.revisions == MAX_REVISIONS
    assert not session.qa.passed
    assert "800" in session.draft.guide_md                   # shown in the QA notes, not hidden
    assert session.state.phase == Phase.DONE


def test_judge_report_normalization():
    r = JudgeReport(summary="", scores=[CriterionScore(criterion="tone", score=9, findings=[])]).normalized()
    assert len(r.scores) == 5
    assert next(s for s in r.scores if s.criterion == "tone").score == 5
    assert {s.criterion for s in r.failing()} == {"faithfulness", "clarity", "hebrew", "relief_link"}


def test_allowlist_law_names_and_sections_are_parsed():
    """Regression: 'סעיף' ends with a final pe (ף). A regex written for 'סעיפ' silently
    failed to parse single-section citations."""
    laws = qa._allowed_laws(ac_full_state())
    assert laws["חוק המכר"] == {"7", "9", "11", "14", "15", "16", "17", "28"}
    assert "*" in laws["חוק החוזים (תרופות בשל הפרת חוזה)"]
    assert all(not name.startswith("סעיף") for name in laws)


def test_subsection_and_and_list_citations_are_checked():
    """'סעיף 11(ב)' and 'סעיפים 7 ו-9' must be parsed, both on the allowlist side and in the draft."""
    ok = clean_content(legal_grounds=[LegalGround(source_id="sale_law_s7_9",
                                                  text='בהתאם לסעיפים 7 ו-9 לחוק המכר, התשכ"ח-1968.')])
    assert "V4_UNKNOWN_SECTION" not in codes(ok)
    bad = clean_content(legal_grounds=[LegalGround(source_id="sale_law_s11",
                                                   text='בהתאם לסעיפים 7 ו-22 לחוק המכר, התשכ"ח-1968.')])
    assert "V4_UNKNOWN_SECTION" in codes(bad)
    bad_sub = clean_content(legal_grounds=[LegalGround(source_id="sale_law_s11",
                                                       text='בהתאם לסעיף 22(א) לחוק המכר, התשכ"ח-1968.')])
    assert "V4_UNKNOWN_SECTION" in codes(bad_sub)


def test_two_letter_section_suffix_is_parsed():
    """Sections like '25יד' (two Hebrew letters) must parse as one section, not be skipped."""
    from agent.knowledge import legal_sources
    srcs = legal_sources()
    laws = {}
    orig = qa.allowed_sources
    try:
        qa.allowed_sources = lambda s: [srcs["rental_s25yd"]]
        laws = qa._allowed_laws(None)
    finally:
        qa.allowed_sources = orig
    assert laws["חוק השכירות והשאילה"] == {"25יד"}


def test_regulation_citations_are_parsed_and_checked():
    """'תקנות 10 ו-11 לתקנות ...' cites regulations; the whole-regulations entry keeps '*'."""
    from agent.knowledge import legal_sources
    srcs = legal_sources()
    orig = qa.allowed_sources
    try:
        qa.allowed_sources = lambda s: [srcs["warranty_r10_11"]]
        laws = qa._allowed_laws(None)
        assert laws["תקנות הגנת הצרכן (אחריות ושירות לאחר מכירה)"] == {"10", "11"}
        qa.allowed_sources = lambda s: [srcs["warranty_regs"]]
        assert "*" in qa._allowed_laws(None)["תקנות הגנת הצרכן (אחריות ושירות לאחר מכירה)"]
    finally:
        qa.allowed_sources = orig
