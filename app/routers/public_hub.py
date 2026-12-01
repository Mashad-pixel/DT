from app.models import BloodRequest, Hospital, DonorProfile, DonorResponse
from app.security.dependencies import get_optional_current_user, get_request_settings
"""Interactive website hub router: Ask for Blood, Donate Blood, Search Nearest Donors, and Demo Generator."""

from datetime import date, datetime, timezone
from typing import Literal, Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models import (
    BiologicalSex,
    BloodGroup,
    BloodRequest,
    DonationRecord,
    DonorProfile,
    DonorResponse,
    DonorResponseStatus,
    Hospital,
    IssueReport,
    RequestStatus,
    RequestUrgency,
    User,
    UserRole,
)
from app.schemas import (
    BloodRequestCreate,
    BloodRequestSummary,
    MAX_DEFERRAL_DAYS_AHEAD,
    PROFILE_MAX_AGE_YEARS,
    PROFILE_MAX_WEIGHT_KG,
    PROFILE_MIN_WEIGHT_KG,
    normalize_email_address,
    normalize_full_name,
    normalize_hospital_name,
    normalize_phone_number,
)
from app.security.dependencies import get_request_db
from app.services.compatibility import can_donate, compatible_donor_groups
from app.services.eligibility import age_on, evaluate_donor
from app.services.geo import haversine_km
from app.services.matching import (
    DEFAULT_EXPANDED_RADIUS_KM,
    MIN_MATCHES_BEFORE_EXPANSION,
    find_committed_donor_ids,
)
from app.services.request_service import create_urgent_request


async def _production_hub_guard(
    request: Request,
    current_user=Depends(get_optional_current_user),
    settings=Depends(get_request_settings),
    db: Session = Depends(get_request_db),
) -> None:
    """Restrict legacy hub endpoints and enforce participant checks in production."""
    if settings.app_env != "production":
        return
    path = request.url.path.rstrip("/")
    legacy_writes = (
        "/ask-blood", "/donate-register", "/donate-fulfill",
        "/emergency-contact-donor", "/generate-demo",
    )
    if request.method == "POST" and path.endswith(legacy_writes):
        raise HTTPException(status_code=404, detail="This legacy public write route is disabled in production.")
    if current_user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sign in is required.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if "/request-session/" in path:
        raw_id = request.path_params.get("request_id")
        req = db.get(BloodRequest, int(raw_id)) if raw_id else None
        if req is None:
            raise HTTPException(status_code=404, detail="Emergency request not found.")
        hospital = db.get(Hospital, req.hospital_id) if req.hospital_id else None
        owner = (
            current_user.role == "admin"
            or req.requester_user_id == current_user.id
            or (hospital is not None and hospital.user_id == current_user.id)
        )
        donor = db.scalar(select(DonorProfile).where(DonorProfile.user_id == current_user.id))
        assigned = bool(
            donor and db.scalar(select(DonorResponse.id).where(
                DonorResponse.request_id == req.id,
                DonorResponse.donor_id == donor.id,
            ))
        )
        if not (owner or assigned):
            raise HTTPException(status_code=403, detail="You are not a participant in this emergency request.")
    elif path.endswith("/donor-decision"):
        try:
            payload = await request.json()
            donor_id = int(payload.get("donor_id"))
        except (TypeError, ValueError, AttributeError):
            raise HTTPException(status_code=422, detail="A valid donor ID is required.")
        donor = db.get(DonorProfile, donor_id)
        if donor is None or donor.user_id != current_user.id:
            raise HTTPException(status_code=403, detail="A donor may respond only to their own invitation.")
    elif path.endswith("/complete-blood-accepted"):
        try:
            payload = await request.json()
            request_id = int(payload.get("request_id"))
        except (TypeError, ValueError, AttributeError):
            raise HTTPException(status_code=422, detail="A valid request ID is required.")
        req = db.get(BloodRequest, request_id)
        if req is None:
            raise HTTPException(status_code=404, detail="Emergency request not found.")
        hospital = db.get(Hospital, req.hospital_id) if req.hospital_id else None
        owner = (
            current_user.role == "admin"
            or req.requester_user_id == current_user.id
            or (hospital is not None and hospital.user_id == current_user.id)
        )
        if not owner:
            raise HTTPException(status_code=403, detail="Only the requester or hospital can complete this request.")
    elif request.method != "POST" or not path.endswith("/issues"):
        if current_user.role != "admin":
            raise HTTPException(status_code=403, detail="Administrator access is required for this legacy hub endpoint.")

router = APIRouter(prefix="/api/hub", tags=["Interactive Website Hub"], dependencies=[Depends(_production_hub_guard)])


class AskBloodPayload(BaseModel):
    """Public website form payload for requesting urgent blood."""

    model_config = ConfigDict(extra="forbid")

    requester_name: str
    contact_phone: str
    blood_group: BloodGroup
    units_needed: int = Field(ge=1, le=50)
    urgency: RequestUrgency = RequestUrgency.CRITICAL
    radius_km: float = Field(default=10.0, gt=0.0, le=200.0, allow_inf_nan=False)
    latitude: float = Field(ge=-90.0, le=90.0, allow_inf_nan=False)
    longitude: float = Field(ge=-180.0, le=180.0, allow_inf_nan=False)

    @field_validator("requester_name")
    @classmethod
    def check_name(cls, v: str) -> str:
        return normalize_hospital_name(v)

    @field_validator("contact_phone")
    @classmethod
    def check_phone(cls, v: str) -> str:
        return normalize_phone_number(v)


