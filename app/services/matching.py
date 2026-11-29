"""Donor matching pipeline: compatibility + eligibility + availability + radius + ranking."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload

from app.models import (
    BloodRequest,
    DonorProfile,
    DonorResponse,
    DonorResponseStatus,
    RequestStatus,
    User,
)
from app.services.compatibility import can_donate, compatible_donor_groups
from app.services.eligibility import evaluate_donor
from app.services.geo import bounding_box, haversine_km

DEFAULT_EXPANDED_RADIUS_KM: float = 25.0
MIN_MATCHES_BEFORE_EXPANSION: int = 5
DEFAULT_MATCH_LIMIT: int = 20
COMMITMENT_COOLDOWN_HOURS: int = 24


@dataclass(frozen=True)
class MatchedDonorCandidate:
    """Single ranked donor candidate produced by the matching pipeline."""

    donor: DonorProfile
    distance_km: float


@dataclass(frozen=True)
class MatchingOutcome:
    """Result of executing the matching pipeline for an open BloodRequest."""

    candidates: list[MatchedDonorCandidate]
    effective_radius_km: float
    radius_expanded: bool


def rank_candidates(
    *,
    request_blood_group: str,
    request_lat: float,
    request_lon: float,
    radius_km: float,
    donors: list[DonorProfile],
    committed_donor_ids: set[int],
    today: date,
    limit: int = DEFAULT_MATCH_LIMIT,
) -> list[MatchedDonorCandidate]:
    """Filter and rank in-memory donor profiles without database dependencies."""
    eligible_matches: list[MatchedDonorCandidate] = []

    for donor in donors:
        if not donor.available:
            continue
        if donor.id in committed_donor_ids:
            continue
        if not can_donate(donor.blood_group, request_blood_group):
            continue

        check = evaluate_donor(
            dob=donor.dob,
            weight_kg=donor.weight_kg,
            sex=donor.sex,
            last_donation_date=donor.last_donation_date,
            deferred_until=donor.deferred_until,
            today=today,
        )
        if not check.eligible:
            continue

        dist_km = haversine_km(
            request_lat,
            request_lon,
            donor.latitude,
            donor.longitude,
        )
        if dist_km <= radius_km:
            eligible_matches.append(
                MatchedDonorCandidate(donor=donor, distance_km=round(dist_km, 2))
            )

    # Closest first; tie-break by longest time since last donation (never-donated first)
    eligible_matches.sort(
        key=lambda item: (
            item.distance_km,
            item.donor.last_donation_date or date.min,
            item.donor.id or 0,
        )
    )
    return eligible_matches[:limit]


def find_committed_donor_ids(
    db: Session,
    *,
    exclude_request_id: int | None = None,
    now: datetime | None = None,
) -> set[int]:
    """Return donor IDs who accepted an open request or accepted within the last 24 hours."""
    current_time = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    cutoff = current_time - timedelta(hours=COMMITMENT_COOLDOWN_HOURS)

    stmt = (
        select(DonorResponse.donor_id)
        .join(BloodRequest, BloodRequest.id == DonorResponse.request_id)
        .where(
            DonorResponse.status == DonorResponseStatus.ACCEPTED.value,
            or_(
                BloodRequest.status == RequestStatus.OPEN.value,
                DonorResponse.responded_at >= cutoff,
            ),
        )
    )
    if exclude_request_id is not None:
        stmt = stmt.where(DonorResponse.request_id != exclude_request_id)

    return set(db.scalars(stmt).all())


def find_matches_for_request(
    db: Session,
    *,
    blood_request: BloodRequest,
    today: date | None = None,
    limit: int = DEFAULT_MATCH_LIMIT,
) -> MatchingOutcome:
    """Run SQL bounding-box + compatibility prefilter, then Python eligibility + radius expansion."""
    active_today = today or date.today()
    allowed_groups = compatible_donor_groups(blood_request.blood_group)
    max_search_radius = max(blood_request.radius_km, DEFAULT_EXPANDED_RADIUS_KM)
    min_lat, max_lat, min_lon, max_lon = bounding_box(
        blood_request.latitude,
        blood_request.longitude,
        max_search_radius,
    )

    candidate_donors = list(
        db.scalars(
            select(DonorProfile)
            .join(User, User.id == DonorProfile.user_id)
            .options(joinedload(DonorProfile.user))
            .where(
                User.is_active.is_(True),
                DonorProfile.available.is_(True),
                DonorProfile.blood_group.in_(allowed_groups),
                DonorProfile.latitude.between(min_lat, max_lat),
                DonorProfile.longitude.between(min_lon, max_lon),
            )
        ).all()
    )

    committed_ids = find_committed_donor_ids(
        db,
        exclude_request_id=blood_request.id,
    )

    initial_matches = rank_candidates(
        request_blood_group=blood_request.blood_group,
        request_lat=blood_request.latitude,
        request_lon=blood_request.longitude,
        radius_km=blood_request.radius_km,
        donors=candidate_donors,
        committed_donor_ids=committed_ids,
        today=active_today,
        limit=limit,
    )

    if (
        len(initial_matches) < MIN_MATCHES_BEFORE_EXPANSION
        and blood_request.radius_km < DEFAULT_EXPANDED_RADIUS_KM
    ):
        expanded_matches = rank_candidates(
            request_blood_group=blood_request.blood_group,
            request_lat=blood_request.latitude,
            request_lon=blood_request.longitude,
            radius_km=DEFAULT_EXPANDED_RADIUS_KM,
            donors=candidate_donors,
            committed_donor_ids=committed_ids,
            today=active_today,
            limit=limit,
        )
        return MatchingOutcome(
            candidates=expanded_matches,
            effective_radius_km=DEFAULT_EXPANDED_RADIUS_KM,
            radius_expanded=True,
        )

    return MatchingOutcome(
        candidates=initial_matches,
        effective_radius_km=blood_request.radius_km,
        radius_expanded=False,
    )
