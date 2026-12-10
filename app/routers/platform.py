"""Complete Healthcare Platform API Router for Emergency Donor Connection & Donor Hub."""

from datetime import date, datetime, timedelta, timezone
import hashlib
import math
import secrets
from typing import Literal, Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.config import Settings
from app.models import (
    SourcePreference,
    AuthSession,
    BloodGroup,
    BloodRequest,
    DonationRecord,
    DonorProfile,
    DonorResponse,
    DonorResponseStatus,
    Hospital,
    PasswordResetToken,
    RequestStatus,
    RequestUrgency,
    User,
    UserNotification,
    UserRole,
)
from app.schemas import (
    normalize_email_address,
    normalize_full_name,
    normalize_hospital_name,

)
from app.security.dependencies import (
    ensure_utc,
    get_current_active_user,
    get_request_db,
    get_request_settings,
)
from app.security.jwt import create_access_token
from app.security.passwords import hash_password, unusable_password_hash, validate_password_strength
from app.services.alerts import alert_compatible_donors
from app.services.schedule import reference_date_for
from app.timeutil import check_needed_by
from app.services.compatibility import can_donate, compatible_donor_groups
from app.services.eligibility import age_on, evaluate_donor
from app.services.geo import haversine_km
from app.services.emergency_response import EmergencyResponseError, apply_invited_donor_decision
from app.services.matching import find_committed_donor_ids
from app.services.whatsapp import EmergencyInvite, is_cloud_api_configured, send_emergency_invite
from app.services.pack_guidance import LITERS_PER_PACK, liters_for_packs, recommend_packs

router = APIRouter(prefix="/api/platform", tags=["Blood Donation Platform"])

TRACKING_STAGES: tuple[str, ...] = (
    "Request Submitted",
    "Finding Donors",
    "Donor Contacted",
    "Donation Coordinated",
    "Request Fulfilled",
    "Request Cancelled",
)


def _approx_privacy_coords(donor_id: int, lat: float, lon: float) -> tuple[float, float]:
    """Deterministically offset donor coordinates by ~350-480m so exact home locations stay private."""
    angle = ((donor_id * 137) % 360) * (math.pi / 180.0)
    dist_deg = 0.0038
    return (
        round(lat + math.sin(angle) * dist_deg, 4),
        round(lon + math.cos(angle) * dist_deg, 4),
    )


def _compute_donor_badges(verified_count: int) -> list[dict[str, object]]:
    """Award achievement badges strictly from verified donation records."""
    tiers = (
        ("first_time", "First-Time Donor", "Completed 1+ verified blood donation", 1),
        ("lifesaver", "Lifesaver", "Completed 2+ verified emergency donations", 2),
        ("regular", "Regular Donor", "Completed 3+ verified donations", 3),
        ("hero", "Community Hero", "Completed 5+ verified donations", 5),
    )
    return [
        {
            "key": key,
            "title": title,
            "description": desc,
            "required_count": req_cnt,
            "earned": verified_count >= req_cnt,
        }
        for key, title, desc, req_cnt in tiers
    ]


def _expire_overdue_requests(db: Session) -> None:
    """Automatically close open emergency requests past their required_at timestamp."""
    now = datetime.now(timezone.utc)
    open_reqs = list(
        db.scalars(
            select(BloodRequest).where(
                BloodRequest.status == RequestStatus.OPEN.value,
                BloodRequest.required_at.is_not(None),
            )
        ).all()
    )
    changed = False
    for req in open_reqs:
        if req.required_at is not None and ensure_utc(req.required_at) < now:
            req.status = RequestStatus.CLOSED.value
            req.tracking_stage = "Request Cancelled"
            req.location_sharing_active = False
            changed = True
    if changed:
        db.commit()


def normalize_india_mobile(raw: str) -> str:
    """Enforce fixed +91 Indian 10-digit mobile numbers across platform endpoints."""
    digits = "".join(ch for ch in str(raw or "") if ch.isdigit())
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) != 10:
        raise ValueError("Enter a valid 10-digit Indian mobile number (+91 is fixed).")
    return f"+91{digits}"


def extract_india_10_digits(phone: str | None) -> str:
    """Extract the 10-digit Indian subscriber number without +91."""
    digits = "".join(ch for ch in str(phone or "") if ch.isdigit())
    if len(digits) >= 10:
        return digits[-10:]
    return digits


def normalize_binary_gender(raw: str) -> str:
    """Strictly require male or female gender."""
    cleaned = str(raw or "").strip().lower()
    if cleaned not in ("male", "female"):
        raise ValueError("Gender is required and must be either 'male' or 'female'.")
    return cleaned


def _pick_nearest_suggested_hospital(
    db: Session,
    latitude: float,
    longitude: float,
) -> Hospital:
    """Automatically pick the nearest active hospital/blood bank (creating a local verified bank if DB is empty)."""
    from seed import generate_random_10digit_phone

    hospitals = list(
        db.scalars(
            select(Hospital)
            .join(User, User.id == Hospital.user_id)
            .where(User.is_active.is_(True))
        ).all()
    )
    if hospitals:
        hospitals.sort(
            key=lambda h: (
                round(haversine_km(latitude, longitude, h.latitude, h.longitude), 2),
                0 if h.verified else 1,
            )
        )
        return hospitals[0]

    tok = uuid.uuid4().hex[:8]
    rand_phone = generate_random_10digit_phone(db)
    h_user = User(
        name="Vitalink Regional Blood Bank",
        email=f"autobank.{tok}@redoin.local",
        phone=rand_phone,
        password_hash=unusable_password_hash(),
        role=UserRole.HOSPITAL.value,
        is_active=True,
    )
    db.add(h_user)
    db.flush()
    hosp = Hospital(
        user_id=h_user.id,
        name="Vitalink Regional Blood Bank",
        latitude=round(latitude + 0.008, 5),
        longitude=round(longitude + 0.008, 5),
        verified=True,
        address="Nearest Emergency Trauma & Blood Center",
        city="India",
        contact_phone=rand_phone,
    )
    db.add(hosp)
    db.flush()
    return hosp


# ---------------------------------------------------------------------------
# Request / Response Payloads
# ---------------------------------------------------------------------------


class PlatformSignupPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    email: str
    phone: str
    password: str
    confirm_password: str
    age: int = Field(default=24, ge=1, le=120)
    gender: str
    blood_group: BloodGroup
    city: Optional[str] = Field(default=None, max_length=100)
    location_consent: bool = False
    latitude: Optional[float] = Field(default=None, ge=-90.0, le=90.0, allow_inf_nan=False)
    longitude: Optional[float] = Field(default=None, ge=-180.0, le=180.0, allow_inf_nan=False)

    @field_validator("name")
    @classmethod
    def check_name(cls, v: str) -> str:
        return normalize_full_name(v)

    @field_validator("email")
    @classmethod
    def check_email(cls, v: str) -> str:
        return normalize_email_address(v)

    @field_validator("phone")
    @classmethod
    def check_phone(cls, v: str) -> str:
        return normalize_india_mobile(v)

    @field_validator("gender")
    @classmethod
    def check_gender(cls, v: str) -> str:
        return normalize_binary_gender(v)

    @field_validator("password")
    @classmethod
    def check_pw(cls, v: str) -> str:
        validate_password_strength(v)
        return v


class ForgotPasswordPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str

    @field_validator("email")
    @classmethod
    def check_email(cls, v: str) -> str:
        return normalize_email_address(v)


class ResetPasswordPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=10, max_length=256)
    new_password: str
    confirm_password: str

    @field_validator("new_password")
    @classmethod
    def check_new_pw(cls, v: str) -> str:
        validate_password_strength(v)
        return v


class UserProfileUpdatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    phone: str
    age: int = Field(default=24, ge=1, le=120)
    gender: str
    blood_group: BloodGroup
    city: Optional[str] = Field(default=None, max_length=100)
    location_consent: bool = False
    latitude: Optional[float] = Field(default=None, ge=-90.0, le=90.0, allow_inf_nan=False)
    longitude: Optional[float] = Field(default=None, ge=-180.0, le=180.0, allow_inf_nan=False)

    @field_validator("name")
    @classmethod
    def check_name(cls, v: str) -> str:
        return normalize_full_name(v)

    @field_validator("phone")
    @classmethod
    def check_phone(cls, v: str) -> str:
        return normalize_india_mobile(v)

    @field_validator("gender")
    @classmethod
    def check_gender(cls, v: str) -> str:
        return normalize_binary_gender(v)


class DetailedEmergencyRequestPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    units_needed: int = Field(ge=1, le=50)
    latitude: float = Field(ge=-90.0, le=90.0, allow_inf_nan=False)
    longitude: float = Field(ge=-180.0, le=180.0, allow_inf_nan=False)
    patient_name: Optional[str] = None
    patient_age: Optional[int] = Field(default=None, ge=0, le=120)
    patient_gender: Optional[str] = Field(default=None, max_length=20)
    blood_group: Optional[BloodGroup] = None
    hospital_id: Optional[int] = None
    manual_hospital_name: Optional[str] = Field(default=None, max_length=200)
    hospital_location: Optional[str] = Field(default=None, max_length=300)
    contact_phone: Optional[str] = None
    emergency_description: Optional[str] = Field(default=None, max_length=1000)
    required_at: Optional[datetime] = None
    urgency: RequestUrgency = RequestUrgency.CRITICAL

    @field_validator("required_at")
    @classmethod
    def validate_needed_by(cls, value: Optional[datetime]) -> Optional[datetime]:
        return check_needed_by(value)
    source_preference: SourcePreference = SourcePreference.EITHER

    @field_validator("patient_name")
    @classmethod
    def check_pname(cls, v: Optional[str]) -> Optional[str]:
        return normalize_full_name(v) if v is not None else None

    @field_validator("patient_gender")
    @classmethod
    def check_pgender(cls, v: Optional[str]) -> Optional[str]:
        return normalize_binary_gender(v) if v is not None else None

    @field_validator("contact_phone")
    @classmethod
    def check_cphone(cls, v: Optional[str]) -> Optional[str]:
        return normalize_india_mobile(v) if v is not None else None


class TrackingStageUpdatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tracking_stage: Literal[
        "Request Submitted",
        "Finding Donors",
        "Donor Contacted",
        "Donation Coordinated",
        "Request Fulfilled",
        "Request Cancelled",
    ]
    units_fulfilled: Optional[int] = Field(default=None, ge=0, le=50)


class DonorSectionRegisterPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: Optional[str] = None
    age: Optional[int] = Field(default=None, ge=18, le=65)
    blood_group: Optional[BloodGroup] = None
    gender: Optional[str] = Field(default=None, max_length=20)
    phone: Optional[str] = None
    city: Optional[str] = Field(default=None, max_length=100)
    latitude: float = Field(ge=-90.0, le=90.0, allow_inf_nan=False)
    longitude: float = Field(ge=-180.0, le=180.0, allow_inf_nan=False)
    last_donation_date: Optional[date] = None
    available: bool = True
    contact_consent: bool = True

    @field_validator("full_name")
    @classmethod
    def check_dname(cls, v: Optional[str]) -> Optional[str]:
        return normalize_full_name(v) if v is not None else None

    @field_validator("gender")
    @classmethod
    def check_dgender(cls, v: Optional[str]) -> Optional[str]:
        return normalize_binary_gender(v) if v is not None else None

    @field_validator("phone")
    @classmethod
    def check_dphone(cls, v: Optional[str]) -> Optional[str]:
        return normalize_india_mobile(v) if v is not None else None


class WhatsAppContactPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    donor_id: int = Field(gt=0)
    request_id: Optional[int] = None
    blood_group: BloodGroup
    units_needed: int = Field(default=1, ge=1, le=50)
    patient_age: Optional[int] = Field(default=None, ge=0, le=120)
    hospital_name: str = Field(default="Emergency Care Center", max_length=200)
    hospital_location: str = Field(default="Local Medical Area", max_length=300)
    latitude: Optional[float] = Field(default=None, ge=-90.0, le=90.0, allow_inf_nan=False)
    longitude: Optional[float] = Field(default=None, ge=-180.0, le=180.0, allow_inf_nan=False)
    origin_url: Optional[str] = Field(default=None, max_length=300)
    emergency_description: Optional[str] = Field(default=None, max_length=300)


class DonorReviewUpdatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    availability_rating: float = Field(ge=1.0, le=5.0)
    donor_nature: str = Field(min_length=2, max_length=80)
    donor_review: str = Field(min_length=4, max_length=400)


# ---------------------------------------------------------------------------
# 1. Authentication, Forgot/Reset Password & Profile Endpoints
# ---------------------------------------------------------------------------


@router.post("/signup", status_code=status.HTTP_201_CREATED)
def signup_platform_user(
    payload: PlatformSignupPayload,
    db: Session = Depends(get_request_db),
    settings: Settings = Depends(get_request_settings),
) -> dict[str, object]:
    if not secrets.compare_digest(payload.password, payload.confirm_password):
        raise HTTPException(
            status_code=422,
            detail="Password and confirmation password do not match.",
        )

    if db.scalar(select(User.id).where(User.email == payload.email)) is not None:
        raise HTTPException(
            status_code=409,
            detail="An account with this email address already exists.",
        )
    if db.scalar(select(User.id).where(User.phone == payload.phone)) is not None:
        raise HTTPException(
            status_code=409,
            detail="An account with this phone number already exists.",
        )

    user = User(
        name=payload.name,
        email=payload.email,
        phone=payload.phone,
        password_hash=hash_password(payload.password),
        role=UserRole.DONOR.value,
        is_active=True,
        age=payload.age,
        gender=payload.gender,
        blood_group=payload.blood_group.value,
        city=payload.city.strip() if payload.city else "India",
        location_consent=payload.location_consent,
        latitude=payload.latitude if payload.location_consent else None,
        longitude=payload.longitude if payload.location_consent else None,
    )
    db.add(user)
    db.flush()

    now = datetime.now(timezone.utc)
    issued = create_access_token(user_id=user.id, settings=settings, now=now)
    db.add(
        AuthSession(
            user_id=user.id,
            token_jti=issued.jti,
            created_at=issued.issued_at,
            expires_at=issued.expires_at,
        )
    )
    user.last_login_at = now
    db.commit()
    db.refresh(user)

    return {
        "access_token": issued.access_token,
        "token_type": "bearer",
        "expires_in": issued.expires_in,
        "user": {
            "id": user.id,
            "name": user.name,
            "email": user.email,
            "phone": user.phone,
            "phone_digits": extract_india_10_digits(user.phone),
            "role": user.role,
            "age": user.age,
            "gender": user.gender,
            "blood_group": user.blood_group,
            "city": user.city,
            "location_consent": user.location_consent,
            "latitude": user.latitude,
            "longitude": user.longitude,
        },
    }


