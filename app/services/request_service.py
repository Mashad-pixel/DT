"""Business logic for urgent hospital blood requests, matching notifications, and donor responses."""

from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models import (
    BloodGroup,
    SourcePreference,
    BloodRequest,
    DonorProfile,
    DonorResponse,
    DonorResponseStatus,
    Hospital,
    RequestStatus,
    RequestUrgency,
)
from app.schemas import (
    BloodRequestCreate,
    BloodRequestSummary,
    BloodRequestUpdate,
    DonorInboxItem,
    DonorRespondAction,
    DonorRespondResult,
    MatchedDonorItem,
    RequestMatchesResponse,
)
from app.services.geo import haversine_km
from app.services.schedule import reference_date_for, to_utc
from app.services.matching import find_committed_donor_ids, find_matches_for_request

_URGENCY_SORT_ORDER: dict[str, int] = {
    RequestUrgency.CRITICAL.value: 0,
    RequestUrgency.HIGH.value: 1,
    RequestUrgency.NORMAL.value: 2,
}


class RequestServiceError(Exception):
    """Base domain error for blood request workflows."""


class ProfileMissingError(RequestServiceError):
    """Raised when a user has not created their hospital or donor profile yet."""


class RequestNotFoundError(RequestServiceError):
    """Raised when a blood request or matched response does not exist."""


class RequestForbiddenError(RequestServiceError):
    """Raised when a hospital attempts to access another hospital's request."""


class RequestConflictError(RequestServiceError):
    """Raised when an action violates request state or donor commitment rules."""


def _build_request_summary(
    req: BloodRequest,
    *,
    hospital_name: str,
    responses: list[DonorResponse],
    effective_radius_km: float | None = None,
    radius_expanded: bool = False,
) -> BloodRequestSummary:
    matched_count = len(responses)
    accepted_count = sum(
        1 for r in responses if r.status == DonorResponseStatus.ACCEPTED.value
    )
    return BloodRequestSummary(
        id=req.id,
        hospital_id=req.hospital_id,
        hospital_name=hospital_name,
        blood_group=BloodGroup(req.blood_group),
        units_needed=req.units_needed,
        units_fulfilled=req.units_fulfilled,
        urgency=RequestUrgency(req.urgency),
        radius_km=req.radius_km,
        effective_radius_km=effective_radius_km if effective_radius_km is not None else req.radius_km,
        radius_expanded=radius_expanded,
        latitude=req.latitude,
        longitude=req.longitude,
        status=RequestStatus(req.status),
        matched_count=matched_count,
        accepted_count=accepted_count,
        created_at=req.created_at,
        tracking_stage=req.tracking_stage,
        source_preference=req.source_preference,
        required_at=to_utc(req.required_at) if req.required_at is not None else None,
        proof_status=req.proof_status,
        plan_id=req.plan_id,
        plan_session_number=req.plan_session_number,
    )


def create_urgent_request(
    db: Session,
    *,
    user_id: int,
    data: BloodRequestCreate,
) -> BloodRequestSummary:
    """Create a hospital's urgent blood request, run matching, and store notified DonorResponses."""
    hospital = db.scalar(select(Hospital).where(Hospital.user_id == user_id))
    if hospital is None:
        raise ProfileMissingError(
            "Hospital profile not found. Complete your hospital profile first."
        )

    lat = data.latitude if data.latitude is not None else hospital.latitude
    lon = data.longitude if data.longitude is not None else hospital.longitude
    routed_to_bank = data.source_preference == SourcePreference.BANK

    blood_request = BloodRequest(
        hospital_id=hospital.id,
        blood_group=data.blood_group.value,
        units_needed=data.units_needed,
        units_fulfilled=0,
        urgency=data.urgency.value,
        radius_km=data.radius_km,
        latitude=lat,
        longitude=lon,
        status=RequestStatus.OPEN.value,
        source_preference=data.source_preference.value,
        required_at=to_utc(data.required_at) if data.required_at is not None else None,
    )
    if routed_to_bank:
        blood_request.tracking_stage = "Routed to Blood Bank"
    db.add(blood_request)
    db.flush()

    created_responses: list[DonorResponse] = []
    effective_radius_km = blood_request.radius_km
    radius_expanded = False
    if not routed_to_bank:
        # Donors are judged on the day the blood is needed, not only today.
        outcome = find_matches_for_request(
            db,
            blood_request=blood_request,
            today=reference_date_for(blood_request.required_at, date.today()),
        )
        effective_radius_km = outcome.effective_radius_km
        radius_expanded = outcome.radius_expanded
        for item in outcome.candidates:
            resp = DonorResponse(
                request_id=blood_request.id,
                donor_id=item.donor.id,
                status=DonorResponseStatus.NOTIFIED.value,
                responded_at=None,
            )
            db.add(resp)
            created_responses.append(resp)

    db.commit()
    db.refresh(blood_request)

    return _build_request_summary(
        blood_request,
        hospital_name=hospital.name,
        responses=created_responses,
        effective_radius_km=effective_radius_km,
        radius_expanded=radius_expanded,
    )