class QuickDonateRegisterPayload(BaseModel):
    """Public website form payload for registering as a blood donor."""

    model_config = ConfigDict(extra="forbid")

    name: str
    phone: str
    email: Optional[str] = None
    blood_group: BloodGroup
    sex: BiologicalSex
    dob: date
    weight_kg: float = Field(
        ge=PROFILE_MIN_WEIGHT_KG,
        le=PROFILE_MAX_WEIGHT_KG,
        allow_inf_nan=False,
    )
    latitude: float = Field(ge=-90.0, le=90.0, allow_inf_nan=False)
    longitude: float = Field(ge=-180.0, le=180.0, allow_inf_nan=False)
    last_donation_date: Optional[date] = None
    deferred_until: Optional[date] = None

    @field_validator("name")
    @classmethod
    def check_donor_name(cls, v: str) -> str:
        return normalize_full_name(v)

    @field_validator("phone")
    @classmethod
    def check_donor_phone(cls, v: str) -> str:
        return normalize_phone_number(v)

    @field_validator("email")
    @classmethod
    def check_donor_email(cls, v: Optional[str]) -> Optional[str]:
        if v is None or not v.strip():
            return None
        return normalize_email_address(v)

    @field_validator("dob")
    @classmethod
    def check_dob(cls, value: date) -> date:
        today = date.today()
        if value > today:
            raise ValueError("Date of birth cannot be in the future.")
        if value < date(today.year - PROFILE_MAX_AGE_YEARS, 1, 1):
            raise ValueError("Date of birth is outside allowed bounds.")
        return value

    @model_validator(mode="after")
    def check_dates(self) -> "QuickDonateRegisterPayload":
        today = date.today()
        if self.last_donation_date is not None:
            if self.last_donation_date > today:
                raise ValueError("Last donation date cannot be in the future.")
            if self.last_donation_date < self.dob:
                raise ValueError("Last donation date cannot precede date of birth.")
        if self.deferred_until is not None:
            from datetime import timedelta

            if self.deferred_until < today:
                raise ValueError("Deferral date cannot be in the past.")
            if self.deferred_until > today + timedelta(days=MAX_DEFERRAL_DAYS_AHEAD):
                raise ValueError("Deferral date cannot exceed 365 days ahead.")
        return self


class QuickDonateFulfillPayload(BaseModel):
    """Payload for a donor committing 1 unit to an open urgent blood request."""

    model_config = ConfigDict(extra="forbid")

    request_id: int = Field(gt=0)
    donor_id: int = Field(gt=0)


