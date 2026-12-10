"""Donor alerts for a newly posted request.

Used by emergency requests and by recurring-plan sessions. A donor is alerted only if they
consent to contact, are available, are compatible, are within the alert zone, and are eligible
on the reference date (the day the blood is needed).
"""

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import DonorProfile, DonorResponse, DonorResponseStatus, User, UserNotification
from app.services.compatibility import compatible_donor_groups
from app.services.eligibility import evaluate_donor
from app.services.geo import haversine_km

ALERT_RADIUS_KM: float = 20.0


def alert_compatible_donors(
    db: Session,
    *,
    request_id: int,
    blood_group: str,
    units_needed: int,
    latitude: float,
    longitude: float,
    reference_date: date,
    hospital_label: str,
    patient_label: str,
    title_prefix: str = "Urgent",
    exclude_user_id: int | None = None,
) -> int:
    """Create DonorResponse and in-app notification rows for eligible donors. Returns the count."""
    allowed_groups = set(compatible_donor_groups(blood_group))
    candidate_donors = list(
        db.scalars(
            select(DonorProfile)
            .join(User, User.id == DonorProfile.user_id)
            .where(
                User.is_active.is_(True),
                DonorProfile.available.is_(True),
                DonorProfile.contact_consent.is_(True),
                DonorProfile.blood_group.in_(allowed_groups),
            )
        ).all()
    )

    notified = 0
    for donor in candidate_donors:
        if exclude_user_id is not None and donor.user_id == exclude_user_id:
            continue
        dist = haversine_km(latitude, longitude, donor.latitude, donor.longitude)
        if dist > ALERT_RADIUS_KM:
            continue
        elig = evaluate_donor(
            dob=donor.dob,
            weight_kg=donor.weight_kg,
            sex=donor.sex,
            last_donation_date=donor.last_donation_date,
            deferred_until=donor.deferred_until,
            today=reference_date,
        )
        if not elig.eligible:
            continue
        db.add(
            DonorResponse(
                request_id=request_id,
                donor_id=donor.id,
                status=DonorResponseStatus.NOTIFIED.value,
            )
        )
        db.add(
            UserNotification(
                user_id=donor.user_id,
                request_id=request_id,
                title=f"{title_prefix} {blood_group} Blood Needed ({round(dist, 1)} km)",
                message=(
                    f"{hospital_label} requires {units_needed} pack(s) of {blood_group} blood "
                    f"for {patient_label}."
                ),
            )
        )
        notified += 1
    return notified
