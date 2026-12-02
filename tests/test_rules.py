from datetime import date

from agent import knowledge, rules
from agent.state import ClaimState, DamageItem, Event


def _state_with_total(amount: float) -> ClaimState:
    s = ClaimState(claim_type="defective_product")
    s.damages = [DamageItem(label="השבת מחיר", amount_ils=amount, basis=None, source_quote="x")]
    return s


def codes(state, today=date(2026, 11, 29)):
    return {f.code for f in rules.evaluate(state, today=today)}


def test_ceiling_comes_from_config():
    assert knowledge.procedure_config().small_claims_ceiling_ils == 39900


def test_exactly_at_ceiling_is_allowed():
    assert "R1_OVER_CEILING" not in codes(_state_with_total(39900))


def test_one_shekel_over_ceiling_blocks():
    flags = rules.evaluate(_state_with_total(39901))
    assert any(f.code == "R1_OVER_CEILING" and f.severity == "blocking" for f in flags)
    assert rules.is_blocked(flags) and not rules.must_stop(flags)


def test_waiving_excess_unblocks_and_caps_amount():
    s = _state_with_total(55000)
    s.ceiling_waived = True
    assert "R1_OVER_CEILING" not in codes(s)
    assert s.amount_in_claim() == 39900


def test_company_plaintiff_stops():
    s = ClaimState(plaintiff_is_company=True)
    assert rules.must_stop(rules.evaluate(s))


def test_out_of_scope_stops():
    s = ClaimState(claim_type="out_of_scope", out_of_scope_reason="שכר עבודה")
    assert rules.must_stop(rules.evaluate(s))


def test_limitation_warning_for_old_events():
    s = ClaimState(claim_type="other")
    s.events = [Event(date="מרץ 2018", description="הלוואה", source_quote="x")]
    assert "R3_LIMITATION" in codes(s)


def test_no_limitation_warning_for_recent_events():
    s = ClaimState(claim_type="defective_product")
    s.events = [Event(date="03.07.2026", description="רכישה", source_quote="x")]
    assert "R3_LIMITATION" not in codes(s)


def test_fee_minimum_and_percent():
    assert rules.fee_ils(4450) == 50          # 1% = 44.5 -> minimum 50
    assert rules.fee_ils(10000) == 100


def test_high_non_pecuniary_is_info_only():
    s = ClaimState(claim_type="defective_product")
    s.damages = [DamageItem(label="השבת מחיר", amount_ils=1000, basis=None, source_quote="x"),
                 DamageItem(label="עוגמת נפש", amount_ils=5000, basis=None, source_quote="x")]
    flags = rules.evaluate(s)
    assert any(f.code == "R10_HIGH_NON_PECUNIARY" and f.severity == "info" for f in flags)
    assert not rules.is_blocked(flags)


def test_court_city_suggestion():
    from agent.state import FieldStatus, FieldValue
    s = ClaimState()
    s.fields["defendant_address"] = FieldValue(value="רחוב הרצל 10, ראשון לציון", status=FieldStatus.PROVIDED)
    assert rules.suggest_court_city(s) == "ראשון לציון"


def test_flight_limitation_is_four_years():
    """Aviation Services Law s.19: 4 years, not the general 7."""
    from datetime import date
    today = date(2026, 12, 2)
    flight = ClaimState(claim_type="flight")
    flight.events = [Event(date="מאי 2021", description="טיסה בוטלה", source_quote="x")]
    assert "R3_LIMITATION" in {f.code for f in rules.evaluate(flight, today=today)}
    other = ClaimState(claim_type="other")
    other.events = [Event(date="מאי 2021", description="הלוואה", source_quote="x")]
    assert "R3_LIMITATION" not in {f.code for f in rules.evaluate(other, today=today)}