class DemoGeneratePayload(BaseModel):
    """Mode selector for generating fake demo donors & blood requests."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["ensure", "add_batch"] = "add_batch"
    latitude: Optional[float] = Field(default=None, ge=-90.0, le=90.0, allow_inf_nan=False)
    longitude: Optional[float] = Field(default=None, ge=-180.0, le=180.0, allow_inf_nan=False)
    include_nearby_bank: bool = False


class EmergencyContactDonorPayload(BaseModel):
    """Create a tracked Redobin emergency request for a specific 5km donor and build WhatsApp message."""

    model_config = ConfigDict(extra="forbid")

    requester_name: str
    contact_phone: str
    blood_group: BloodGroup
    units_needed: int = Field(ge=1, le=50)
    patient_sex: BiologicalSex
    patient_age: int = Field(ge=0, le=120)
    latitude: float = Field(ge=-90.0, le=90.0, allow_inf_nan=False)
    longitude: float = Field(ge=-180.0, le=180.0, allow_inf_nan=False)
    donor_id: int = Field(gt=0)
    custom_message: Optional[str] = Field(default=None, max_length=450)

    @field_validator("requester_name")
    @classmethod
    def check_req_name(cls, v: str) -> str:
        return normalize_hospital_name(v)

    @field_validator("contact_phone")
    @classmethod
    def check_req_phone(cls, v: str) -> str:
        return normalize_phone_number(v)


class DonorDecisionPayload(BaseModel):
    """Donor accepts or declines an emergency Redobin blood request."""

    model_config = ConfigDict(extra="forbid")

    request_id: int = Field(gt=0)
    donor_id: int = Field(gt=0)
    decision: Literal["accept", "decline"]


class BloodAcceptedCompletePayload(BaseModel):
    """Requester confirms blood was received/accepted, terminating live location sharing."""

    model_config = ConfigDict(extra="forbid")

    request_id: int = Field(gt=0)


class IssueReportCreatePayload(BaseModel):
    """Payload for reporting an issue from the Redobin settings slide-out drawer."""

    model_config = ConfigDict(extra="forbid")

    reporter_name: Optional[str] = Field(default=None, max_length=150)
    description: str = Field(min_length=3, max_length=1000)


@router.get(
    "/overview",
    summary="Fetch live stats, active blood requests, and donor directory for the website",
)
def get_hub_overview(db: Session = Depends(get_request_db)) -> dict[str, object]:
    today = date.today()
    committed_ids = find_committed_donor_ids(db)

    donors = list(
        db.scalars(
            select(DonorProfile)
            .join(User, User.id == DonorProfile.user_id)
            .options(joinedload(DonorProfile.user))
            .where(User.is_active.is_(True))
            .order_by(DonorProfile.id.desc())
        ).all()
    )

    donor_items: list[dict[str, object]] = []
    eligible_count = 0
    for d in donors:
        elig = evaluate_donor(
            dob=d.dob,
            weight_kg=d.weight_kg,
            sex=d.sex,
            last_donation_date=d.last_donation_date,
            deferred_until=d.deferred_until,
            today=today,
        )
        reasons = list(elig.reasons)
        if not d.available:
            reasons.append("Availability currently paused.")
        if d.id in committed_ids:
            reasons.append("Committed to an urgent request in the last 24h.")

        is_ready = elig.eligible and d.available and (d.id not in committed_ids)
        if is_ready:
            eligible_count += 1

        donor_items.append(
            {
                "id": d.id,
                "name": d.user.name,
                "phone": d.user.phone,
                "blood_group": d.blood_group,
                "sex": d.sex,
                "age": age_on(d.dob, today),
                "weight_kg": d.weight_kg,
                "latitude": d.latitude,
                "longitude": d.longitude,
                "last_donation_date": d.last_donation_date.isoformat()
                if d.last_donation_date
                else None,
                "deferred_until": d.deferred_until.isoformat()
                if d.deferred_until
                else None,
                "available": d.available,
                "eligible_today": is_ready,
                "reasons": reasons,
                "next_eligible_date": elig.next_eligible_date.isoformat()
                if elig.next_eligible_date
                else None,
            }
        )

    requests = list(
        db.scalars(
            select(BloodRequest)
            .options(
                joinedload(BloodRequest.hospital),
                joinedload(BloodRequest.donor_responses)
                .joinedload(DonorResponse.donor)
                .joinedload(DonorProfile.user),
            )
            .order_by(BloodRequest.id.desc())
        )
        .unique()
        .all()
    )

    request_items: list[dict[str, object]] = []
    open_count = 0
    open_units_needed = 0
    total_units_fulfilled = 0

    for req in requests:
        total_units_fulfilled += req.units_fulfilled
        if req.status == RequestStatus.OPEN.value:
            open_count += 1
            open_units_needed += max(0, req.units_needed - req.units_fulfilled)

        accepted_donors = [
            {
                "donor_id": r.donor.id,
                "name": r.donor.user.name,
                "blood_group": r.donor.blood_group,
            }
            for r in req.donor_responses
            if r.status == DonorResponseStatus.ACCEPTED.value
        ]

        request_items.append(
            {
                "id": req.id,
                "hospital_name": req.hospital.name,
                "blood_group": req.blood_group,
                "compatible_groups": list(compatible_donor_groups(req.blood_group)),
                "units_needed": req.units_needed,
                "units_fulfilled": req.units_fulfilled,
                "urgency": req.urgency,
                "radius_km": req.radius_km,
                "latitude": req.latitude,
                "longitude": req.longitude,
                "status": req.status,
                "matched_count": len(req.donor_responses),
                "accepted_count": len(accepted_donors),
                "accepted_donors": accepted_donors,
                "created_at": req.created_at.isoformat(),
            }
        )

    return {
        "stats": {
            "total_donors": len(donor_items),
            "eligible_donors_today": eligible_count,
            "open_requests": open_count,
            "units_still_needed": open_units_needed,
            "units_fulfilled_total": total_units_fulfilled,
        },
        "requests": request_items,
        "donors": donor_items,
    }


@router.get(
    "/search-donors",
    summary="Search nearest compatible, eligible donors and explain excluded nearby donors",
)
def search_nearest_donors(
    blood_group: BloodGroup = Query(..., description="Patient recipient blood group"),
    latitude: float = Query(12.9716, ge=-90.0, le=90.0),
    longitude: float = Query(77.5946, ge=-180.0, le=180.0),
    radius_km: float = Query(10.0, gt=0.0, le=200.0),
    auto_expand: bool = Query(True),
    db: Session = Depends(get_request_db),
) -> dict[str, object]:
    today = date.today()
    allowed_groups = set(compatible_donor_groups(blood_group.value))
    committed_ids = find_committed_donor_ids(db)

    all_compatible = list(
        db.scalars(
            select(DonorProfile)
            .join(User, User.id == DonorProfile.user_id)
            .options(joinedload(DonorProfile.user))
            .where(
                User.is_active.is_(True),
                DonorProfile.blood_group.in_(allowed_groups),
            )
        ).all()
    )

    def _run_within(search_r: float) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
        matched: list[dict[str, object]] = []
        excluded: list[dict[str, object]] = []
        for d in all_compatible:
            dist = round(haversine_km(latitude, longitude, d.latitude, d.longitude), 2)
            if dist > search_r:
                continue

            elig = evaluate_donor(
                dob=d.dob,
                weight_kg=d.weight_kg,
                sex=d.sex,
                last_donation_date=d.last_donation_date,
                deferred_until=d.deferred_until,
                today=today,
            )
            reasons = list(elig.reasons)
            if not d.available:
                reasons.append("Donor paused availability.")
            if d.id in committed_ids:
                reasons.append("Already committed to another urgent request (24h cooldown).")

            entry = {
                "donor_id": d.id,
                "name": d.user.name,
                "phone": d.user.phone,
                "blood_group": d.blood_group,
                "sex": d.sex,
                "age": age_on(d.dob, today),
                "weight_kg": d.weight_kg,
                "distance_km": dist,
                "latitude": d.latitude,
                "longitude": d.longitude,
                "last_donation_date": d.last_donation_date.isoformat()
                if d.last_donation_date
                else None,
                "reasons": reasons,
            }
            if not reasons:
                matched.append(entry)
            else:
                excluded.append(entry)

        matched.sort(
            key=lambda m: (
                m["distance_km"],
                m["last_donation_date"] or "0000-01-01",
            )
        )
        excluded.sort(key=lambda m: m["distance_km"])
        return matched, excluded

    matched_list, excluded_list = _run_within(radius_km)
    effective_radius = radius_km
    expanded = False

    if (
        auto_expand
        and len(matched_list) < MIN_MATCHES_BEFORE_EXPANSION
        and radius_km < DEFAULT_EXPANDED_RADIUS_KM
    ):
        matched_list, excluded_list = _run_within(DEFAULT_EXPANDED_RADIUS_KM)
        effective_radius = DEFAULT_EXPANDED_RADIUS_KM
        expanded = True

    return {
        "recipient_blood_group": blood_group.value,
        "compatible_donor_groups": sorted(allowed_groups),
        "requested_radius_km": radius_km,
        "effective_radius_km": effective_radius,
        "radius_expanded": expanded,
        "center": {"latitude": latitude, "longitude": longitude},
        "matched_donors": matched_list[:25],
        "excluded_nearby_donors": excluded_list[:20],
    }


@router.post(
    "/ask-blood",
    response_model=BloodRequestSummary,
    status_code=status.HTTP_201_CREATED,
    summary="Post an urgent blood request directly from the website and match nearest donors",
)
def ask_for_blood_public(
    payload: AskBloodPayload,
    db: Session = Depends(get_request_db),
) -> BloodRequestSummary:
    from seed import _get_demo_hash, generate_random_10digit_phone

    existing_hosp = db.scalar(
        select(Hospital).where(Hospital.name == payload.requester_name)
    )
    if existing_hosp is not None:
        existing_hosp.latitude = payload.latitude
        existing_hosp.longitude = payload.longitude
        db.flush()
        owner_user_id = existing_hosp.user_id
    else:
        token = uuid.uuid4().hex[:8]
        phone = payload.contact_phone
        if db.scalar(select(User.id).where(User.phone == phone)) is not None:
            phone = generate_random_10digit_phone(db)

        hosp_user = User(
            name=payload.requester_name,
            email=f"req.{token}@bloodmatch.org",
            phone=phone,
            password_hash=_get_demo_hash(),
            role=UserRole.HOSPITAL.value,
            is_active=True,
        )
        db.add(hosp_user)
        db.flush()

        hosp = Hospital(
            user_id=hosp_user.id,
            name=payload.requester_name,
            latitude=payload.latitude,
            longitude=payload.longitude,
            verified=True,
        )
        db.add(hosp)
        db.commit()
        owner_user_id = hosp_user.id

    return create_urgent_request(
        db,
        user_id=owner_user_id,
        data=BloodRequestCreate(
            blood_group=payload.blood_group,
            units_needed=payload.units_needed,
            urgency=payload.urgency,
            radius_km=payload.radius_km,
            latitude=payload.latitude,
            longitude=payload.longitude,
        ),
    )


@router.post(
    "/donate-register",
    status_code=status.HTTP_201_CREATED,
    summary="Register a new blood donor from the website and link to compatible open requests",
)
def register_donor_public(
    payload: QuickDonateRegisterPayload,
    db: Session = Depends(get_request_db),
) -> dict[str, object]:
    from seed import _get_demo_hash

    if db.scalar(select(User.id).where(User.phone == payload.phone)) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this phone number is already registered.",
        )

    email = payload.email or f"donor.{uuid.uuid4().hex[:8]}@bloodmatch.org"
    if db.scalar(select(User.id).where(User.email == email)) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this email address is already registered.",
        )

    donor_user = User(
        name=payload.name,
        email=email,
        phone=payload.phone,
        password_hash=_get_demo_hash(),
        role=UserRole.DONOR.value,
        is_active=True,
    )
    db.add(donor_user)
    db.flush()

    profile = DonorProfile(
        user_id=donor_user.id,
        blood_group=payload.blood_group.value,
        sex=payload.sex.value,
        dob=payload.dob,
        weight_kg=payload.weight_kg,
        latitude=payload.latitude,
        longitude=payload.longitude,
        last_donation_date=payload.last_donation_date,
        deferred_until=payload.deferred_until,
        available=True,
    )
    db.add(profile)
    db.flush()

    today = date.today()
    elig = evaluate_donor(
        dob=profile.dob,
        weight_kg=profile.weight_kg,
        sex=profile.sex,
        last_donation_date=profile.last_donation_date,
        deferred_until=profile.deferred_until,
        today=today,
    )

    matched_open_requests = 0
    if elig.eligible:
        open_reqs = list(
            db.scalars(
                select(BloodRequest).where(
                    BloodRequest.status == RequestStatus.OPEN.value
                )
            ).all()
        )
        for req in open_reqs:
            if not can_donate(profile.blood_group, req.blood_group):
                continue
            dist = haversine_km(
                profile.latitude,
                profile.longitude,
                req.latitude,
                req.longitude,
            )
            if dist <= max(req.radius_km, DEFAULT_EXPANDED_RADIUS_KM):
                db.add(
                    DonorResponse(
                        request_id=req.id,
                        donor_id=profile.id,
                        status=DonorResponseStatus.NOTIFIED.value,
                    )
                )
                matched_open_requests += 1

    db.commit()
    db.refresh(profile)

    return {
        "donor_id": profile.id,
        "name": donor_user.name,
        "blood_group": profile.blood_group,
        "eligible_today": elig.eligible,
        "reasons": list(elig.reasons),
        "matched_open_requests": matched_open_requests,
    }


@router.post(
    "/donate-fulfill",
    status_code=status.HTTP_200_OK,
    summary="Commit 1 blood unit from an eligible compatible donor to an open urgent request",
)
def donate_to_request_public(
    payload: QuickDonateFulfillPayload,
    db: Session = Depends(get_request_db),
) -> dict[str, object]:
    req = db.get(BloodRequest, payload.request_id)
    if req is None:
        raise HTTPException(status_code=404, detail="Blood request not found.")
    if req.status != RequestStatus.OPEN.value:
        raise HTTPException(
            status_code=409,
            detail=f"This blood request is already '{req.status}'.",
        )

    donor = db.scalar(
        select(DonorProfile)
        .options(joinedload(DonorProfile.user))
        .where(DonorProfile.id == payload.donor_id)
    )
    if donor is None:
        raise HTTPException(status_code=404, detail="Donor not found.")

    if not can_donate(donor.blood_group, req.blood_group):
        raise HTTPException(
            status_code=400,
            detail=(
                f"Incompatible blood group: {donor.blood_group} cannot donate red cells "
                f"to a {req.blood_group} recipient."
            ),
        )

    today = date.today()
    elig = evaluate_donor(
        dob=donor.dob,
        weight_kg=donor.weight_kg,
        sex=donor.sex,
        last_donation_date=donor.last_donation_date,
        deferred_until=donor.deferred_until,
        today=today,
    )
    if not elig.eligible:
        raise HTTPException(
            status_code=400,
            detail="Donor is not eligible today: " + " ".join(elig.reasons),
        )

    committed = find_committed_donor_ids(db, exclude_request_id=req.id)
    if donor.id in committed:
        raise HTTPException(
            status_code=409,
            detail="This donor already committed to another urgent request within the last 24 hours.",
        )

    resp = db.scalar(
        select(DonorResponse).where(
            DonorResponse.request_id == req.id,
            DonorResponse.donor_id == donor.id,
        )
    )
    now = datetime.now(timezone.utc)
    if resp is not None and resp.status == DonorResponseStatus.ACCEPTED.value:
        raise HTTPException(
            status_code=409,
            detail="This donor has already accepted this request.",
        )

    if resp is None:
        resp = DonorResponse(
            request_id=req.id,
            donor_id=donor.id,
            status=DonorResponseStatus.ACCEPTED.value,
            responded_at=now,
        )
        db.add(resp)
    else:
        resp.status = DonorResponseStatus.ACCEPTED.value
        resp.responded_at = now

    req.units_fulfilled += 1
    if req.units_fulfilled >= req.units_needed:
        req.status = RequestStatus.FULFILLED.value

    db.commit()
    db.refresh(req)

    return {
        "request_id": req.id,
        "donor_id": donor.id,
        "donor_name": donor.user.name,
        "request_status": req.status,
        "units_fulfilled": req.units_fulfilled,
        "units_needed": req.units_needed,
        "message": (
            f"{donor.user.name} ({donor.blood_group}) committed 1 unit! "
            f"Progress: {req.units_fulfilled}/{req.units_needed} units."
        ),
    }


@router.post(
    "/generate-demo",
    status_code=status.HTTP_200_OK,
    summary="Seed initial demo dataset or generate an extra batch of fake donors and blood requests",
)
def generate_demo_data_endpoint(
    payload: DemoGeneratePayload = DemoGeneratePayload(),
    db: Session = Depends(get_request_db),
) -> dict[str, object]:
    from seed import generate_extra_demo_batch, seed_demo_dataset

    if payload.mode == "ensure":
        return seed_demo_dataset(db)
    return generate_extra_demo_batch(
        db,
        center_lat=payload.latitude,
        center_lon=payload.longitude,
        include_nearby_bank=payload.include_nearby_bank,
    )


@router.get(
    "/search-banks",
    status_code=status.HTTP_200_OK,
    summary="Search registered blood banks / hospitals within 7 km radius first",
)
def search_blood_banks_within_radius(
    latitude: float = Query(..., ge=-90.0, le=90.0),
    longitude: float = Query(..., ge=-180.0, le=180.0),
    radius_km: float = Query(7.0, gt=0.0, le=50.0),
    db: Session = Depends(get_request_db),
) -> dict[str, object]:
    hospitals = list(
        db.scalars(
            select(Hospital)
            .join(User, User.id == Hospital.user_id)
            .options(joinedload(Hospital.user))
            .where(User.is_active.is_(True))
        ).all()
    )

    nearby_banks: list[dict[str, object]] = []
    for hosp in hospitals:
        dist = round(
            haversine_km(latitude, longitude, hosp.latitude, hosp.longitude),
            2,
        )
        if dist <= radius_km:
            nearby_banks.append(
                {
                    "id": hosp.id,
                    "name": hosp.name,
                    "phone": hosp.user.phone,
                    "distance_km": dist,
                    "latitude": hosp.latitude,
                    "longitude": hosp.longitude,
                    "verified": hosp.verified,
                }
            )

    nearby_banks.sort(key=lambda b: b["distance_km"])
    return {
        "banks_found": len(nearby_banks) > 0,
        "radius_km": radius_km,
        "count": len(nearby_banks),
        "banks": nearby_banks,
    }


@router.get(
    "/donors-within-5km",
    status_code=status.HTTP_200_OK,
    summary="Search compatible eligible individual donors (not banks) strictly within 5 km",
)
def search_donors_within_5km(
    blood_group: BloodGroup = Query(...),
    latitude: float = Query(..., ge=-90.0, le=90.0),
    longitude: float = Query(..., ge=-180.0, le=180.0),
    radius_km: float = Query(5.0, gt=0.0, le=25.0),
    db: Session = Depends(get_request_db),
) -> dict[str, object]:
    today = date.today()
    allowed_groups = set(compatible_donor_groups(blood_group.value))
    committed_ids = find_committed_donor_ids(db)

    donors = list(
        db.scalars(
            select(DonorProfile)
            .join(User, User.id == DonorProfile.user_id)
            .options(joinedload(DonorProfile.user))
            .where(
                User.is_active.is_(True),
                DonorProfile.available.is_(True),
                DonorProfile.blood_group.in_(allowed_groups),
            )
        ).all()
    )

    matched: list[dict[str, object]] = []
    for d in donors:
        if d.id in committed_ids:
            continue
        dist = round(haversine_km(latitude, longitude, d.latitude, d.longitude), 2)
        if dist > radius_km:
            continue

        elig = evaluate_donor(
            dob=d.dob,
            weight_kg=d.weight_kg,
            sex=d.sex,
            last_donation_date=d.last_donation_date,
            deferred_until=d.deferred_until,
            today=today,
        )
        if not elig.eligible:
            continue

        whatsapp_digits = "".join(ch for ch in d.user.phone if ch.isdigit())
        matched.append(
            {
                "donor_id": d.id,
                "name": d.user.name,
                "phone": d.user.phone,
                "whatsapp_digits": whatsapp_digits,
                "blood_group": d.blood_group,
                "sex": d.sex,
                "age": age_on(d.dob, today),
                "distance_km": dist,
            }
        )

    matched.sort(key=lambda item: item["distance_km"])
    return {
        "recipient_blood_group": blood_group.value,
        "compatible_groups": sorted(allowed_groups),
        "radius_km": radius_km,
        "count": len(matched),
        "donors": matched,
    }


@router.post(
    "/emergency-contact-donor",
    status_code=status.HTTP_201_CREATED,
    summary="Create an emergency donor request, generate informative WhatsApp message, and notify donor",
)
def emergency_contact_donor(
    payload: EmergencyContactDonorPayload,
    db: Session = Depends(get_request_db),
) -> dict[str, object]:
    from seed import _get_demo_hash, generate_random_10digit_phone

    donor = db.scalar(
        select(DonorProfile)
        .options(joinedload(DonorProfile.user))
        .where(DonorProfile.id == payload.donor_id)
    )
    if donor is None:
        raise HTTPException(status_code=404, detail="Selected donor not found.")
    if not donor.available:
        raise HTTPException(
            status_code=409,
            detail="This donor is currently marked unavailable.",
        )
    if not can_donate(donor.blood_group, payload.blood_group.value):
        raise HTTPException(
            status_code=400,
            detail=f"Donor ({donor.blood_group}) is not compatible with {payload.blood_group.value}.",
        )

    # Create or update requester Hospital anchor
    existing_hosp = db.scalar(
        select(Hospital)
        .options(joinedload(Hospital.user))
        .where(Hospital.name == payload.requester_name)
    )
    if existing_hosp is not None:
        existing_hosp.latitude = payload.latitude
        existing_hosp.longitude = payload.longitude
        hosp = existing_hosp
    else:
        token = uuid.uuid4().hex[:8]
        phone = payload.contact_phone
        if db.scalar(select(User.id).where(User.phone == phone)) is not None:
            phone = generate_random_10digit_phone(db)

        h_user = User(
            name=payload.requester_name,
            email=f"emergency.{token}@redobin.local",
            phone=phone,
            password_hash=_get_demo_hash(),
            role=UserRole.HOSPITAL.value,
            is_active=True,
        )
        db.add(h_user)
        db.flush()
        hosp = Hospital(
            user_id=h_user.id,
            name=payload.requester_name,
            latitude=payload.latitude,
            longitude=payload.longitude,
            verified=True,
        )
        db.add(hosp)
        db.flush()

    pack_word = "pack" if payload.units_needed == 1 else "packs"
    generated_msg = (
        payload.custom_message.strip()
        if payload.custom_message and payload.custom_message.strip()
        else (
            f"URGENT BLOOD NEED (Redobin): {payload.blood_group.value} blood, "
            f"{payload.units_needed} {pack_word}, {payload.patient_sex.value} and "
            f"{payload.patient_age}yrs old. Requested by {payload.requester_name} "
            f"({payload.contact_phone})."
        )
    )

    req = BloodRequest(
        hospital_id=hosp.id,
        blood_group=payload.blood_group.value,
        units_needed=payload.units_needed,
        units_fulfilled=0,
        urgency=RequestUrgency.CRITICAL.value,
        radius_km=5.0,
        latitude=payload.latitude,
        longitude=payload.longitude,
        status=RequestStatus.OPEN.value,
        patient_name=payload.requester_name,
        contact_phone=payload.contact_phone,
        patient_age=payload.patient_age,
        patient_sex=payload.patient_sex.value,
        message_text=generated_msg,
        location_sharing_active=False,
    )
    db.add(req)
    db.flush()

    resp = DonorResponse(
        request_id=req.id,
        donor_id=donor.id,
        status=DonorResponseStatus.NOTIFIED.value,
        responded_at=None,
    )
    db.add(resp)
    db.commit()
    db.refresh(req)

    whatsapp_digits = "".join(ch for ch in donor.user.phone if ch.isdigit())
    return {
        "request_id": req.id,
        "donor_id": donor.id,
        "donor_name": donor.user.name,
        "donor_phone": donor.user.phone,
        "whatsapp_digits": whatsapp_digits,
        "message_text": generated_msg,
        "respond_query": f"?respond={req.id}&donor={donor.id}",
    }


@router.get(
    "/request-session/{request_id}",
    status_code=status.HTTP_200_OK,
    summary="Inspect emergency request status and live shared locations (active only while accepted)",
)
def get_emergency_request_session(
    request_id: int,
    donor_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_request_db),
) -> dict[str, object]:
    req = db.scalar(
        select(BloodRequest)
        .options(
            joinedload(BloodRequest.hospital).joinedload(Hospital.user),
            joinedload(BloodRequest.donor_responses)
            .joinedload(DonorResponse.donor)
            .joinedload(DonorProfile.user),
        )
        .where(BloodRequest.id == request_id)
    )
    if req is None:
        raise HTTPException(status_code=404, detail="Emergency request not found.")

    target_resp: DonorResponse | None = None
    if donor_id is not None:
        for r in req.donor_responses:
            if r.donor_id == donor_id:
                target_resp = r
                break
    if target_resp is None and req.donor_responses:
        # Prefer accepted response if present, else first notified
        accepted_list = [
            r
            for r in req.donor_responses
            if r.status == DonorResponseStatus.ACCEPTED.value
        ]
        target_resp = accepted_list[0] if accepted_list else req.donor_responses[0]

    sharing_live = bool(
        req.location_sharing_active
        and req.status == RequestStatus.OPEN.value
        and target_resp is not None
        and target_resp.status == DonorResponseStatus.ACCEPTED.value
    )

    requester_display_name = req.patient_name or req.hospital.name
    requester_display_phone = req.contact_phone or req.hospital.user.phone

    shared_locations = None
    if sharing_live and target_resp is not None:
        d_prof = target_resp.donor
        shared_locations = {
            "requester": {
                "name": requester_display_name,
                "latitude": req.latitude,
                "longitude": req.longitude,
            },
            "donor": {
                "name": d_prof.user.name,
                "phone": d_prof.user.phone,
                "blood_group": d_prof.blood_group,
                "latitude": d_prof.latitude,
                "longitude": d_prof.longitude,
            },
            "distance_km": round(
                haversine_km(
                    req.latitude,
                    req.longitude,
                    d_prof.latitude,
                    d_prof.longitude,
                ),
                2,
            ),
        }

    return {
        "request_id": req.id,
        "requester_name": requester_display_name,
        "requester_phone": requester_display_phone,
        "blood_group": req.blood_group,
        "units_needed": req.units_needed,
        "units_fulfilled": req.units_fulfilled,
        "patient_sex": req.patient_sex,
        "patient_age": req.patient_age,
        "message_text": req.message_text,
        "request_status": req.status,
        "donor_id": target_resp.donor_id if target_resp else None,
        "donor_name": target_resp.donor.user.name if target_resp else None,
        "donor_blood_group": target_resp.donor.blood_group if target_resp else None,
        "donor_response_status": target_resp.status if target_resp else "pending",
        "location_sharing_active": sharing_live,
        "shared_locations": shared_locations,
    }


@router.post(
    "/donor-decision",
    status_code=status.HTTP_200_OK,
    summary="Donor accepts or declines an emergency need (accepting starts mutual location sharing)",
)
def record_donor_decision(
    payload: DonorDecisionPayload,
    db: Session = Depends(get_request_db),
) -> dict[str, object]:
    req = db.get(BloodRequest, payload.request_id)
    if req is None:
        raise HTTPException(status_code=404, detail="Emergency request not found.")

    donor = db.scalar(
        select(DonorProfile)
        .options(joinedload(DonorProfile.user))
        .where(DonorProfile.id == payload.donor_id)
    )
    if donor is None:
        raise HTTPException(status_code=404, detail="Donor not found.")

    resp = db.scalar(
        select(DonorResponse).where(
            DonorResponse.request_id == req.id,
            DonorResponse.donor_id == donor.id,
        )
    )
    now = datetime.now(timezone.utc)
    if resp is None:
        resp = DonorResponse(
            request_id=req.id,
            donor_id=donor.id,
            status=DonorResponseStatus.NOTIFIED.value,
        )
        db.add(resp)

    if payload.decision == "accept":
        if req.status != RequestStatus.OPEN.value:
            raise HTTPException(
                status_code=409,
                detail="This blood request is already closed or fulfilled.",
            )
        if not can_donate(donor.blood_group, req.blood_group):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Donor blood group ({donor.blood_group}) is not compatible "
                    f"with requested group ({req.blood_group})."
                ),
            )
        resp.status = DonorResponseStatus.ACCEPTED.value
        resp.responded_at = now
        req.location_sharing_active = True
        req.tracking_stage = "Donation Coordinated"
        if req.requester_user_id:
            from app.models import UserNotification

            db.add(
                UserNotification(
                    user_id=req.requester_user_id,
                    request_id=req.id,
                    title="Donor Accepted Your Emergency Blood Need!",
                    message=(
                        f"{donor.user.name} ({donor.blood_group}) clicked ACCEPT on your request. "
                        "Live coordination and route ETA are now active."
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
            from app.models import UserNotification

            db.add(
                UserNotification(
                    user_id=req.requester_user_id,
                    request_id=req.id,
                    title="Donor Declined Emergency Request",
                    message=(
                        f"{donor.user.name} could not accept right now. Please contact the next nearby donor."
                    ),
                )
            )

    db.commit()
    return get_emergency_request_session(req.id, donor_id=donor.id, db=db)


@router.post(
    "/complete-blood-accepted",
    status_code=status.HTTP_200_OK,
    summary="End live location sharing when user clicks 'Blood Accepted'",
)
def complete_blood_accepted(
    payload: BloodAcceptedCompletePayload,
    db: Session = Depends(get_request_db),
) -> dict[str, object]:
    req = db.scalar(
        select(BloodRequest)
        .options(
            joinedload(BloodRequest.hospital),
            joinedload(BloodRequest.donor_responses),
        )
        .where(BloodRequest.id == payload.request_id)
    )
    if req is None:
        raise HTTPException(status_code=404, detail="Emergency request not found.")

    req.location_sharing_active = False
    req.units_fulfilled = req.units_needed
    req.status = RequestStatus.FULFILLED.value
    req.tracking_stage = "Request Fulfilled"

    hosp_name = req.hospital_name_manual or (
        req.hospital.name if req.hospital else "Verified Hospital"
    )
    for resp in req.donor_responses:
        if resp.status == DonorResponseStatus.ACCEPTED.value:
            already_logged = db.scalar(
                select(DonationRecord.id).where(
                    DonationRecord.donor_id == resp.donor_id,
                    DonationRecord.request_id == req.id,
                )
            )
            if already_logged is None:
                donor = db.get(DonorProfile, resp.donor_id)
                if donor is not None:
                    donor.verified_donations_count = (
                        donor.verified_donations_count or 0
                    ) + 1
                    donor.packs_donated = (donor.packs_donated or 0) + 1
                    donor.verified_donor = True
                    donor.last_donation_date = date.today()
                    db.add(
                        DonationRecord(
                            donor_id=donor.id,
                            request_id=req.id,
                            hospital_name=hosp_name,
                            units_donated=1,
                            donated_on=date.today(),
                            verified=True,
                        )
                    )

    db.commit()

    return {
        "request_id": req.id,
        "request_status": req.status,
        "location_sharing_active": False,
        "message": "Blood accepted! Live location sharing between donor and requester has ended.",
    }


@router.post(
    "/issues",
    status_code=status.HTTP_201_CREATED,
    summary="Save an issue report submitted from the Redobin settings drawer",
)
def submit_issue_report(
    payload: IssueReportCreatePayload,
    db: Session = Depends(get_request_db),
) -> dict[str, object]:
    cleaned_desc = payload.description.strip()
    if len(cleaned_desc) < 3:
        raise HTTPException(
            status_code=422,
            detail="Please describe the issue in at least 3 characters.",
        )

    issue = IssueReport(
        reporter_name=payload.reporter_name.strip() if payload.reporter_name else None,
        description=cleaned_desc,
    )
    db.add(issue)
    db.commit()
    db.refresh(issue)
    return {
        "id": issue.id,
        "reporter_name": issue.reporter_name,
        "description": issue.description,
        "created_at": issue.created_at.isoformat(),
    }


@router.get(
    "/issues",
    status_code=status.HTTP_200_OK,
    summary="List recent user-reported issues",
)
def list_issue_reports(
    db: Session = Depends(get_request_db),
) -> list[dict[str, object]]:
    rows = list(
        db.scalars(
            select(IssueReport).order_by(IssueReport.id.desc()).limit(20)
        ).all()
    )
    return [
        {
            "id": r.id,
            "reporter_name": r.reporter_name or "Anonymous User",
            "description": r.description,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]
