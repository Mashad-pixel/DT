"""Pydantic v2 request and response schemas for Blood Donor Match."""

from datetime import date, datetime, timedelta, timezone
from enum import StrEnum
import re
import secrets
from typing import Literal, Optional

from email_validator import EmailNotValidError, validate_email
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models import (
    BiologicalSex,
    BloodGroup,
    DonorResponseStatus,
    RequestStatus,
    RequestUrgency,
    UserRole,
    SourcePreference,
    MAX_PLAN_SESSIONS,
)
from app.security.passwords import validate_password_strength
from app.timeutil import check_needed_by, check_plan_start

_PHONE_STRIP_RE = re.compile(r"[\s\-\(\)\.]")
_PHONE_VALID_RE = re.compile(r"^\+?[0-9]{7,15}$")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")


class PublicRegistrationRole(StrEnum):
    """Roles permitted for self-service public registration."""

    DONOR = "donor"
    HOSPITAL = "hospital"


def normalize_email_address(raw_email: str) -> str:
    """Validate and normalize an email address locally without DNS queries."""
    if not isinstance(raw_email, str):
        raise ValueError("Email address must be a string.")
    cleaned = raw_email.strip()
    if not cleaned or len(cleaned) > 255:
        raise ValueError("Email address must be between 1 and 255 characters.")
    try:
        validated = validate_email(cleaned, check_deliverability=False)
    except EmailNotValidError as exc:
        raise ValueError("Invalid email address format.") from exc
    return validated.normalized.lower()


def normalize_phone_number(raw_phone: str) -> str:
    """Validate and normalize a phone number into compact E.164-like digits."""
    if not isinstance(raw_phone, str):
        raise ValueError("Phone number must be a string.")
    compact = _PHONE_STRIP_RE.sub("", raw_phone.strip())
    if not _PHONE_VALID_RE.fullmatch(compact):
        raise ValueError(
            "Phone number must contain 7 to 15 digits (optional leading '+')."
        )
    return compact


def normalize_full_name(raw_name: str) -> str:
    """Validate and normalize a user's display name."""
    if not isinstance(raw_name, str):
        raise ValueError("Name must be a string.")
    if _CONTROL_CHAR_RE.search(raw_name):
        raise ValueError("Name contains invalid control characters.")
    collapsed = " ".join(raw_name.strip().split())
    if len(collapsed) < 2 or len(collapsed) > 150:
        raise ValueError("Name must be between 2 and 150 characters.")
    return collapsed


PROFILE_MIN_WEIGHT_KG = 20.0  # input sanity bounds; the 50 kg donation rule lives in services/eligibility.py
PROFILE_MAX_WEIGHT_KG = 300.0
PROFILE_MAX_AGE_YEARS = 120
MAX_DEFERRAL_DAYS_AHEAD = 365
MAX_HOSPITAL_NAME_LENGTH = 200


def normalize_hospital_name(raw_name: str) -> str:
    """Validate and normalize a hospital's display name."""
    if not isinstance(raw_name, str):
        raise ValueError("Hospital name must be a string.")
    if _CONTROL_CHAR_RE.search(raw_name):
        raise ValueError("Hospital name contains invalid control characters.")
    collapsed = " ".join(raw_name.strip().split())
    if not collapsed:
        raise ValueError("Hospital name cannot be empty.")
    if len(collapsed) > MAX_HOSPITAL_NAME_LENGTH:
        raise ValueError(
            f"Hospital name must not exceed {MAX_HOSPITAL_NAME_LENGTH} characters."
        )
    return collapsed


