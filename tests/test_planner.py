"""The Planner is the guarantee behind "focused, not flooding"."""

from agent import planner
from agent.state import ClaimState, FieldStatus, FieldValue


def provide(state: ClaimState, **values):
    for k, v in values.items():
        state.fields[k] = FieldValue(value=v, status=FieldStatus.PROVIDED, source_quote=v)


def ac_opening_state() -> ClaimState:
    """State after the assignment's opening message (air conditioner, 3,200, store X)."""
    s = ClaimState(claim_type="defective_product")
    provide(s, product_name="מזגן", price_ils="3200", defendant_name="X",
            incident_summary="המזגן התקלקל", relief_requested="החזר כספי או תיקון")
    return s


def test_never_more_than_three_questions():
    s = ac_opening_state()
    for _ in range(20):
        qs = planner.plan_next_questions(s)
        if not qs:
            break
        story = [q for q in qs if q.group != "personal"]
        assert len(story) <= planner.MAX_QUESTIONS
        assert planner.question_load(qs) <= planner.MAX_QUESTIONS
        planner.mark_asked(s, qs)
        planner.retire_exhausted_fields(s)


def _answer_all(state, qs):
    """Simulate a cooperative user: value fields get a value, list fields get a complete item."""
    from agent.state import Contact, DamageItem, EvidenceItem
    for q in qs:
        if q.key == "contacts":
            state.contacts = [Contact(date="17.7", channel="טלפון", summary="x", documented=False, source_quote="x")]
        elif q.key == "damages":
            state.damages = [DamageItem(label="השבה", amount_ils=3200, basis=None, source_quote="x")]
        elif q.key == "evidence":
            state.evidence = [EvidenceItem(label="קבלה", exists=True, source_quote="x")]
        else:
            fv = state.field(q.key)
            fv.status, fv.value = FieldStatus.PROVIDED, "x"


def test_first_turns_ask_what_the_assignment_expects():
    """Turn 1: purchase date + receipt. Turn 2: the store's full details and address."""
    s = ac_opening_state()
    t1 = planner.plan_next_questions(s)
    assert [q.key for q in t1] == ["purchase_date", "receipt_exists"]
    planner.mark_asked(s, t1)
    _answer_all(s, t1)
    t2 = [q.key for q in planner.plan_next_questions(s)]
    assert t2 == ["defendant_address", "defendant_legal_name", "defendant_id_number"]


def test_cooperative_user_reaches_summary_in_five_turns():
    s = ac_opening_state()
    turns = 0
    while qs := planner.plan_next_questions(s):
        planner.mark_asked(s, qs)
        _answer_all(s, qs)
        turns += 1
    assert turns == 5


def test_does_not_ask_what_is_already_known():
    s = ac_opening_state()
    asked = set()
    while qs := planner.plan_next_questions(s):
        asked |= {q.key for q in qs}
        planner.mark_asked(s, qs)
        planner.retire_exhausted_fields(s)
    assert not asked & {"product_name", "price_ils", "defendant_name", "incident_summary", "relief_requested"}


def test_personal_details_come_last():
    s = ac_opening_state()
    seen_personal = False
    while qs := planner.plan_next_questions(s):
        groups = {q.group for q in qs}
        if "personal" in groups:
            seen_personal = True
            assert groups == {"personal"}      # never mixed with the story
        else:
            assert not seen_personal           # no story questions after personal ones
        planner.mark_asked(s, qs)
        planner.retire_exhausted_fields(s)
    assert seen_personal


def test_unanswered_field_is_retired_not_looped():
    s = ac_opening_state()
    fv = s.field("purchase_date")
    fv.asked_count = 2                         # asked twice, never answered
    planner.retire_exhausted_fields(s)
    assert s.field("purchase_date").status == FieldStatus.UNKNOWN
    assert "purchase_date" not in [q.key for q in planner.plan_next_questions(s)]


def test_optional_fields_asked_only_once():
    s = ac_opening_state()
    s.field("defendant_id_number").asked_count = 1
    planner.retire_exhausted_fields(s)
    assert s.field("defendant_id_number").status == FieldStatus.UNKNOWN


def test_interview_terminates():
    s = ac_opening_state()
    turns = 0
    while qs := planner.plan_next_questions(s):
        planner.mark_asked(s, qs)
        planner.retire_exhausted_fields(s)
        turns += 1
        assert turns < 30
    assert s.is_ready_for_confirmation()


def test_contacts_without_details_are_still_asked():
    """Regression (found in the first real-model run): "I contacted them 3 times" produced
    3 contacts with no date/channel, the list looked 'answered', and the agent never asked
    when/how. Incomplete list items must keep the field open."""
    from agent.state import Contact
    s = ac_opening_state()
    s.contacts = [Contact(date=None, channel=None, summary="פנייה", documented=None, source_quote="3 פעמים")
                  for _ in range(3)]
    assert s.field("contacts").status == FieldStatus.MISSING
    asked = set()
    while qs := planner.plan_next_questions(s):
        asked |= {q.key for q in qs}
        planner.mark_asked(s, qs)
        planner.retire_exhausted_fields(s)
    assert "contacts" in asked


def test_complete_contacts_count_as_answered():
    from agent.state import Contact
    s = ac_opening_state()
    s.contacts = [Contact(date="17.7", channel="טלפון", summary="הובטח טכנאי", documented=False, source_quote="x")]
    assert s.field("contacts").status == FieldStatus.PROVIDED


def test_explicit_unknown_contacts_are_respected():
    from agent.state import Contact
    s = ac_opening_state()
    s.contacts = [Contact(date=None, channel=None, summary="פנייה", documented=None, source_quote="x")]
    s.field("contacts").status = FieldStatus.UNKNOWN          # user: "I don't remember the dates"
    assert s.field("contacts").status == FieldStatus.UNKNOWN