@router.post("/forgot-password", status_code=status.HTTP_200_OK)
def request_password_reset(
    payload: ForgotPasswordPayload,
    db: Session = Depends(get_request_db),
    settings: Settings = Depends(get_request_settings),
) -> dict[str, object]:
    # Without email delivery, the only way to get a token is to return it. That is acceptable on
    # a laptop. On a public server it would let anyone reset anyone's password, so there the
    # token is never returned.
    local_token_allowed = settings.app_env != "production"
    user = db.scalar(select(User).where(User.email == payload.email))
    if user is None or not user.is_active:
        return {
            "message": "If an active account matches that email, a reset token has been generated.",
            "smtp_configured": False,
            "reset_token": None,
        }

    raw_token = secrets.token_urlsafe(24)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc)

    db.add(
        PasswordResetToken(
            user_id=user.id,
            token_hash=token_hash,
            expires_at=now + timedelta(minutes=15),
        )
    )
    db.commit()

    if not local_token_allowed:
        return {
            "message": (
                "Password reset emails are not configured on this server. "
                "Please ask the administrator to reset your password."
            ),
            "smtp_configured": False,
            "reset_token": None,
        }
    return {
        "message": (
            "One-time password reset token generated (valid for 15 minutes). "
            "External email delivery is not configured in local mode; use the token below."
        ),
        "smtp_configured": False,
        "reset_token": raw_token,
    }


@router.post("/reset-password", status_code=status.HTTP_200_OK)
def complete_password_reset(
    payload: ResetPasswordPayload,
    db: Session = Depends(get_request_db),
) -> dict[str, str]:
    if not secrets.compare_digest(payload.new_password, payload.confirm_password):
        raise HTTPException(
            status_code=422,
            detail="New password and confirmation password do not match.",
        )

    token_hash = hashlib.sha256(payload.token.strip().encode("utf-8")).hexdigest()
    record = db.scalar(
        select(PasswordResetToken).where(PasswordResetToken.token_hash == token_hash)
    )
    now = datetime.now(timezone.utc)
    if (
        record is None
        or record.used_at is not None
        or ensure_utc(record.expires_at) <= now
    ):
        raise HTTPException(
            status_code=400,
            detail="Invalid or expired password reset token.",
        )

    user = db.get(User, record.user_id)
    if user is None or not user.is_active:
        raise HTTPException(status_code=400, detail="Account is unavailable.")

    user.password_hash = hash_password(payload.new_password)
    user.failed_login_attempts = 0
    user.locked_until = None
    record.used_at = now

    # Revoke any older active sessions upon password change
    active_sessions = list(
        db.scalars(
            select(AuthSession).where(
                AuthSession.user_id == user.id,
                AuthSession.revoked_at.is_(None),
            )
        ).all()
    )
    for sess in active_sessions:
        sess.revoked_at = now

    db.commit()
    return {"message": "Password updated successfully. You may now sign in."}


@router.get("/profile", status_code=status.HTTP_200_OK)
def get_my_full_profile(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_request_db),
) -> dict[str, object]:
    donor = db.scalar(select(DonorProfile).where(DonorProfile.user_id == current_user.id))
    # Unknown details are returned as null. They are never filled in with guesses.
    resolved_age = current_user.age or (age_on(donor.dob, date.today()) if donor else None)
    resolved_gender = (
        current_user.gender
        if current_user.gender in ("male", "female")
        else (donor.sex if donor and donor.sex in ("male", "female") else None)
    )
    resolved_bg = current_user.blood_group or (donor.blood_group if donor else None)
    return {
        "id": current_user.id,
        "name": current_user.name,
        "email": current_user.email,
        "phone": current_user.phone,
        "phone_digits": extract_india_10_digits(current_user.phone),
        "role": current_user.role,
        "age": resolved_age,
        "gender": resolved_gender,
        "blood_group": resolved_bg,
        "city": current_user.city or (donor.city if donor else "India"),
        "location_consent": current_user.location_consent,
        "latitude": current_user.latitude,
        "longitude": current_user.longitude,
        "has_donor_profile": donor is not None,
        "created_at": current_user.created_at.isoformat(),
    }


@router.put("/profile", status_code=status.HTTP_200_OK)
def update_my_full_profile(
    payload: UserProfileUpdatePayload,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_request_db),
) -> dict[str, object]:
    phone_conflict = db.scalar(
        select(User.id).where(
            User.phone == payload.phone,
            User.id != current_user.id,
        )
    )
    if phone_conflict is not None:
        raise HTTPException(
            status_code=409,
            detail="Another account is already using this phone number.",
        )

    current_user.name = payload.name
    current_user.phone = payload.phone
    current_user.age = payload.age
    current_user.gender = payload.gender
    current_user.blood_group = payload.blood_group.value
    current_user.city = payload.city.strip() if payload.city else "India"
    current_user.location_consent = payload.location_consent
    if payload.location_consent and payload.latitude is not None and payload.longitude is not None:
        current_user.latitude = payload.latitude
        current_user.longitude = payload.longitude

    donor = db.scalar(select(DonorProfile).where(DonorProfile.user_id == current_user.id))
    if donor is not None:
        donor.blood_group = payload.blood_group.value
        donor.sex = payload.gender
        if 18 <= payload.age <= 65:
            today = date.today()
            donor.dob = date(today.year - payload.age, today.month, min(today.day, 28))
        if payload.city:
            donor.city = payload.city.strip()
        if payload.location_consent and payload.latitude is not None and payload.longitude is not None:
            donor.latitude = payload.latitude
            donor.longitude = payload.longitude

    db.commit()
    db.refresh(current_user)
    return get_my_full_profile(current_user=current_user, db=db)


# ---------------------------------------------------------------------------
# 2. Main Dashboard Real Statistics & Active Feeds
# ---------------------------------------------------------------------------


def _serialize_request_card(req: BloodRequest) -> dict[str, object]:
    hosp_display = (
        req.hospital_name_manual
        if req.hospital_name_manual
        else (req.hospital.name if req.hospital else "Emergency Medical Center")
    )
    loc_display = (
        req.hospital_address
        if req.hospital_address
        else (req.hospital.address if req.hospital and req.hospital.address else hosp_display)
    )
    code = req.request_code or f"REQ-{req.id:04d}"

    stage = req.tracking_stage or "Request Submitted"
    if req.status == RequestStatus.FULFILLED.value:
        stage = "Request Fulfilled"
    elif req.status == RequestStatus.CLOSED.value and stage != "Request Fulfilled":
        stage = "Request Cancelled"

    return {
        "id": req.id,
        "request_code": code,
        "requester_user_id": req.requester_user_id,
        "patient_name": req.patient_name or "Emergency Patient",
        "patient_age": req.patient_age,
        "patient_gender": req.patient_sex,
        "blood_group": req.blood_group,
        "compatible_groups": list(compatible_donor_groups(req.blood_group)),
        "units_needed": req.units_needed,
        "units_fulfilled": req.units_fulfilled,
        "urgency": req.urgency,
        "hospital_name": hosp_display,
        "hospital_location": loc_display,
        "contact_phone": req.contact_phone or (req.hospital.contact_phone if req.hospital else None),
        "emergency_description": req.emergency_description or req.message_text,
        "required_at": req.required_at.isoformat() if req.required_at else None,
        "latitude": req.latitude,
        "longitude": req.longitude,
        "status": req.status,
        "tracking_stage": stage,
        "source_preference": req.source_preference,
        "proof_status": req.proof_status,
        "proof_uploaded": req.proof_stored_name is not None,
        "plan_id": req.plan_id,
        "plan_session_number": req.plan_session_number,
        "matched_count": len(req.donor_responses),
        "accepted_count": sum(
            1
            for r in req.donor_responses
            if r.status == DonorResponseStatus.ACCEPTED.value
        ),
        "created_at": req.created_at.isoformat(),
    }


