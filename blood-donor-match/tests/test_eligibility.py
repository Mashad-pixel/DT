"""Unit tests for the pure donor eligibility rules (no server and no database)."""

from datetime import date, timedelta

import pytest

from app.services.eligibility import age_on, evaluate_donor

TODAY = date(2026, 11, 29)


def _check(**overrides):
    params = {
        "dob": date(1990, 1, 1),
        "weight_kg": 70.0,
        "sex": "male",
        "last_donation_date": None,
        "deferred_until": None,
        "today": TODAY,
    }
    params.update(overrides)
    return evaluate_donor(**params)


def test_age_counts_birthday_on_the_day_itself() -> None:
    assert age_on(date(2008, 11, 29), TODAY) == 18
    assert age_on(date(2008, 11, 30), TODAY) == 17


@pytest.mark.parametrize(
    ("age", "expected_eligible"),
    [(17, False), (18, True), (65, True), (66, False)],
)
def test_age_boundaries_are_18_to_65_inclusive(age: int, expected_eligible: bool) -> None:
    dob = date(TODAY.year - age, TODAY.month, TODAY.day)
    result = _check(dob=dob)
    assert result.eligible is expected_eligible
    if not expected_eligible:
        assert any("Age" in reason for reason in result.reasons)


@pytest.mark.parametrize(
    ("weight", "expected_eligible"),
    [(49.9, False), (50.0, True)],
)
def test_weight_boundary_is_50_kg(weight: float, expected_eligible: bool) -> None:
    result = _check(weight_kg=weight)
    assert result.eligible is expected_eligible


def test_male_donor_waiting_period_is_90_days_with_inclusive_boundary() -> None:
    too_soon = _check(last_donation_date=TODAY - timedelta(days=89))
    assert too_soon.eligible is False
    assert too_soon.next_eligible_date == TODAY + timedelta(days=1)

    exactly_90 = _check(last_donation_date=TODAY - timedelta(days=90))
    assert exactly_90.eligible is True
    assert exactly_90.next_eligible_date is None


def test_female_donor_waiting_period_is_120_days_with_inclusive_boundary() -> None:
    too_soon = _check(sex="female", last_donation_date=TODAY - timedelta(days=119))
    assert too_soon.eligible is False
    assert too_soon.next_eligible_date == TODAY + timedelta(days=1)

    exactly_120 = _check(sex="female", last_donation_date=TODAY - timedelta(days=120))
    assert exactly_120.eligible is True


def test_never_donated_donor_is_eligible() -> None:
    result = _check(last_donation_date=None)
    assert result.eligible is True
    assert result.reasons == ()
    assert result.next_eligible_date is None


def test_deferral_blocks_until_day_after_end_date() -> None:
    deferred_today = _check(deferred_until=TODAY)
    assert deferred_today.eligible is True

    deferred_tomorrow = _check(deferred_until=TODAY + timedelta(days=1))
    assert deferred_tomorrow.eligible is False
    assert deferred_tomorrow.next_eligible_date == TODAY + timedelta(days=1)
    assert any("deferred" in reason.lower() for reason in deferred_tomorrow.reasons)


def test_every_failing_rule_is_reported_together() -> None:
    result = _check(
        dob=date(TODAY.year - 17, TODAY.month, TODAY.day),
        weight_kg=40.0,
        deferred_until=TODAY + timedelta(days=5),
    )
    assert result.eligible is False
    assert len(result.reasons) == 3


def test_next_eligible_date_is_the_latest_blocking_date() -> None:
    result = _check(
        deferred_until=TODAY + timedelta(days=10),
        last_donation_date=TODAY - timedelta(days=30),
    )
    assert result.eligible is False
    # Donation 30 days ago + 90-day male wait = TODAY + 60, which is later than the 10-day deferral
    assert result.next_eligible_date == TODAY + timedelta(days=60)


def test_unknown_sex_value_is_rejected() -> None:
    with pytest.raises(ValueError):
        _check(sex="unknown")