def list_hospital_requests(db: Session, *, user_id: int) -> list[BloodRequestSummary]:
    """List all blood requests created by the authenticated hospital (newest first)."""
    hospital = db.scalar(select(Hospital).where(Hospital.user_id == user_id))
    if hospital is None:
        raise ProfileMissingError(
            "Hospital profile not found. Complete your hospital profile first."
        )

    requests = list(
        db.scalars(
            select(BloodRequest)
            .options(joinedload(BloodRequest.donor_responses))
            .where(BloodRequest.hospital_id == hospital.id)
            .order_by(BloodRequest.id.desc())
        )
        .unique()
        .all()
    )

    return [
        _build_request_summary(
            req,
            hospital_name=hospital.name,
            responses=list(req.donor_responses),
        )
        for req in requests
    ]


def get_hospital_request_matches(
    db: Session,
    *,
    user_id: int,
    request_id: int,
) -> RequestMatchesResponse:
    """Return privacy-aware matched donors and response statuses for a hospital's request."""
    hospital = db.scalar(select(Hospital).where(Hospital.user_id == user_id))
    if hospital is None:
        raise ProfileMissingError(
            "Hospital profile not found. Complete your hospital profile first."
        )

    req = db.scalar(
        select(BloodRequest)
        .options(
            joinedload(BloodRequest.donor_responses)
            .joinedload(DonorResponse.donor)
            .joinedload(DonorProfile.user)
        )
        .where(BloodRequest.id == request_id)
    )
    if req is None:
        raise RequestNotFoundError("Blood request not found.")
    if req.hospital_id != hospital.id:
        raise RequestForbiddenError("You do not have permission to view this blood request.")

    items: list[MatchedDonorItem] = []
    for resp in req.donor_responses:
        donor = resp.donor
        dist_km = round(
            haversine_km(req.latitude, req.longitude, donor.latitude, donor.longitude),
            2,
        )
        is_accepted = resp.status == DonorResponseStatus.ACCEPTED.value
        items.append(
            MatchedDonorItem(
                response_id=resp.id,
                donor_id=donor.id,
                blood_group=BloodGroup(donor.blood_group),
                distance_km=dist_km,
                status=DonorResponseStatus(resp.status),
                responded_at=resp.responded_at,
                latitude=donor.latitude if is_accepted else round(donor.latitude, 2),
                longitude=donor.longitude if is_accepted else round(donor.longitude, 2),
                location_precision="exact" if is_accepted else "approximate",
                donor_name=donor.user.name if is_accepted else None,
                donor_phone=donor.user.phone if is_accepted else None,
            )
        )

    items.sort(
        key=lambda m: (
            0 if m.status == DonorResponseStatus.ACCEPTED else 1,
            m.distance_km,
        )
    )

    summary = _build_request_summary(
        req,
        hospital_name=hospital.name,
        responses=list(req.donor_responses),
    )
    return RequestMatchesResponse(request=summary, matches=items)


def update_hospital_request(
    db: Session,
    *,
    user_id: int,
    request_id: int,
    data: BloodRequestUpdate,
) -> BloodRequestSummary:
    """Update `units_fulfilled` or `status` for a hospital-owned blood request."""
    hospital = db.scalar(select(Hospital).where(Hospital.user_id == user_id))
    if hospital is None:
        raise ProfileMissingError(
            "Hospital profile not found. Complete your hospital profile first."
        )

    req = db.scalar(
        select(BloodRequest)
        .options(joinedload(BloodRequest.donor_responses))
        .where(BloodRequest.id == request_id)
    )
    if req is None:
        raise RequestNotFoundError("Blood request not found.")
    if req.hospital_id != hospital.id:
        raise RequestForbiddenError("You do not have permission to modify this blood request.")

    if data.units_fulfilled is not None:
        req.units_fulfilled = data.units_fulfilled
    if data.status is not None:
        req.status = data.status.value

    if req.units_fulfilled >= req.units_needed and data.status is None:
        req.status = RequestStatus.FULFILLED.value

    db.commit()
    db.refresh(req)
    return _build_request_summary(
        req,
        hospital_name=hospital.name,
        responses=list(req.donor_responses),
    )