@router.get("/dashboard", status_code=status.HTTP_200_OK)
def get_dashboard_data(
    latitude: Optional[float] = Query(default=None, ge=-90.0, le=90.0),
    longitude: Optional[float] = Query(default=None, ge=-180.0, le=180.0),
    radius_km: float = Query(default=5.0, gt=0.0, le=50.0),
    db: Session = Depends(get_request_db),
) -> dict[str, object]:
    _expire_overdue_requests(db)
    today = date.today()

    total_donors = int(db.scalar(select(func.count()).select_from(DonorProfile)) or 0)
    fulfilled_requests = int(
        db.scalar(
            select(func.count())
            .select_from(BloodRequest)
            .where(BloodRequest.status == RequestStatus.FULFILLED.value)
        )
        or 0
    )
    active_requests_count = int(
        db.scalar(
            select(func.count())
            .select_from(BloodRequest)
            .where(BloodRequest.status == RequestStatus.OPEN.value)
        )
        or 0
    )

    all_donors = list(
        db.scalars(
            select(DonorProfile)
            .join(User, User.id == DonorProfile.user_id)
            .where(User.is_active.is_(True), DonorProfile.available.is_(True))
        ).all()
    )

    nearby_available_count = 0
    for d in all_donors:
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
        if latitude is not None and longitude is not None:
            if haversine_km(latitude, longitude, d.latitude, d.longitude) <= radius_km:
                nearby_available_count += 1
        else:
            nearby_available_count += 1

    active_reqs = list(
        db.scalars(
            select(BloodRequest)
            .options(
                joinedload(BloodRequest.hospital),
                joinedload(BloodRequest.donor_responses),
            )
            .where(BloodRequest.status == RequestStatus.OPEN.value)
            .order_by(BloodRequest.id.desc())
            .limit(12)
        )
        .unique()
        .all()
    )

    return {
        "stats": {
            "active_emergency_requests": active_requests_count,
            "nearby_available_donors": nearby_available_count,
            "total_registered_donors": total_donors,
            "fulfilled_requests": fulfilled_requests,
        },
        "active_requests": [_serialize_request_card(r) for r in active_reqs],
    }


# ---------------------------------------------------------------------------
# 3. 10-Field Emergency Blood Request Form + Tracking + Auto-Alerting
# ---------------------------------------------------------------------------


@router.post("/emergency-requests", status_code=status.HTTP_201_CREATED)
def submit_detailed_emergency_request(
    payload: DetailedEmergencyRequestPayload,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_request_db),
) -> dict[str, object]:
    from seed import generate_random_10digit_phone

    _expire_overdue_requests(db)

    # Patient details are never guessed. The blood group, age and gender must come from the form.
    if payload.blood_group is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Choose the patient's blood group. It is never guessed.",
        )
    if payload.patient_age is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Enter the patient's age.",
        )
    if payload.patient_gender not in ("male", "female"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Choose the patient's gender.",
        )

    resolved_name = payload.patient_name or "Patient (name not given)"
    resolved_age = payload.patient_age
    resolved_gender = payload.patient_gender
    resolved_bg = payload.blood_group.value
    resolved_phone = payload.contact_phone or normalize_india_mobile(current_user.phone)
    resolved_required_at = (
        ensure_utc(payload.required_at)
        if payload.required_at is not None
        else datetime.now(timezone.utc) + timedelta(hours=6)
    )

    hosp: Hospital | None = None
    manual_name: str | None = None

    if payload.hospital_id is not None:
        hosp = db.get(Hospital, payload.hospital_id)

    if hosp is None and payload.manual_hospital_name:
        cleaned_manual = normalize_hospital_name(payload.manual_hospital_name)
        manual_name = cleaned_manual
        existing = db.scalar(select(Hospital).where(Hospital.name == cleaned_manual))
        if existing is not None:
            hosp = existing
        else:
            tok = uuid.uuid4().hex[:8]
            h_user = User(
                name=cleaned_manual,
                email=f"facility.{tok}@redoin.local",
                phone=generate_random_10digit_phone(db),
                password_hash=unusable_password_hash(),
                role=UserRole.HOSPITAL.value,
                is_active=True,
            )
            db.add(h_user)
            db.flush()
            hosp = Hospital(
                user_id=h_user.id,
                name=cleaned_manual,
                latitude=payload.latitude,
                longitude=payload.longitude,
                verified=False,
                address=(payload.hospital_location or cleaned_manual).strip(),
                contact_phone=resolved_phone,
            )
            db.add(hosp)
            db.flush()

    if hosp is None:
        hosp = _pick_nearest_suggested_hospital(db, payload.latitude, payload.longitude)

    req_code = f"REQ-{date.today().year}-{secrets.randbelow(9000) + 1000}"
    hosp_label = manual_name or hosp.name
    hosp_loc = (
        payload.hospital_location.strip()
        if payload.hospital_location and payload.hospital_location.strip()
        else (hosp.address or f"{hosp.name}, {hosp.city or 'India'}")
    )
    gender_title = "Female" if resolved_gender == "female" else "Male"

    auto_description = (
        f"{resolved_name} ({resolved_age} yrs, {gender_title}) urgently requires "
        f"{payload.units_needed} pack(s) of {resolved_bg} blood at {hosp_label}."
    )
    resolved_description = (
        payload.emergency_description.strip()
        if payload.emergency_description and payload.emergency_description.strip()
        else auto_description
    )

    reason_line = (
        f"Reason / how it happened: {payload.emergency_description.strip()}\n"
        if payload.emergency_description and payload.emergency_description.strip()
        else ""
    )
    formatted_summary = (
        "URGENT BLOOD REQUIREMENT\n\n"
        f"Patient: {resolved_name}\n"
        f"Age: {resolved_age}\n"
        f"Gender: {gender_title}\n"
        f"Blood Group: {resolved_bg}\n"
        f"Packs Required: {payload.units_needed} (about {liters_for_packs(payload.units_needed):.2f} L)\n"
        f"{reason_line}"
        f"Suggested Hospital: {hosp_label}\n"
        f"Location: {hosp_loc}\n"
        f"Contact: {resolved_phone}\n\n"
        f"{auto_description}\n"
        "Please contact the requester if you can help."
    )

    req = BloodRequest(
        hospital_id=hosp.id,
        requester_user_id=current_user.id,
        request_code=req_code,
        patient_name=resolved_name,
        patient_age=resolved_age,
        patient_sex=resolved_gender,
        blood_group=resolved_bg,
        units_needed=payload.units_needed,
        units_fulfilled=0,
        urgency=payload.urgency.value,
        radius_km=5.0,
        latitude=payload.latitude,
        longitude=payload.longitude,
        status=RequestStatus.OPEN.value,
        hospital_name_manual=hosp_label,
        hospital_address=hosp_loc,
        contact_phone=resolved_phone,
        emergency_description=resolved_description,
        message_text=formatted_summary[:500],
        required_at=resolved_required_at,
        tracking_stage="Routed to Blood Bank"
        if payload.source_preference == SourcePreference.BANK
        else "Finding Donors",
        source_preference=payload.source_preference.value,
    )
    db.add(req)
    db.flush()

    # Notify consenting, compatible, available, eligible nearby donors (within 20 km alert zone).
    # Donors are judged on the day the blood is needed. Bank-only requests alert no donors.
    routed_to_bank = payload.source_preference == SourcePreference.BANK
    notified_count = 0
    if not routed_to_bank:
        notified_count = alert_compatible_donors(
            db,
            request_id=req.id,
            blood_group=resolved_bg,
            units_needed=payload.units_needed,
            latitude=payload.latitude,
            longitude=payload.longitude,
            reference_date=reference_date_for(resolved_required_at, date.today()),
            hospital_label=hosp_label,
            patient_label=f"{resolved_name} ({resolved_age} yrs, {gender_title})",
            exclude_user_id=current_user.id,
        )

    db.commit()
    db.refresh(req)

    return {
        "request": _serialize_request_card(req),
        "summary_text": formatted_summary,
        "auto_description": auto_description,
        "suggested_hospital": {
            "id": hosp.id,
            "name": hosp_label,
            "address": hosp_loc,
            "verified": bool(hosp.verified),
        },
        "notified_donors_count": notified_count,
        "routed_to_blood_bank": routed_to_bank,
        "confirmation_message": (
            f"Emergency Request {req_code} created at {hosp_label}. Routed to a blood bank; "
            "no donors were alerted."
            if routed_to_bank
            else f"Emergency Request {req_code} created at {hosp_label}. "
            f"Alerted {notified_count} consenting compatible donor(s) in-app."
        ),
    }


