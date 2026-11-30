"""Regression tests for problems the full simulated-user eval found (see learning-log #20).
Each test is the smallest reproduction of what the real model did in a persona run."""

from conftest import extraction
from test_qa import clean_content
from test_render import ac_full_state

from agent import qa
from agent.confirm import build_summary
from agent.drafter import titles
from agent.extractor import apply_extraction
from agent.render import render
from agent.state import ClaimState, DamageItem, FieldStatus, FieldValue


def _set(s: ClaimState, **vals):
    for k, v in vals.items():
        s.fields[k] = FieldValue(value=v, status=FieldStatus.PROVIDED, source_quote=v)


# ---- over_ceiling persona: a contractor who is an individual business --------------------
def contractor_state() -> ClaimState:
    s = ac_full_state()
    s.claim_type = "service_provider"
    _set(s, defendant_name="שלמה בנאי, עוסק מורשה", defendant_address="רחוב הבונים 4, נתניה")
    s.fields["defendant_legal_name"] = FieldValue(status=FieldStatus.NOT_APPLICABLE)
    return s


def test_sole_trader_is_a_person_not_a_company():
    s = contractor_state()
    t = titles(s)
    assert t.defendant == "הנתבע" and not t.defendant_is_company and t.defendant_is_sole_trader
    md = render(s, clean_content()).claim_md
    assert "ע.מ." in md and "ח.פ." not in md
    assert "מנהל את עסקו בנתניה" in md


def test_company_marker_wins_over_sole_trader_words():
    s = contractor_state()
    _set(s, defendant_legal_name='בנאי עוסק מורשה בע"מ')
    assert titles(s).defendant == "הנתבעת"


# ---- over_ceiling persona: waiving the excess must not rewrite the damages ---------------
def test_waiver_keeps_original_damages_and_shows_waived_row():
    s = contractor_state()
    s.damages = [DamageItem(label="החזר הסכום ששולם לקבלן", amount_ils=55000, basis=None, source_quote="x")]
    shrunk = [DamageItem(label="החזר הסכום ששולם (לאחר ויתור)", amount_ils=39900, basis=None, source_quote="x")]
    notes = apply_extraction(s, extraction(ceiling_choice="waive", damages=shrunk))
    assert s.ceiling_waived and s.damages[0].amount_ils == 55000
    assert any("kept original amounts" in n for n in notes)
    md = render(s, clean_content()).claim_md
    assert "| החזר הסכום ששולם לקבלן | 55,000 ₪ |" in md
    assert "(15,100) ₪" in md and "**סכום התביעה:** 39,900 ₪" in md


def test_damages_can_still_change_after_a_waiver():
    s = contractor_state()
    s.ceiling_waived = True
    s.damages = [DamageItem(label="החזר", amount_ils=55000, basis=None, source_quote="x")]
    apply_extraction(s, extraction(damages=[DamageItem(label="החזר", amount_ils=50000, basis=None, source_quote="x")]))
    assert s.damages[0].amount_ils == 50000          # a real correction (not exactly the ceiling) is accepted


# ---- flight_cancel persona: a remedy the user wants but can't put a number on -------------
def flight_state() -> ClaimState:
    s = ac_full_state(gender="female")
    s.claim_type = "flight"
    s.damages = [DamageItem(label="פיצוי לפי חוק שירותי תעופה (2 נוסעים)", amount_ils=None, basis="החוק",
                            source_quote="פיצוי לפי החוק, לא יודעת כמה"),
                 DamageItem(label="לילה במלון ברומא", amount_ils=600, basis="אישור הזמנה", source_quote="600 ₪")]
    return s


def test_unknown_amount_stays_in_the_claim_as_a_placeholder():
    s = flight_state()
    assert s.list_complete("damages") and s.total_claimed() == 600
    md = render(s, clean_content()).claim_md
    assert "| פיצוי לפי חוק שירותי תעופה (2 נוסעים) | [יש להשלים: סכום פיצוי לפי חוק שירותי תעופה (2 נוסעים)] |" in md
    assert "**סכום התביעה:** 600 + [יש להשלים:" in md
    codes = [i.code for i in qa.validate(s, clean_content(), render(s, clean_content()))]
    assert "V2_AMOUNT_MISMATCH" not in codes


def test_unknown_amount_shown_in_confirmation_summary():
    out = build_summary(flight_state())
    assert "סכום לא ידוע" in out and "600 ₪ + סכומים לא ידועים" in out


def test_zero_amount_is_still_incomplete():
    s = flight_state()
    s.damages[1].amount_ils = 0
    assert not s.list_complete("damages")
