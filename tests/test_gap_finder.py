"""Gap Finder (dynamic, bounded questions) + the car-damage playbook."""

from conftest import FakeLLM, extraction
from test_orchestrator import AC_OPENING, upd
from test_planner import _answer_all
from test_render import ac_full_state

from agent import planner, qa
from agent.drafter import DraftContent, LegalGround, facts_payload
from agent.extractor import Extractor
from agent.gap_finder import GapFinder, GapQuestion, GapResult
from agent.orchestrator import Orchestrator, Session
from agent.render import render
from agent.state import ClaimState, FieldStatus, FieldValue


def gap_result(n=2):
    qs = [GapQuestion(key="second fault details!", label_he="פרטי התקלה השנייה",
                      question_he="מהי התקלה השנייה שהזכרת?", why_he="כדי לקשר אותה לאירוע"),
          GapQuestion(key="insurance_paid", label_he="תשלום הביטוח",
                      question_he="האם הביטוח שילם חלק מהתיקון?", why_he="כדי למנוע כפל"),
          GapQuestion(key="third", label_he="שלישי", question_he="?", why_he="."),
          GapQuestion(key="fourth", label_he="רביעי", question_he="?", why_he=".")]
    return GapResult(questions=qs[:n])


def _finish_story(state: ClaimState):
    """Answer every non-personal question, as a cooperative user would."""
    while qs := [q for q in planner.plan_next_questions(state) if q.group != "personal"]:
        planner.mark_asked(state, qs)
        _answer_all(state, qs)


def test_gap_finder_slugs_dedupes_and_caps():
    s = ClaimState(claim_type="other")
    specs = GapFinder(FakeLLM([gap_result(4)])).find(s)
    assert [f.key for f in specs] == ["gap_second_fault_details", "gap_insurance_paid", "gap_third"]   # max 3
    assert all(f.group == "gap" and f.priority == "optional" and f.max_asks == 1 for f in specs)


def test_gap_questions_come_before_personal_details_and_run_once():
    llm = FakeLLM([AC_OPENING])
    orch, session = Orchestrator(llm), Session()
    orch.handle(session, "קניתי מזגן...")
    _finish_story(session.state)
    llm.extractions = [extraction(), gap_result(2)]           # next turn: extractor, then the gap finder
    r = orch.handle(session, "...")
    assert [q.key for q in r.questions] == ["gap_second_fault_details", "gap_insurance_paid"]
    assert session.state.gap_check_done
    # next turn: the user answers one -> the other is skipped (implicit skip), personal details follow
    llm.extractions = [extraction(field_updates=[upd("gap_insurance_paid", "לא, שילמתי לבד")])]
    r2 = orch.handle(session, "לא, שילמתי לבד")
    assert {q.group for q in r2.questions} == {"personal"}
    assert session.state.field("gap_second_fault_details").status == FieldStatus.UNKNOWN


def test_empty_gap_result_goes_straight_to_personal_details():
    llm = FakeLLM([AC_OPENING])
    orch, session = Orchestrator(llm), Session()
    orch.handle(session, "קניתי מזגן...")
    _finish_story(session.state)
    llm.extractions = [extraction()]                          # FakeLLM returns an empty GapResult by default
    r = orch.handle(session, "...")
    assert {q.group for q in r.questions} == {"personal"}
    assert session.state.gap_check_done and not session.state.extra_specs


def test_extractor_accepts_gap_keys_only_when_they_exist():
    s = ClaimState(claim_type="other")
    ex = extraction(field_updates=[upd("gap_insurance_paid", "לא"), upd("made_up_key", "x")])
    assert [u.key for u in Extractor(FakeLLM([ex.model_copy(deep=True)])).extract(s, "לא", []).field_updates] == []
    s.extra_specs = GapFinder(FakeLLM([gap_result(2)])).find(s)
    out = Extractor(FakeLLM([ex])).extract(s, "לא", [])
    assert [u.key for u in out.field_updates] == ["gap_insurance_paid"]


def test_gap_answers_reach_the_drafter_facts():
    s = ac_full_state()
    s.extra_specs = GapFinder(FakeLLM([gap_result(1)])).find(s)
    s.fields["gap_second_fault_details"] = FieldValue(value="נורת מנוע", status=FieldStatus.PROVIDED)
    assert facts_payload(s)["gap_second_fault_details"]["value"] == "נורת מנוע"