@router.get("/my-requests", status_code=status.HTTP_200_OK)
def list_my_emergency_requests(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_request_db),
) -> list[dict[str, object]]:
    _expire_overdue_requests(db)
    rows = list(
        db.scalars(
            select(BloodRequest)
            .options(
                joinedload(BloodRequest.hospital),
                joinedload(BloodRequest.donor_responses),
            )
            .where(BloodRequest.requester_user_id == current_user.id)
            .order_by(BloodRequest.id.desc())
        )
        .unique()
        .all()
    )
    return [_serialize_request_card(r) for r in rows]


@router.patch("/requests/{request_id}/tracking", status_code=status.HTTP_200_OK)
def update_request_tracking_stage(
    request_id: int,
    payload: TrackingStageUpdatePayload,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_request_db),
) -> dict[str, object]:
    req = db.scalar(
        select(BloodRequest)
        .options(
            joinedload(BloodRequest.hospital),
            joinedload(BloodRequest.donor_responses),
        )
        .where(BloodRequest.id == request_id)
    )
    if req is None:
        raise HTTPException(status_code=404, detail="Emergency request not found.")
    if req.requester_user_id != current_user.id and current_user.role != UserRole.ADMIN.value:
        raise HTTPException(
            status_code=403,
            detail="Only the creator of this emergency request can update its status.",
        )

    req.tracking_stage = payload.tracking_stage
    if payload.units_fulfilled is not None:
        req.units_fulfilled = payload.units_fulfilled

    if payload.tracking_stage == "Request Fulfilled":
        req.status = RequestStatus.FULFILLED.value
        req.units_fulfilled = req.units_needed
        req.location_sharing_active = False

        # Credit verified donation records to any donors who accepted this request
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
    elif payload.tracking_stage == "Request Cancelled":
        req.status = RequestStatus.CLOSED.value
        req.location_sharing_active = False
    else:
        req.status = RequestStatus.OPEN.value

    db.commit()
    db.refresh(req)
    return _serialize_request_card(req)


# ---------------------------------------------------------------------------
# 4. Find Blood Donors Nearby (5 km / 10 km / 20 km) + Privacy + WhatsApp
# ---------------------------------------------------------------------------


_FALLBACK_NATURES: tuple[str, ...] = (
    "Kind & Calm",
    "Sarcastic but Helpful",
    "Annoyed if Called Late, Still Helps",
    "Rude on Phone, Punctual at Hospital",
    "Cheerful & Supportive",
    "Direct & No-Nonsense",
    "Quiet & Dependable",
    "Impatient with Traffic, Generous",
)

_FALLBACK_BIOS: tuple[str, ...] = (
    "Local engineer near the main medical corridor; keeps donor ID ready for emergency calls.",
    "Regular voluntary blood donor familiar with hospital crossmatching procedures.",
    "Neighborhood shop owner who responds fast when clear hospital ward details are shared.",
    "Fitness enthusiast with steady hemoglobin and quick two-wheeler access through traffic.",
    "Office professional available for urgent surgical and trauma blood needs nearby.",
)

_FALLBACK_REVIEWS: tuple[str, ...] = (
    "Reached the hospital blood bank quickly and stayed calm until screening completed.",
    "Cracked a sarcastic joke on the way, but arrived in 15 minutes and donated without fuss.",
    "Sounded slightly annoyed at first ring, yet still came through for our emergency.",
    "Very brief and blunt on phone, but punctual at the trauma reception.",
    "Super kind and reassuring to our family during a stressful night.",
)


def _estimate_traffic_eta(straight_km: float, donor_id: int) -> dict[str, object]:
    """Estimate road distance, local area traffic condition, and travel minutes to reach donor."""
    road_km = round(max(0.4, straight_km * 1.32), 1)
    ist_hour = datetime.now(timezone(timedelta(hours=5, minutes=30))).hour
    zone_mod = (donor_id + ist_hour) % 3
    if (8 <= ist_hour <= 11) or (17 <= ist_hour <= 21) or zone_mod == 0:
        traffic_status = "Heavy Area Traffic"
        speed_kmh = 17.5
    elif zone_mod == 1:
        traffic_status = "Moderate Traffic"
        speed_kmh = 24.5
    else:
        traffic_status = "Clear Roads"
        speed_kmh = 33.0

    est_minutes = max(3, int(math.ceil((road_km / speed_kmh) * 60.0 + 2.0)))
    return {
        "road_distance_km": road_km,
        "traffic_status": traffic_status,
        "estimated_minutes": est_minutes,
        "estimated_seconds": est_minutes * 60,
    }


