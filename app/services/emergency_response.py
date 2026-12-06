"""Donor decisions on emergency requests, shared by the website, the donor dashboard and WhatsApp.

Every path that records an accept or decline goes through `apply_invited_donor_decision`, so the
rules are enforced in one place:
- Only donors who were actually invited (a DonorResponse exists) may respond.
- The request must still be open.
- Accepting requires blood-group compatibility, a donor who is eligible today, and no accepted
  commitment within the last 24 hours.
"""

from datetime import date, datetime, timezone
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    BloodRequest,
    DonorProfile,
    DonorResponse,
    DonorResponseStatus,
    RequestStatus,
    UserNotification,
)
from app.services.compatibility import can_donate
from app.services.eligibility import evaluate_donor
from app.services.matching import find_committed_donor_ids

Decision = Literal["accept", "decline"]


class EmergencyResponseError(Exception):
    """Raised when a donor decision cannot be recorded. Carries an HTTP-friendly status code."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def apply_invited_donor_decision(
    db: Session,
    req: BloodRequest,
    donor: DonorProfile,
    decision: Decision,
) -> DonorResponse:
    """Record a donor's accept or decline. The caller commits the session."""
    resp = db.scalar(
        select(DonorResponse).where(
            DonorResponse.request_id == req.id,
            DonorResponse.donor_id == donor.id,
        )
    )
    if resp is None:
        raise EmergencyResponseError(403, "You were not invited to this request.")
    if req.status != RequestStatus.OPEN.value:
        raise EmergencyResponseError(409, "This blood request is already closed or fulfilled.")

    now = datetime.now(timezone.utc)
    donor_name = donor.user.name if donor.user is not None else "A donor"

    if decision == "accept":
        if not can_donate(donor.blood_group, req.blood_group):
            raise EmergencyResponseError(
                400,
                (
                    f"Donor blood group ({donor.blood_group}) is not compatible "
                    f"with requested group ({req.blood_group})."
                ),
            )
        # A donor may have become deferred or donated since the invitation was sent.
        elig = evaluate_donor(
            dob=donor.dob,
            weight_kg=donor.weight_kg,
            sex=donor.sex,
            last_donation_date=donor.last_donation_date,
            deferred_until=donor.deferred_until,
            today=date.today(),
        )
        if not elig.eligible:
            raise EmergencyResponseError(
                409,
                "You are not eligible to donate today: " + " ".join(elig.reasons),
            )
        if donor.id in find_committed_donor_ids(db, exclude_request_id=req.id, now=now):
            raise EmergencyResponseError(
                409,
                "You already have an accepted donation commitment within the last 24 hours.",
            )
        resp.status = DonorResponseStatus.ACCEPTED.value
        resp.responded_at = now
        req.location_sharing_active = True
        req.tracking_stage = "Donation Coordinated"
        if req.requester_user_id:
            db.add(
                UserNotification(
                    user_id=req.requester_user_id,
                    request_id=req.id,
                    title="Donor Accepted Your Emergency Blood Need!",
                    message=(
                        f"{donor_name} ({donor.blood_group}) accepted request "
                        f"{req.request_code or req.id}. Live coordination is now active."
                    ),
                )
            )
    else:
        resp.status = DonorResponseStatus.DECLINED.value
        resp.responded_at = now
        db.flush()
        other_accepted = db.scalar(
            select(DonorResponse.id).where(
                DonorResponse.request_id == req.id,
                DonorResponse.donor_id != donor.id,
                DonorResponse.status == DonorResponseStatus.ACCEPTED.value,
            )
        )
        if other_accepted is None:
            req.location_sharing_active = False
        if req.requester_user_id:
            db.add(
                UserNotification(
                    user_id=req.requester_user_id,
                    request_id=req.id,
                    title="Donor Declined Emergency Request",
                    message=(
                        f"{donor_name} could not accept right now. "
                        "Please contact the next nearby donor."
                    ),
                )
            )

    return resp
