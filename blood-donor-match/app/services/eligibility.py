"""Donor eligibility rules for Blood Donor Match.

These rules produce a *preliminary* screening result only. They are not medical
clearance. Confirm every value below against the guideline your blood bank follows,
and remember that final screening happens at a licensed blood donation centre.

This module is free of web and database imports so it can be tested directly.
"""

from dataclasses import dataclass
from datetime import date, timedelta

MIN_AGE: int = 18
MAX_AGE: int = 65
MIN_WEIGHT_KG: float = 50.0
WAIT_DAYS_BY_SEX: dict[str, int] = {"male": 90, "female": 120}

ELIGIBILITY_DISCLAIMER: str = (
    "Preliminary screening based on the rules configured in this app. "
    "This is not medical clearance. Final screening must happen at a licensed "
    "blood donation centre."
)


@dataclass(frozen=True)
class EligibilityResult:
    """Outcome of the preliminary donor eligibility check."""

    eligible: bool
    reasons: tuple[str, ...]
    next_eligible_date: date | None


def age_on(dob: date, today: date) -> int:
    """Return the age in whole years on the given day (birthday counts on the day itself)."""
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


def evaluate_donor(
    *,
    dob: date,
    weight_kg: float,
    sex: str,
    last_donation_date: date | None,
    deferred_until: date | None,
    today: date,
) -> EligibilityResult:
    """Check every eligibility rule and collect all reasons a donor is not eligible.

    A donor is eligible only when no rule fails. The date rules use these boundaries:
    - A deferral blocks the donor while ``deferred_until`` is later than ``today``.
    - A donation blocks the donor until ``last_donation_date + wait`` (inclusive: that
      day itself is eligible).
    """
    if sex not in WAIT_DAYS_BY_SEX:
        raise ValueError(f"Unsupported sex value for eligibility: {sex!r}")

    reasons: list[str] = []
    next_dates: list[date] = []

    if deferred_until is not None and deferred_until > today:
        reasons.append(f"Temporarily deferred until {deferred_until.isoformat()}.")
        next_dates.append(deferred_until)

    age = age_on(dob, today)
    if age < MIN_AGE or age > MAX_AGE:
        reasons.append(
            f"Age {age} is outside the allowed range of {MIN_AGE} to {MAX_AGE} years."
        )

    if weight_kg < MIN_WEIGHT_KG:
        reasons.append(
            f"Weight {weight_kg:g} kg is below the minimum of {MIN_WEIGHT_KG:g} kg."
        )

    if last_donation_date is not None:
        wait_days = WAIT_DAYS_BY_SEX[sex]
        next_ok = last_donation_date + timedelta(days=wait_days)
        if today < next_ok:
            reasons.append(
                f"Must wait {wait_days} days after the last donation; "
                f"next eligible on {next_ok.isoformat()}."
            )
            next_dates.append(next_ok)

    return EligibilityResult(
        eligible=not reasons,
        reasons=tuple(reasons),
        next_eligible_date=max(next_dates) if next_dates else None,
    )