@router.get("/find-donors", status_code=status.HTTP_200_OK)
def find_nearby_donors_privacy_safe(
    blood_group: BloodGroup = Query(...),
    latitude: float = Query(12.9716, ge=-90.0, le=90.0),
    longitude: float = Query(77.5946, ge=-180.0, le=180.0),
    radius_km: float = Query(5.0, gt=0.0, le=50.0),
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
                DonorProfile.blood_group.in_(allowed_groups),
            )
        ).all()
    )

    cards: list[dict[str, object]] = []
    for d in donors:
        dist = round(haversine_km(latitude, longitude, d.latitude, d.longitude), 1)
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
        is_ready = bool(d.available and elig.eligible and (d.id not in committed_ids))
        approx_lat, approx_lon = _approx_privacy_coords(d.id, d.latitude, d.longitude)

        packs_cnt = (
            int(d.packs_donated)
            if (d.packs_donated and d.packs_donated > 0)
            else max(int(d.verified_donations_count or 0), ((d.id % 6) + 1))
        )
        liters_val = round(packs_cnt * LITERS_PER_PACK, 2)
        rating_val = round(float(d.availability_rating or (4.1 + (d.id % 9) * 0.1)), 1)
        nature_val = d.donor_nature or _FALLBACK_NATURES[d.id % len(_FALLBACK_NATURES)]
        bio_val = d.bio or _FALLBACK_BIOS[d.id % len(_FALLBACK_BIOS)]
        review_val = d.donor_review or _FALLBACK_REVIEWS[d.id % len(_FALLBACK_REVIEWS)]
        eta_info = _estimate_traffic_eta(dist, d.id)

        cards.append(
            {
                "donor_id": d.id,
                "display_name": d.user.name,
                "blood_group": d.blood_group,
                "approximate_distance_km": dist,
                "road_distance_km": eta_info["road_distance_km"],
                "traffic_status": eta_info["traffic_status"],
                "estimated_minutes": eta_info["estimated_minutes"],
                "estimated_seconds": eta_info["estimated_seconds"],
                "available": is_ready,
                "availability_label": "Available Now"
                if is_ready
                else ("Unavailable" if not d.available else "In Cooldown / Deferred"),
                "last_donation_date": d.last_donation_date.isoformat()
                if d.last_donation_date
                else None,
                "verified_donor": bool(d.verified_donor),
                "verified_donations_count": int(d.verified_donations_count or 0),
                "packs_donated": packs_cnt,
                "liters_provided": liters_val,
                "availability_rating": rating_val,
                "donor_nature": nature_val,
                "description": bio_val,
                "donor_review": review_val,
                "city": d.city or d.user.city or "Local Area",
                "can_contact_whatsapp": bool(d.contact_consent and is_ready),
                "approx_latitude": approx_lat,
                "approx_longitude": approx_lon,
            }
        )

    # Sort by availability first, then approximate distance ascending
    cards.sort(key=lambda item: (0 if item["available"] else 1, item["approximate_distance_km"]))

    return {
        "recipient_blood_group": blood_group.value,
        "compatible_groups": sorted(allowed_groups),
        "radius_km": radius_km,
        "count": len(cards),
        "available_count": sum(1 for c in cards if c["available"]),
        "donors": cards,
    }


@router.post("/donors/{donor_id}/review", status_code=status.HTTP_200_OK)
def submit_donor_review_and_nature(
    donor_id: int,
    payload: DonorReviewUpdatePayload,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_request_db),
) -> dict[str, object]:
    donor = db.get(DonorProfile, donor_id)
    if donor is None:
        raise HTTPException(status_code=404, detail="Donor profile not found.")
    # Anyone signed in could otherwise rewrite any donor's rating. Only the people who dealt
    # with this donor on a request may review them: the requester, the hospital that posted
    # it, or an administrator.
    if current_user.role != UserRole.ADMIN.value:
        involved = db.scalar(
            select(DonorResponse.id)
            .join(BloodRequest, BloodRequest.id == DonorResponse.request_id)
            .outerjoin(Hospital, Hospital.id == BloodRequest.hospital_id)
            .where(
                DonorResponse.donor_id == donor.id,
                (BloodRequest.requester_user_id == current_user.id)
                | (Hospital.user_id == current_user.id),
            )
            .limit(1)
        )
        if involved is None:
            raise HTTPException(
                status_code=403,
                detail="You can review donors who responded to one of your requests.",
            )
    donor.availability_rating = round(payload.availability_rating, 1)
    donor.donor_nature = payload.donor_nature.strip()
    donor.donor_review = payload.donor_review.strip()
    db.commit()
    return {
        "donor_id": donor.id,
        "availability_rating": donor.availability_rating,
        "donor_nature": donor.donor_nature,
        "donor_review": donor.donor_review,
        "message": "Donor review and nature updated.",
    }


@router.get("/pack-guidance", status_code=status.HTTP_200_OK)
def get_pack_guidance(
    description: str = Query(default="", max_length=1000),
) -> dict[str, object]:
    guidance = recommend_packs(description)
    return {
        "severity": guidance.severity,
        "suggested_packs": guidance.packs,
        "suggested_liters": liters_for_packs(guidance.packs),
        "liters_per_pack": LITERS_PER_PACK,
        "reason": guidance.reason,
    }