def ensure_utc_datetime(value: datetime) -> datetime:
    """Treat naive datetimes (as SQLite returns them) as UTC, and convert aware ones to UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


class HealthResponse(BaseModel):
    """Response model for the GET /health endpoint."""

    status: str
    app: str
    version: str
    environment: str
    database: str
    foreign_keys_enabled: bool


class RegisterRequest(BaseModel):
    """Incoming payload for POST /auth/register (donor and hospital accounts only)."""

    model_config = ConfigDict(extra="forbid")

    name: str
    email: str
    phone: str
    password: str
    confirm_password: str
    role: PublicRegistrationRole

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        return normalize_full_name(value)

    @field_validator("email")
    @classmethod
    def validate_email_field(cls, value: str) -> str:
        return normalize_email_address(value)

    @field_validator("phone")
    @classmethod
    def validate_phone_field(cls, value: str) -> str:
        return normalize_phone_number(value)

    @field_validator("role", mode="before")
    @classmethod
    def reject_public_admin_role(cls, value: object) -> object:
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized == UserRole.ADMIN.value:
                raise ValueError(
                    "Administrator accounts cannot be created through public registration."
                )
            return normalized
        return value

    @field_validator("password")
    @classmethod
    def check_password_strength(cls, value: str) -> str:
        validate_password_strength(value)
        return value

    @model_validator(mode="after")
    def verify_passwords_match(self) -> "RegisterRequest":
        if not secrets.compare_digest(self.password, self.confirm_password):
            raise ValueError("Password and confirmation password do not match.")
        return self


class LoginRequest(BaseModel):
    """Incoming payload for POST /auth/login."""

    model_config = ConfigDict(extra="forbid")

    email: str
    password: str = Field(min_length=1, max_length=1024)

    @field_validator("email")
    @classmethod
    def validate_login_email(cls, value: str) -> str:
        return normalize_email_address(value)


class LoginUserSummary(BaseModel):
    """Safe user summary embedded inside login token responses."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    email: str
    role: UserRole


class TokenResponse(BaseModel):
    """Response payload for POST /auth/login."""

    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: LoginUserSummary


class LogoutResponse(BaseModel):
    """Response payload for POST /auth/logout."""

    message: str


class UserRead(BaseModel):
    """Serialized representation of a User record (never includes password_hash)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    email: str
    phone: str
    role: UserRole
    is_active: bool
    created_at: datetime


class DonorProfileCreate(BaseModel):
    """Full donor profile for PUT /donors/me. Creates the profile or replaces it.

    Account and ownership fields (user_id, role, password, verification) are not accepted.
    Unknown fields are rejected with HTTP 422.
    """

    model_config = ConfigDict(extra="forbid")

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
    available: bool = True

    @field_validator("dob")
    @classmethod
    def validate_dob(cls, value: date) -> date:
        today = date.today()
        if value > today:
            raise ValueError("Date of birth cannot be in the future.")
        if value < date(today.year - PROFILE_MAX_AGE_YEARS, 1, 1):
            raise ValueError(
                f"Date of birth cannot be more than {PROFILE_MAX_AGE_YEARS} years ago."
            )
        return value

    @model_validator(mode="after")
    def validate_related_dates(self) -> "DonorProfileCreate":
        today = date.today()
        if self.last_donation_date is not None:
            if self.last_donation_date > today:
                raise ValueError("Last donation date cannot be in the future.")
            if self.last_donation_date < self.dob:
                raise ValueError("Last donation date cannot be before the date of birth.")
        if self.deferred_until is not None:
            if self.deferred_until < today:
                raise ValueError(
                    "Deferral end date cannot be in the past. Leave it empty if there is no deferral."
                )
            if self.deferred_until > today + timedelta(days=MAX_DEFERRAL_DAYS_AHEAD):
                raise ValueError(
                    f"Deferral end date cannot be more than {MAX_DEFERRAL_DAYS_AHEAD} days ahead."
                )
        return self


class DonorAvailabilityUpdate(BaseModel):
    """Body for PATCH /donors/me/availability."""

    model_config = ConfigDict(extra="forbid")

    available: bool


class DonorProfileResponse(BaseModel):
    """Donor profile returned to the authenticated donor. Contains no credentials."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    blood_group: BloodGroup
    sex: BiologicalSex
    dob: date
    weight_kg: float
    latitude: float
    longitude: float
    last_donation_date: Optional[date] = None
    deferred_until: Optional[date] = None
    available: bool
    created_at: datetime
    updated_at: datetime

    @field_validator("created_at", "updated_at")
    @classmethod
    def normalize_timestamps(cls, value: datetime) -> datetime:
        return ensure_utc_datetime(value)


class DonorEligibilityResponse(BaseModel):
    """Preliminary eligibility result. This is not medical clearance."""

    eligible: bool
    checked_on: date
    available: bool
    reasons: list[str]
    next_eligible_date: Optional[date] = None
    disclaimer: str


