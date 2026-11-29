"""Donor and hospital profile business logic (free of FastAPI imports).

Every function receives the owning user's ID from the authenticated request. Nothing in
this module accepts an owner ID from the client.
"""

from datetime import date
import logging

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import DonorProfile, Hospital
from app.schemas import (
    DonorProfileCreate,
    HospitalLocationUpdate,
    HospitalProfileCreate,
)
from app.services.eligibility import EligibilityResult, evaluate_donor

logger = logging.getLogger(__name__)


class ProfileError(Exception):
    """Base error for profile operations."""


class ProfileConflictError(ProfileError):
    """Raised when a profile write conflicts with existing data."""


# ---------------------------------------------------------------------------
# Donor profiles
# ---------------------------------------------------------------------------


def get_donor_profile(db: Session, *, user_id: int) -> DonorProfile | None:
    """Return the donor profile owned by ``user_id``, or None if it does not exist."""
    return db.scalar(select(DonorProfile).where(DonorProfile.user_id == user_id))


def upsert_donor_profile(
    db: Session,
    *,
    user_id: int,
    data: DonorProfileCreate,
) -> tuple[DonorProfile, bool]:
    """Create the donor profile for ``user_id`` or replace its editable fields.

    Returns ``(profile, created)``. Only the fields in ``DonorProfileCreate`` are written.
    """
    profile = get_donor_profile(db, user_id=user_id)
    created = profile is None
    if profile is None:
        profile = DonorProfile(user_id=user_id)
        db.add(profile)

    profile.blood_group = data.blood_group.value
    profile.sex = data.sex.value
    profile.dob = data.dob
    profile.weight_kg = data.weight_kg
    profile.latitude = data.latitude
    profile.longitude = data.longitude
    profile.last_donation_date = data.last_donation_date
    profile.deferred_until = data.deferred_until
    profile.available = data.available

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        logger.warning("Donor profile write rejected by database (user_id=%s)", user_id)
        raise ProfileConflictError(
            "The donor profile could not be saved because it conflicts with existing data."
        ) from exc

    db.refresh(profile)
    logger.info(
        "Donor profile %s (user_id=%s)", "created" if created else "updated", user_id
    )
    return profile, created


def set_donor_availability(
    db: Session,
    *,
    profile: DonorProfile,
    available: bool,
) -> DonorProfile:
    """Enable or disable donor availability on an existing profile."""
    profile.available = available
    db.commit()
    db.refresh(profile)
    return profile


def evaluate_donor_eligibility(profile: DonorProfile, *, today: date) -> EligibilityResult:
    """Apply the configured eligibility rules to a donor profile on the given day."""
    return evaluate_donor(
        dob=profile.dob,
        weight_kg=profile.weight_kg,
        sex=profile.sex,
        last_donation_date=profile.last_donation_date,
        deferred_until=profile.deferred_until,
        today=today,
    )


# ---------------------------------------------------------------------------
# Hospital profiles
# ---------------------------------------------------------------------------


def get_hospital_profile(db: Session, *, user_id: int) -> Hospital | None:
    """Return the hospital profile owned by ``user_id``, or None if it does not exist."""
    return db.scalar(select(Hospital).where(Hospital.user_id == user_id))


def upsert_hospital_profile(
    db: Session,
    *,
    user_id: int,
    data: HospitalProfileCreate,
) -> tuple[Hospital, bool]:
    """Create the hospital profile for ``user_id`` or update its name and location.

    The ``verified`` flag is never written here. New profiles start unverified, and
    existing profiles keep whatever verification status an administrator set.
    """
    hospital = get_hospital_profile(db, user_id=user_id)
    created = hospital is None
    if hospital is None:
        hospital = Hospital(user_id=user_id, verified=False)
        db.add(hospital)

    hospital.name = data.name
    hospital.latitude = data.latitude
    hospital.longitude = data.longitude

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        logger.warning("Hospital profile write rejected by database (user_id=%s)", user_id)
        raise ProfileConflictError(
            "The hospital profile could not be saved because it conflicts with existing data."
        ) from exc

    db.refresh(hospital)
    logger.info(
        "Hospital profile %s (user_id=%s)", "created" if created else "updated", user_id
    )
    return hospital, created


def update_hospital_location(
    db: Session,
    *,
    hospital: Hospital,
    data: HospitalLocationUpdate,
) -> Hospital:
    """Update the coordinates of an existing hospital profile."""
    hospital.latitude = data.latitude
    hospital.longitude = data.longitude
    db.commit()
    db.refresh(hospital)
    return hospital