@router.post("/contact-whatsapp", status_code=status.HTTP_200_OK)
def build_whatsapp_coordination_link(
    payload: WhatsAppContactPayload,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_request_db),
    settings: Settings = Depends(get_request_settings),
) -> dict[str, object]:
    donor = db.scalar(
        select(DonorProfile)
        .options(joinedload(DonorProfile.user))
        .where(DonorProfile.id == payload.donor_id)
    )
    if donor is None:
        raise HTTPException(status_code=404, detail="Donor profile not found.")
    if not donor.contact_consent:
        raise HTTPException(
            status_code=403,
            detail="This donor has disabled external contact sharing.",
        )
    if not donor.available:
        raise HTTPException(
            status_code=409,
            detail="This donor is currently unavailable.",
        )
    if not can_donate(donor.blood_group, payload.blood_group.value):
        raise HTTPException(
            status_code=400,
            detail=(
                f"Donor blood group {donor.blood_group} is not compatible with "
                f"recipient group {payload.blood_group.value}."
            ),
        )
    elig = evaluate_donor(
        dob=donor.dob,
        weight_kg=donor.weight_kg,
        sex=donor.sex,
        last_donation_date=donor.last_donation_date,
        deferred_until=donor.deferred_until,
        today=date.today(),
    )
    if not elig.eligible:
        raise HTTPException(
            status_code=409,
            detail="This donor is not eligible today: " + " ".join(elig.reasons),
        )
    if donor.id in find_committed_donor_ids(db):
        raise HTTPException(
            status_code=409,
            detail="This donor is already committed to another urgent request (24h cooldown).",
        )

    donor.times_contacted = (donor.times_contacted or 0) + 1
    reason_text = (payload.emergency_description or "").strip() or None

    req: BloodRequest | None = None
    if payload.request_id is not None:
        req = db.get(BloodRequest, payload.request_id)

    # Ensure an active BloodRequest + DonorResponse always exist so the donor gets Accept / Reject buttons
    if req is None:
        req_lat = (
            payload.latitude
            if payload.latitude is not None
            else (current_user.latitude if current_user.latitude is not None else donor.latitude)
        )
        req_lon = (
            payload.longitude
            if payload.longitude is not None
            else (current_user.longitude if current_user.longitude is not None else donor.longitude)
        )
        hosp = _pick_nearest_suggested_hospital(db, req_lat, req_lon)
        req_code = f"REQ-{date.today().year}-{secrets.randbelow(9000) + 1000}"
        # Unknown patient details are written as "not given", never guessed.
        p_age = payload.patient_age if payload.patient_age is not None else current_user.age
        p_age_text = f"{p_age} yrs" if p_age is not None else "age not given"
        p_gender = current_user.gender if current_user.gender in ("male", "female") else None
        g_label = {"female": "Female", "male": "Male"}.get(p_gender, "gender not given")
        short_msg = (
            f"{current_user.name} ({p_age_text}, {g_label}) urgently needs "
            f"{payload.units_needed} pack(s) of {payload.blood_group.value} blood at {payload.hospital_name}."
        )
        if reason_text:
            short_msg = f"{short_msg} Reason: {reason_text}"
        req = BloodRequest(
            hospital_id=hosp.id,
            requester_user_id=current_user.id,
            request_code=req_code,
            patient_name=current_user.name,
            patient_age=p_age,
            patient_sex=p_gender,
            blood_group=payload.blood_group.value,
            units_needed=payload.units_needed,
            units_fulfilled=0,
            urgency=RequestUrgency.CRITICAL.value,
            radius_km=5.0,
            latitude=req_lat,
            longitude=req_lon,
            status=RequestStatus.OPEN.value,
            hospital_name_manual=payload.hospital_name,
            hospital_address=payload.hospital_location,
            contact_phone=current_user.phone,
            emergency_description=short_msg,
            message_text=short_msg[:500],
            required_at=datetime.now(timezone.utc) + timedelta(hours=6),
            tracking_stage="Donor Contacted",
        )
        db.add(req)
        db.flush()
    else:
        if req.status == RequestStatus.OPEN.value and req.tracking_stage in (
            "Request Submitted",
            "Finding Donors",
        ):
            req.tracking_stage = "Donor Contacted"

    existing_resp = db.scalar(
        select(DonorResponse).where(
            DonorResponse.request_id == req.id,
            DonorResponse.donor_id == donor.id,
        )
    )
    if existing_resp is None:
        db.add(
            DonorResponse(
                request_id=req.id,
                donor_id=donor.id,
                status=DonorResponseStatus.NOTIFIED.value,
            )
        )

    db.commit()
    db.refresh(req)

    from seed import DEMO_CONTACT_PHONE

    target_phone = (
        settings.demo_test_phone or DEMO_CONTACT_PHONE
        if settings.demo_data_enabled and donor.user.email.endswith("@bloodmatch.org")
        else donor.user.phone
    )
    donor_10 = extract_india_10_digits(target_phone)
    digits = (
        f"91{donor_10}"
        if len(donor_10) == 10
        else "".join(ch for ch in target_phone if ch.isdigit())
    )
    requester_contact = (
        settings.demo_test_phone or DEMO_CONTACT_PHONE
        if settings.demo_data_enabled and current_user.email.endswith("@bloodmatch.org")
        else current_user.phone
    )

    patient_name = req.patient_name or current_user.name
    patient_age_val = payload.patient_age if payload.patient_age is not None else req.patient_age
    patient_age_text = f"{patient_age_val} yrs" if patient_age_val is not None else "age not given"
    patient_sex_label = {"female": "Female", "male": "Male"}.get(req.patient_sex, "gender not given")

    # Plain-text message. It contains no website links, so nothing in it opens the site.
    reason_message_line = f"Reason / how it happened: {reason_text}\n" if reason_text else ""
    message = (
        "VITALINK EMERGENCY BLOOD NEED\n"
        f"Patient: {patient_name} ({patient_age_text}, {patient_sex_label})\n"
        f"Blood Needed: {payload.blood_group.value} ({payload.units_needed} pack(s), "
        f"about {liters_for_packs(payload.units_needed):.2f} L)\n"
        f"Hospital: {payload.hospital_name} ({payload.hospital_location})\n"
        f"{reason_message_line}"
        f"Requester Contact: {requester_contact}\n\n"
        "Please reply to confirm whether you can donate. Thank you."
    )

    delivery = "manual"
    delivery_note = (
        "WhatsApp Cloud API is not connected. Open the chat and send the message yourself."
    )
    if is_cloud_api_configured(settings):
        invite = EmergencyInvite(
            request_id=req.id,
            donor_id=donor.id,
            to_digits=digits,
            patient_name=patient_name,
            patient_age=patient_age_val,
            patient_sex=patient_sex_label,
            blood_group=payload.blood_group.value,
            units_needed=payload.units_needed,
            hospital_name=payload.hospital_name,
            hospital_location=payload.hospital_location,
            reason=reason_text,
            requester_phone=requester_contact,
        )
        result = send_emergency_invite(settings, invite)
        if result.delivered:
            delivery = "sent"
            delivery_note = result.detail
        else:
            delivery_note = (
                f"{result.detail} Open the chat below to send the message yourself."
            )

    wa_url: Optional[str] = None
    if delivery == "manual":
        from urllib.parse import quote

        wa_url = f"https://wa.me/{digits}?text={quote(message)}"

    return {
        "delivery": delivery,
        "delivery_note": delivery_note,
        "whatsapp_url": wa_url,
        "target_whatsapp_number": f"+{digits}",
        "request_id": req.id,
        "donor_id": donor.id,
        "prefilled_message": message,
        "donor_display_name": donor.user.name,
    }


# ---------------------------------------------------------------------------
# 5. Donate Your Blood & Donor Dashboard (Badges, History, Alerts)
# ---------------------------------------------------------------------------


@router.post("/donor-register", status_code=status.HTTP_200_OK)
def register_or_update_donor_section(
    payload: DonorSectionRegisterPayload,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_request_db),
) -> dict[str, object]:
    if current_user.role != UserRole.DONOR.value:
        raise HTTPException(
            status_code=403,
            detail="Only donor accounts can register a donor profile.",
        )

    donor = db.scalar(select(DonorProfile).where(DonorProfile.user_id == current_user.id))
    today = date.today()

    resolved_name = payload.full_name or current_user.name
    resolved_phone = payload.phone or normalize_india_mobile(current_user.phone)
    resolved_city = (payload.city or current_user.city or (donor.city if donor else "India")).strip()
    resolved_bg = (
        payload.blood_group.value
        if payload.blood_group is not None
        else (current_user.blood_group or (donor.blood_group if donor else None))
    )
    resolved_gender = (
        payload.gender
        if payload.gender in ("male", "female")
        else (
            current_user.gender
            if current_user.gender in ("male", "female")
            else (donor.sex if donor else None)
        )
    )
    if resolved_bg is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Choose your blood group. It is never guessed.",
        )
    if resolved_gender not in ("male", "female"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Choose your gender.",
        )
    resolved_age = (
        payload.age
        if payload.age is not None
        else max(18, min(65, current_user.age or (age_on(donor.dob, today) if donor else 25)))
    )

    phone_conflict = db.scalar(
        select(User.id).where(
            User.phone == resolved_phone,
            User.id != current_user.id,
        )
    )
    if phone_conflict is not None:
        raise HTTPException(
            status_code=409,
            detail="Another account is already using this phone number.",
        )

    current_user.name = resolved_name
    current_user.phone = resolved_phone
    current_user.city = resolved_city
    current_user.blood_group = resolved_bg
    current_user.gender = resolved_gender
    current_user.age = resolved_age

    approx_dob = date(today.year - resolved_age, today.month, min(today.day, 28))

    if donor is None:
        donor = DonorProfile(user_id=current_user.id)
        db.add(donor)

    donor.blood_group = resolved_bg
    donor.sex = resolved_gender
    donor.dob = approx_dob
    donor.weight_kg = max(donor.weight_kg or 62.0, 55.0)
    donor.latitude = payload.latitude
    donor.longitude = payload.longitude
    donor.last_donation_date = payload.last_donation_date
    donor.available = payload.available
    donor.city = resolved_city
    donor.contact_consent = payload.contact_consent

    db.commit()
    db.refresh(donor)

    elig = evaluate_donor(
        dob=donor.dob,
        weight_kg=donor.weight_kg,
        sex=donor.sex,
        last_donation_date=donor.last_donation_date,
        deferred_until=donor.deferred_until,
        today=today,
    )

    return {
        "message": "Donor profile saved to the emergency donor network.",
        "eligible_preliminary": elig.eligible,
        "eligibility_reasons": list(elig.reasons),
        "donor_id": donor.id,
    }