def list_donor_inbox(db: Session, *, user_id: int) -> list[DonorInboxItem]:
    """List urgent blood requests matched to the authenticated donor."""
    donor = db.scalar(select(DonorProfile).where(DonorProfile.user_id == user_id))
    if donor is None:
        raise ProfileMissingError(
            "Donor profile not found. Create it with PUT /donors/me."
        )

    responses = list(
        db.scalars(
            select(DonorResponse)
            .options(
                joinedload(DonorResponse.request).joinedload(BloodRequest.hospital)
            )
            .where(DonorResponse.donor_id == donor.id)
        )
        .unique()
        .all()
    )

    inbox: list[DonorInboxItem] = []
    for resp in responses:
        req = resp.request
        hosp = req.hospital
        dist_km = round(
            haversine_km(donor.latitude, donor.longitude, req.latitude, req.longitude),
            2,
        )
        inbox.append(
            DonorInboxItem(
                response_id=resp.id,
                request_id=req.id,
                hospital_name=hosp.name,
                blood_group_needed=BloodGroup(req.blood_group),
                units_needed=req.units_needed,
                units_fulfilled=req.units_fulfilled,
                urgency=RequestUrgency(req.urgency),
                request_status=RequestStatus(req.status),
                distance_km=dist_km,
                hospital_latitude=req.latitude,
                hospital_longitude=req.longitude,
                my_status=DonorResponseStatus(resp.status),
                created_at=req.created_at,
                responded_at=resp.responded_at,
            )
        )

    inbox.sort(
        key=lambda item: (
            0 if item.request_status == RequestStatus.OPEN else 1,
            _URGENCY_SORT_ORDER.get(item.urgency.value, 9),
            item.distance_km,
        )
    )
    return inbox


def respond_to_blood_request(
    db: Session,
    *,
    user_id: int,
    request_id: int,
    action: DonorRespondAction,
) -> DonorRespondResult:
    """Allow a matched donor to accept, decline, or cancel a blood request."""
    donor = db.scalar(select(DonorProfile).where(DonorProfile.user_id == user_id))
    if donor is None:
        raise ProfileMissingError(
            "Donor profile not found. Create it with PUT /donors/me."
        )

    req = db.get(BloodRequest, request_id)
    if req is None:
        raise RequestNotFoundError("Blood request not found.")

    resp = db.scalar(
        select(DonorResponse).where(
            DonorResponse.request_id == request_id,
            DonorResponse.donor_id == donor.id,
        )
    )
    if resp is None:
        raise RequestNotFoundError("No matching invitation found for this blood request.")

    now = datetime.now(timezone.utc)
    previous_status = resp.status

    if action == DonorRespondAction.ACCEPT:
        if previous_status == DonorResponseStatus.ACCEPTED.value:
            return DonorRespondResult(
                request_id=req.id,
                my_status=DonorResponseStatus.ACCEPTED,
                request_status=RequestStatus(req.status),
                units_needed=req.units_needed,
                units_fulfilled=req.units_fulfilled,
                responded_at=resp.responded_at or now,
            )
        if req.status != RequestStatus.OPEN.value:
            raise RequestConflictError(
                f"Cannot accept a blood request whose status is '{req.status}'."
            )

        committed = find_committed_donor_ids(db, exclude_request_id=req.id, now=now)
        if donor.id in committed:
            raise RequestConflictError(
                "You already have an active accepted donation commitment within the last 24 hours."
            )

        resp.status = DonorResponseStatus.ACCEPTED.value
        resp.responded_at = now
        req.units_fulfilled += 1
        if req.units_fulfilled >= req.units_needed:
            req.status = RequestStatus.FULFILLED.value

    elif action == DonorRespondAction.DECLINE:
        if previous_status == DonorResponseStatus.ACCEPTED.value:
            req.units_fulfilled = max(0, req.units_fulfilled - 1)
            if req.status == RequestStatus.FULFILLED.value and req.units_fulfilled < req.units_needed:
                req.status = RequestStatus.OPEN.value
        resp.status = DonorResponseStatus.DECLINED.value
        resp.responded_at = now

    elif action == DonorRespondAction.CANCEL:
        if previous_status != DonorResponseStatus.ACCEPTED.value:
            raise RequestConflictError("Only an accepted commitment can be cancelled.")
        resp.status = DonorResponseStatus.CANCELLED.value
        resp.responded_at = now
        req.units_fulfilled = max(0, req.units_fulfilled - 1)
        if req.status == RequestStatus.FULFILLED.value and req.units_fulfilled < req.units_needed:
            req.status = RequestStatus.OPEN.value

        db.flush()
        # Re-run matching to notify additional eligible donors if still open
        if req.status == RequestStatus.OPEN.value:
            existing_donor_ids = set(
                db.scalars(
                    select(DonorResponse.donor_id).where(
                        DonorResponse.request_id == req.id
                    )
                ).all()
            )
            outcome = find_matches_for_request(db, blood_request=req)
            for candidate in outcome.candidates:
                if candidate.donor.id not in existing_donor_ids:
                    db.add(
                        DonorResponse(
                            request_id=req.id,
                            donor_id=candidate.donor.id,
                            status=DonorResponseStatus.NOTIFIED.value,
                            responded_at=None,
                        )
                    )

    db.commit()
    db.refresh(req)
    db.refresh(resp)
    return DonorRespondResult(
        request_id=req.id,
        my_status=DonorResponseStatus(resp.status),
        request_status=RequestStatus(req.status),
        units_needed=req.units_needed,
        units_fulfilled=req.units_fulfilled,
        responded_at=resp.responded_at or now,
    )