# ---- car damage playbook ------------------------------------------------------
def car_state() -> ClaimState:
    s = ClaimState(claim_type="car_damage")
    for k, v in dict(incident_summary="הנתבע פגע ברכבי מאחור ברמזור", defendant_name="ישראל ישראלי",
                     relief_requested="החזר עלות התיקון").items():
        s.fields[k] = FieldValue(value=v, status=FieldStatus.PROVIDED, source_quote=v)
    return s


def test_car_playbook_asks_accident_details_first():
    qs = [q.key for q in planner.plan_next_questions(car_state())]
    assert qs[:2] == ["incident_date", "accident_location"]


def test_car_playbook_asks_damage_basis_and_insurance():
    s = car_state()
    asked = set()
    while qs := planner.plan_next_questions(s):
        asked |= {q.key for q in qs}
        planner.mark_asked(s, qs)
        _answer_all(s, qs)
    assert {"damaged_parts", "damage_basis", "insurance_claim", "defendant_vehicle"} <= asked


def test_tort_source_accepted_with_or_without_new_version_suffix():
    s = car_state()
    for text in ("הנתבע התרשל, כאמור בסעיף 35 לפקודת הנזיקין [נוסח חדש].",
                 "הנתבע התרשל, כאמור בסעיף 35 לפקודת הנזיקין."):
        c = DraftContent(summary_line="תביעה", parties=[], facts=[], settlement_attempts=[], damages_explanation=[],
                         assumptions=[], legal_grounds=[LegalGround(source_id="torts_negligence", text=text)])
        codes = [i.code for i in qa.validate(s, c, render(s, c))]
        assert not [x for x in codes if x.startswith("V4")], (text, codes)


# ---- fixes found by the simulated user (car accident run) ---------------------
def test_court_city_ignores_phone_numbers_in_address():
    from agent.rules import suggest_court_city
    s = ClaimState()
    for addr, city in [("רחוב ירושלים 1, ירושלים; טלפון 054-3216543", "ירושלים"),
                       ("רחוב ירושלים 1, ירושלים, 054-3216543", "ירושלים"),
                       ("רחוב הרצל 10, ראשון לציון", "ראשון לציון")]:
        s.fields["defendant_address"] = FieldValue(value=addr, status=FieldStatus.PROVIDED)
        assert suggest_court_city(s) == city, addr


def test_passive_fields_are_never_asked_but_shown_when_given():
    from agent.confirm import build_summary
    s = car_state()
    asked = set()
    while qs := planner.plan_next_questions(s):
        asked |= {q.key for q in qs}
        planner.mark_asked(s, qs)
        _answer_all(s, qs)
    assert not asked & {"defendant_phone", "additional_info"}
    assert "טלפון הנתבע" not in build_summary(s)
    s.fields["defendant_phone"] = FieldValue(value="054-3216543", status=FieldStatus.PROVIDED)
    assert "054-3216543" in build_summary(s)


def test_summary_labels_follow_plaintiff_gender():
    from agent.confirm import build_summary
    s = car_state()
    s.fields["plaintiff_gender"] = FieldValue(value="female", status=FieldStatus.PROVIDED)
    s.fields["plaintiff_vehicle"] = FieldValue(value="מאזדה 3", status=FieldStatus.PROVIDED)
    out = build_summary(s)
    assert "רכב התובעת: מאזדה 3" in out and "רכב התובע:" not in out


def test_confirm_phase_is_honest_when_nothing_changed():
    from agent.state import Phase
    llm = FakeLLM([extraction(user_intent="correct")])          # extractor found nowhere to put it
    orch = Orchestrator(llm)
    session = Session(state=ac_full_state())
    session.state.phase = Phase.CONFIRM
    r = orch.handle(session, "תוסיף את מספר הפקס שלו")
    assert "לא שיניתי" in r.reply and "עדכנתי" not in r.reply
    assert r.phase == Phase.CONFIRM


def test_defendant_phone_in_document_header():
    s = ac_full_state()
    s.fields["defendant_phone"] = FieldValue(value="03-1234567", status=FieldStatus.PROVIDED)
    from test_qa import clean_content
    assert "טל': 03-1234567" in render(s, clean_content()).claim_md