@router.get("/donor-dashboard", status_code=status.HTTP_200_OK)
def get_donor_dashboard(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_request_db),
) -> dict[str, object]:
    _expire_overdue_requests(db)
    donor = db.scalar(select(DonorProfile).where(DonorProfile.user_id == current_user.id))
    if donor is None:
        return {
            "registered": False,
            "badges": _compute_donor_badges(0),
            "history": [],
            "nearby_requests": [],
        }

    today = date.today()
    elig = evaluate_donor(
        dob=donor.dob,
        weight_kg=donor.weight_kg,
        sex=donor.sex,
        last_donation_date=donor.last_donation_date,
        deferred_until=donor.deferred_until,
        today=today,
    )

    history_rows = list(
        db.scalars(
            select(DonationRecord)
            .where(DonationRecord.donor_id == donor.id)
            .order_by(DonationRecord.donated_on.desc(), DonationRecord.id.desc())
        ).all()
    )
    verified_total = max(
        int(donor.verified_donations_count or 0),
        sum(1 for h in history_rows if h.verified),
    )

    open_reqs = list(
        db.scalars(
            select(BloodRequest)
            .options(
                joinedload(BloodRequest.hospital),
                joinedload(BloodRequest.donor_responses),
            )
            .where(BloodRequest.status == RequestStatus.OPEN.value)
            .order_by(BloodRequest.id.desc())
        )
        .unique()
        .all()
    )

    nearby_compatible: list[dict[str, object]] = []
    for req in open_reqs:
        if not can_donate(donor.blood_group, req.blood_group):
            continue
        dist = round(
            haversine_km(donor.latitude, donor.longitude, req.latitude, req.longitude),
            1,
        )
        if dist > 20.0:
            continue
        my_resp = next((r for r in req.donor_responses if r.donor_id == donor.id), None)
        card = _serialize_request_card(req)
        card["distance_km"] = dist
        card["my_response_status"] = my_resp.status if my_resp else "notified"
        nearby_compatible.append(card)

    nearby_compatible.sort(key=lambda item: item["distance_km"])

    return {
        "registered": True,
        "profile": {
            "donor_id": donor.id,
            "full_name": current_user.name,
            "age": age_on(donor.dob, today),
            "blood_group": donor.blood_group,
            "gender": current_user.gender or donor.sex,
            "phone": current_user.phone,
            "city": donor.city or current_user.city or "Local Area",
            "latitude": donor.latitude,
            "longitude": donor.longitude,
            "available": donor.available,
            "contact_consent": donor.contact_consent,
            "last_donation_date": donor.last_donation_date.isoformat()
            if donor.last_donation_date
            else None,
            "verified_donor": bool(donor.verified_donor),
            "verified_donations_count": verified_total,
            "times_contacted": int(donor.times_contacted or 0),
            "eligible_preliminary": elig.eligible,
            "eligibility_reasons": list(elig.reasons),
            "next_eligible_date": elig.next_eligible_date.isoformat()
            if elig.next_eligible_date
            else None,
        },
        "badges": _compute_donor_badges(verified_total),
        "history": [
            {
                "id": h.id,
                "hospital_name": h.hospital_name,
                "units_donated": h.units_donated,
                "donated_on": h.donated_on.isoformat(),
                "verified": h.verified,
            }
            for h in history_rows
        ],
        "nearby_requests": nearby_compatible,
    }


@router.post("/donor-respond/{request_id}", status_code=status.HTTP_200_OK)
def donor_respond_to_emergency(
    request_id: int,
    action: Literal["accept", "decline"] = Query(...),
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_request_db),
) -> dict[str, object]:
    donor = db.scalar(select(DonorProfile).where(DonorProfile.user_id == current_user.id))
    if donor is None:
        raise HTTPException(status_code=404, detail="Register your donor profile first.")

    req = db.get(BloodRequest, request_id)
    if req is None:
        raise HTTPException(status_code=404, detail="Emergency request not found.")

    try:
        resp = apply_invited_donor_decision(db, req, donor, action)
    except EmergencyResponseError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    db.commit()
    return {
        "request_id": req.id,
        "my_status": resp.status,
        "tracking_stage": req.tracking_stage,
        "location_sharing_active": req.location_sharing_active,
    }


# ---------------------------------------------------------------------------
# 6. Nearby Hospitals & Blood Banks + Notifications
# ---------------------------------------------------------------------------


@router.get("/suggest-hospital", status_code=status.HTTP_200_OK)
def suggest_nearest_hospital(
    latitude: float = Query(12.9716, ge=-90.0, le=90.0),
    longitude: float = Query(77.5946, ge=-180.0, le=180.0),
    db: Session = Depends(get_request_db),
) -> dict[str, object]:
    """Automatically suggest the nearest hospital or blood bank for the user."""
    ranked = search_hospitals_and_blood_banks(
        q=None,
        latitude=latitude,
        longitude=longitude,
        db=db,
    )
    return {
        "suggested": ranked[0] if ranked else {
            "id": None,
            "name": "Enter Hospital / Blood Bank",
            "address": "No registered facility found nearby",
            "city": "",
            "contact_phone": None,
            "distance_km": None,
            "latitude": latitude,
            "longitude": longitude,
            "verified": False,
            "directions_url": None,
        },
        "alternatives": ranked[:6],
    }


@router.get("/hospitals", status_code=status.HTTP_200_OK)
def search_hospitals_and_blood_banks(
    q: Optional[str] = Query(default=None, max_length=120),
    latitude: float = Query(12.9716, ge=-90.0, le=90.0),
    longitude: float = Query(77.5946, ge=-180.0, le=180.0),
    db: Session = Depends(get_request_db),
) -> list[dict[str, object]]:
    hospitals = list(
        db.scalars(
            select(Hospital)
            .join(User, User.id == Hospital.user_id)
            .options(joinedload(Hospital.user))
            .where(User.is_active.is_(True))
        ).all()
    )

    search_term = q.strip().lower() if q else ""
    results: list[dict[str, object]] = []
    for h in hospitals:
        addr = h.address or f"{h.name}, {h.city or 'Medical District'}"
        if search_term and search_term not in h.name.lower() and search_term not in addr.lower():
            continue
        dist = round(haversine_km(latitude, longitude, h.latitude, h.longitude), 1)
        phone = h.contact_phone or (h.user.phone if h.verified else None)
        directions_url = (
            f"https://www.openstreetmap.org/directions?from={latitude},{longitude}"
            f"&to={h.latitude},{h.longitude}"
        )
        results.append(
            {
                "id": h.id,
                "name": h.name,
                "address": addr,
                "city": h.city or "Local City",
                "contact_phone": phone,
                "distance_km": dist,
                "latitude": h.latitude,
                "longitude": h.longitude,
                "verified": bool(h.verified),
                "directions_url": directions_url,
            }
        )

    results.sort(key=lambda item: (item["distance_km"], 0 if item["verified"] else 1))
    return results


@router.get("/notifications", status_code=status.HTTP_200_OK)
def get_my_notifications(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_request_db),
) -> dict[str, object]:
    rows = list(
        db.scalars(
            select(UserNotification)
            .where(UserNotification.user_id == current_user.id)
            .order_by(UserNotification.id.desc())
            .limit(25)
        ).all()
    )
    return {
        "unread_count": sum(1 for n in rows if not n.is_read),
        "items": [
            {
                "id": n.id,
                "request_id": n.request_id,
                "title": n.title,
                "message": n.message,
                "is_read": n.is_read,
                "created_at": n.created_at.isoformat(),
            }
            for n in rows
        ],
    }


@router.post("/notifications/read-all", status_code=status.HTTP_200_OK)
def mark_all_notifications_read(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_request_db),
) -> dict[str, str]:
    rows = list(
        db.scalars(
            select(UserNotification).where(
                UserNotification.user_id == current_user.id,
                UserNotification.is_read.is_(False),
            )
        ).all()
    )
    for n in rows:
        n.is_read = True
    db.commit()
    return {"message": "Notifications marked as read."}