class HospitalProfileCreate(BaseModel):
    """Hospital profile for PUT /hospitals/me. Creates the profile or updates its details.

    Verification status is not accepted here and is controlled by administrators.
    """

    model_config = ConfigDict(extra="forbid")

    name: str
    latitude: float = Field(ge=-90.0, le=90.0, allow_inf_nan=False)
    longitude: float = Field(ge=-180.0, le=180.0, allow_inf_nan=False)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        return normalize_hospital_name(value)


class HospitalLocationUpdate(BaseModel):
    """Body for PATCH /hospitals/me/location."""

    model_config = ConfigDict(extra="forbid")

    latitude: float = Field(ge=-90.0, le=90.0, allow_inf_nan=False)
    longitude: float = Field(ge=-180.0, le=180.0, allow_inf_nan=False)


class HospitalProfileResponse(BaseModel):
    """Hospital profile returned to the logged-in hospital."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    latitude: float
    longitude: float
    verified: bool
    created_at: datetime

    @field_validator("created_at")
    @classmethod
    def normalize_created_at(cls, value: datetime) -> datetime:
        return ensure_utc_datetime(value)


class BloodRequestRead(BaseModel):
    """Serialized representation of a BloodRequest record."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    hospital_id: int
    blood_group: BloodGroup
    units_needed: int = Field(ge=1)
    units_fulfilled: int = Field(ge=0)
    urgency: RequestUrgency
    radius_km: float = Field(gt=0)
    latitude: float = Field(ge=-90.0, le=90.0)
    longitude: float = Field(ge=-180.0, le=180.0)
    status: RequestStatus
    created_at: datetime


class DonorResponseRead(BaseModel):
    """Serialized representation of a DonorResponse record."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    request_id: int
    donor_id: int
    status: DonorResponseStatus
    responded_at: Optional[datetime] = None


class DonorRespondAction(StrEnum):
    """Allowed donor actions on a matched urgent blood request."""

    ACCEPT = "accept"
    DECLINE = "decline"
    CANCEL = "cancel"


class BloodRequestCreate(BaseModel):
    """Payload for POST /requests."""

    model_config = ConfigDict(extra="forbid")

    blood_group: BloodGroup
    units_needed: int = Field(ge=1, le=50)
    urgency: RequestUrgency = RequestUrgency.HIGH
    radius_km: float = Field(default=10.0, gt=0.0, le=200.0, allow_inf_nan=False)
    latitude: Optional[float] = Field(
        default=None, ge=-90.0, le=90.0, allow_inf_nan=False
    )
    longitude: Optional[float] = Field(
        default=None, ge=-180.0, le=180.0, allow_inf_nan=False
    )

    source_preference: SourcePreference = SourcePreference.EITHER
    required_at: Optional[datetime] = None

    @field_validator("required_at")
    @classmethod
    def validate_needed_by(cls, value: Optional[datetime]) -> Optional[datetime]:
        return check_needed_by(value)

    @model_validator(mode="after")
    def validate_coordinate_pair(self) -> "BloodRequestCreate":
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError(
                "Both latitude and longitude must be provided together, or both omitted."
            )
        return self


class BloodRequestUpdate(BaseModel):
    """Payload for PATCH /requests/{id}."""

    model_config = ConfigDict(extra="forbid")

    units_fulfilled: Optional[int] = Field(default=None, ge=0, le=100)
    status: Optional[RequestStatus] = None


class BloodRequestSummary(BaseModel):
    """Hospital blood request with match and acceptance counts."""

    id: int
    hospital_id: int
    hospital_name: str
    blood_group: BloodGroup
    units_needed: int
    units_fulfilled: int
    urgency: RequestUrgency
    radius_km: float
    effective_radius_km: float
    radius_expanded: bool = False
    latitude: float
    longitude: float
    status: RequestStatus
    matched_count: int = 0
    accepted_count: int = 0
    created_at: datetime
    tracking_stage: str = "Request Submitted"
    source_preference: str = "either"
    required_at: Optional[datetime] = None
    proof_status: str = "none"
    plan_id: Optional[int] = None
    plan_session_number: Optional[int] = None

    @field_validator("created_at")
    @classmethod
    def normalize_created_ts(cls, value: datetime) -> datetime:
        return ensure_utc_datetime(value)


class MatchedDonorItem(BaseModel):
    """Privacy-preserving matched donor item shown to the requesting hospital."""

    response_id: int
    donor_id: int
    blood_group: BloodGroup
    distance_km: float
    status: DonorResponseStatus
    responded_at: Optional[datetime] = None
    latitude: float
    longitude: float
    location_precision: Literal["exact", "approximate"]
    donor_name: Optional[str] = None
    donor_phone: Optional[str] = None


class RequestMatchesResponse(BaseModel):
    """Response for GET /requests/{id}/matches."""

    request: BloodRequestSummary
    matches: list[MatchedDonorItem]


class DonorInboxItem(BaseModel):
    """Matched urgent blood request displayed in a donor's inbox."""

    response_id: int
    request_id: int
    hospital_name: str
    blood_group_needed: BloodGroup
    units_needed: int
    units_fulfilled: int
    urgency: RequestUrgency
    request_status: RequestStatus
    distance_km: float
    hospital_latitude: float
    hospital_longitude: float
    my_status: DonorResponseStatus
    created_at: datetime
    responded_at: Optional[datetime] = None

    @field_validator("created_at")
    @classmethod
    def normalize_inbox_created_at(cls, value: datetime) -> datetime:
        return ensure_utc_datetime(value)


class DonorRespondRequest(BaseModel):
    """Payload for POST /requests/{id}/respond."""

    model_config = ConfigDict(extra="forbid")

    action: DonorRespondAction


class DonorRespondResult(BaseModel):
    """Result after a donor accepts, declines, or cancels a matched request."""

    request_id: int
    my_status: DonorResponseStatus
    request_status: RequestStatus
    units_needed: int
    units_fulfilled: int
    responded_at: datetime



# ---------------------------------------------------------------------------
# Recurring need plans and proof-of-need review
# ---------------------------------------------------------------------------

SESSION_TIME_PATTERN = r"^([01]\d|2[0-3]):[0-5]\d$"


class RecurringPlanCreate(BaseModel):
    """Hospital's standing need: units every N days, for a set number of sessions or until an end date."""

    model_config = ConfigDict(extra="forbid")

    patient_name: Optional[str] = Field(default=None, max_length=150)
    blood_group: BloodGroup
    units_per_session: int = Field(ge=1, le=50)
    frequency_days: int = Field(ge=1, le=365)
    total_sessions: Optional[int] = Field(default=None, ge=1, le=MAX_PLAN_SESSIONS)
    end_date: Optional[date] = None
    start_date: date
    session_time: str = Field(default="09:00", pattern=SESSION_TIME_PATTERN)

    @field_validator("start_date")
    @classmethod
    def validate_start(cls, value: date) -> date:
        return check_plan_start(value)

    source_preference: SourcePreference = SourcePreference.EITHER
    urgency: RequestUrgency = RequestUrgency.HIGH
    radius_km: float = Field(default=10.0, gt=0.0, le=200.0, allow_inf_nan=False)
    latitude: Optional[float] = Field(default=None, ge=-90.0, le=90.0, allow_inf_nan=False)
    longitude: Optional[float] = Field(default=None, ge=-180.0, le=180.0, allow_inf_nan=False)
    contact_phone: Optional[str] = Field(default=None, max_length=30)
    notes: Optional[str] = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def validate_duration(self) -> "RecurringPlanCreate":
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Both latitude and longitude must be provided together, or both omitted.")
        if self.total_sessions is None and self.end_date is None:
            raise ValueError("Give either a number of sessions or an end date.")
        if self.end_date is not None and self.end_date < self.start_date:
            raise ValueError("End date cannot be before the start date.")
        return self


class RecurringPlanUpdate(BaseModel):
    """Pause, resume or cancel a recurring plan."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["active", "paused", "cancelled"]


class ProofReviewRequest(BaseModel):
    """Administrator decision on a hospital's proof of need."""

    model_config = ConfigDict(extra="forbid")

    decision: Literal["verify", "reject"]
    note: Optional[str] = Field(default=None, max_length=300)

    @model_validator(mode="after")
    def reject_needs_reason(self) -> "ProofReviewRequest":
        if self.decision == "reject" and not (self.note and self.note.strip()):
            raise ValueError("Give a reason when rejecting proof of need.")
        return self
