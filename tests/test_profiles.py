"""Step 3 tests: donor and hospital profile management, authorization, and isolation.

All tests use the isolated temporary database from conftest.py, never the development
database under data/.
"""

from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient
from jose import jwt
import pytest
from sqlalchemy import select

from app.config import Settings
from app.main import create_app
from app.models import DonorProfile, Hospital, User
from app.services.auth_service import create_admin_user

PASSWORD = "SafeProfile#Pass2026"
SECRET = "profile-test-signing-secret-key-minimum-32-chars"

TODAY_ISO = date.today().isoformat()
FUTURE_ISO = (date.today() + timedelta(days=1)).isoformat()
FAR_FUTURE_ISO = (date.today() + timedelta(days=400)).isoformat()
PAST_ISO = (date.today() - timedelta(days=1)).isoformat()

DONOR_KEYS = {
    "id",
    "blood_group",
    "sex",
    "dob",
    "weight_kg",
    "latitude",
    "longitude",
    "last_donation_date",
    "deferred_until",
    "available",
    "created_at",
    "updated_at",
}
HOSPITAL_KEYS = {"id", "name", "latitude", "longitude", "verified", "created_at"}


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------


@pytest.fixture()
def profile_settings(temp_db_path: Path) -> Settings:
    return Settings(
        app_env="testing",
        database_path=temp_db_path,
        secret_key=SECRET,
        jwt_algorithm="HS256",
        access_token_expire_minutes=30,
        login_rate_limit_attempts=500,
        login_rate_limit_window_seconds=60,
    )


@pytest.fixture()
def app(profile_settings: Settings):
    return create_app(profile_settings)


@pytest.fixture()
def client(app):
    with TestClient(app) as test_client:
        yield test_client


def _register_and_login(client: TestClient, *, name: str, email: str, phone: str, role: str):
    res = client.post(
        "/auth/register",
        json={
            "name": name,
            "email": email,
            "phone": phone,
            "password": PASSWORD,
            "confirm_password": PASSWORD,
            "role": role,
        },
    )
    assert res.status_code == 201, res.text
    user_id = res.json()["id"]

    login = client.post("/auth/login", json={"email": email, "password": PASSWORD})
    assert login.status_code == 200, login.text
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    return user_id, headers


def make_donor(client: TestClient, *, email: str, phone: str, name: str = "Donor Account"):
    return _register_and_login(client, name=name, email=email, phone=phone, role="donor")


def make_hospital(client: TestClient, *, email: str, phone: str, name: str = "Hospital Account"):
    return _register_and_login(client, name=name, email=email, phone=phone, role="hospital")


def donor_payload(**overrides) -> dict:
    payload = {
        "blood_group": "O+",
        "sex": "male",
        "dob": "1995-05-15",
        "weight_kg": 68.5,
        "latitude": 12.9716,
        "longitude": 77.5946,
        "last_donation_date": None,
        "deferred_until": None,
        "available": True,
    }
    payload.update(overrides)
    return payload


def hospital_payload(**overrides) -> dict:
    payload = {
        "name": "City General Hospital",
        "latitude": 12.9716,
        "longitude": 77.5946,
    }
    payload.update(overrides)
    return payload


# ---------------------------------------------------------------------------
# Donor profile
# ---------------------------------------------------------------------------


def test_donor_creates_and_reads_own_profile(client: TestClient, app) -> None:
    user_id, headers = make_donor(client, email="donor1@example.com", phone="+919800000001")

    assert client.get("/donors/me", headers=headers).status_code == 404

    created = client.put("/donors/me", json=donor_payload(), headers=headers)
    assert created.status_code == 200, created.text
    body = created.json()
    assert set(body.keys()) == DONOR_KEYS
    assert body["blood_group"] == "O+"
    assert body["sex"] == "male"
    assert body["dob"] == "1995-05-15"
    assert body["weight_kg"] == 68.5
    assert body["latitude"] == 12.9716
    assert body["longitude"] == 77.5946
    assert body["last_donation_date"] is None
    assert body["deferred_until"] is None
    assert body["available"] is True
    assert body["created_at"].endswith(("Z", "+00:00"))

    fetched = client.get("/donors/me", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["id"] == body["id"]

    with app.state.session_factory() as session:
        rows = session.scalars(select(DonorProfile)).all()
        assert len(rows) == 1
        assert rows[0].user_id == user_id


def test_put_again_updates_the_same_profile(client: TestClient, app) -> None:
    _, headers = make_donor(client, email="donor2@example.com", phone="+919800000002")

    first = client.put("/donors/me", json=donor_payload(weight_kg=60.0), headers=headers)
    second = client.put(
        "/donors/me",
        json=donor_payload(weight_kg=72.0, available=False),
        headers=headers,
    )
    assert first.status_code == 200 and second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["weight_kg"] == 72.0
    assert second.json()["available"] is False

    with app.state.session_factory() as session:
        assert len(session.scalars(select(DonorProfile)).all()) == 1


INVALID_DONOR_PAYLOADS = [
    {"blood_group": "C+"},
    {"blood_group": "o+"},
    {"sex": "other"},
    {"dob": "2100-01-01"},
    {"dob": "1800-01-01"},
    {"weight_kg": 0},
    {"weight_kg": 5},
    {"weight_kg": 400},
    {"latitude": 91.0},
    {"latitude": -90.5},
    {"longitude": 181.0},
    {"longitude": -180.5},
    {"last_donation_date": FUTURE_ISO},
    {"last_donation_date": "1990-01-01"},
    {"deferred_until": PAST_ISO},
    {"deferred_until": FAR_FUTURE_ISO},
]


@pytest.mark.parametrize("overrides", INVALID_DONOR_PAYLOADS)
def test_invalid_donor_profile_values_are_rejected(
    client: TestClient,
    overrides: dict,
) -> None:
    _, headers = make_donor(client, email="donor3@example.com", phone="+919800000003")

    res = client.put("/donors/me", json=donor_payload(**overrides), headers=headers)
    assert res.status_code == 422, res.text
    assert client.get("/donors/me", headers=headers).status_code == 404


def test_ownership_and_account_fields_cannot_be_set_through_profile(
    client: TestClient,
    app,
) -> None:
    user_id, headers = make_donor(client, email="donor4@example.com", phone="+919800000004")

    for forbidden in (
        {"user_id": 999},
        {"role": "admin"},
        {"password_hash": "attacker-controlled"},
        {"verified": True},
        {"is_active": False},
    ):
        res = client.put("/donors/me", json=donor_payload(**forbidden), headers=headers)
        assert res.status_code == 422, (forbidden, res.text)

    assert client.get("/donors/me", headers=headers).status_code == 404
    with app.state.session_factory() as session:
        stored = session.get(User, user_id)
        assert stored is not None
        assert stored.role == "donor"
        assert stored.is_active is True
        assert stored.password_hash != "attacker-controlled"


def test_donor_cannot_change_another_donors_profile(client: TestClient, app) -> None:
    _, headers_a = make_donor(client, email="alpha@example.com", phone="+919800000005", name="Alpha Donor")
    _, headers_b = make_donor(client, email="beta@example.com", phone="+919800000006", name="Beta Donor")

    client.put("/donors/me", json=donor_payload(blood_group="A+"), headers=headers_a)
    client.put("/donors/me", json=donor_payload(blood_group="B-"), headers=headers_b)

    a_profile = client.get("/donors/me", headers=headers_a).json()
    b_profile = client.get("/donors/me", headers=headers_b).json()
    assert a_profile["blood_group"] == "A+"
    assert b_profile["blood_group"] == "B-"
    assert a_profile["id"] != b_profile["id"]

    # Injecting another user's ID through the query string is rejected by the existing guard
    spoof = client.get(f"/donors/me?user_id={b_profile['id']}", headers=headers_a)
    assert spoof.status_code == 403


def test_eligibility_for_a_fresh_donor_is_eligible(client: TestClient) -> None:
    _, headers = make_donor(client, email="fresh@example.com", phone="+919800000007")
    client.put("/donors/me", json=donor_payload(), headers=headers)

    res = client.get("/donors/me/eligibility", headers=headers)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["eligible"] is True
    assert body["reasons"] == []
    assert body["next_eligible_date"] is None
    assert body["checked_on"] == TODAY_ISO
    assert body["available"] is True
    assert "not medical clearance" in body["disclaimer"]


def test_eligibility_reports_reasons_for_an_ineligible_donor(client: TestClient) -> None:
    _, headers = make_donor(client, email="recent@example.com", phone="+919800000008")
    recent = (date.today() - timedelta(days=30)).isoformat()
    client.put(
        "/donors/me",
        json=donor_payload(weight_kg=45.0, last_donation_date=recent),
        headers=headers,
    )

    res = client.get("/donors/me/eligibility", headers=headers)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["eligible"] is False
    assert len(body["reasons"]) == 2
    assert any("Weight" in reason for reason in body["reasons"])
    assert any("Must wait 90 days" in reason for reason in body["reasons"])
    assert body["next_eligible_date"] == (date.today() + timedelta(days=60)).isoformat()


def test_eligibility_without_profile_returns_404(client: TestClient) -> None:
    _, headers = make_donor(client, email="noprofile@example.com", phone="+919800000009")
    assert client.get("/donors/me/eligibility", headers=headers).status_code == 404


def test_availability_can_be_enabled_and_disabled(client: TestClient) -> None:
    _, headers = make_donor(client, email="avail@example.com", phone="+919800000010")
    client.put("/donors/me", json=donor_payload(), headers=headers)

    off = client.patch("/donors/me/availability", json={"available": False}, headers=headers)
    assert off.status_code == 200, off.text
    assert off.json()["available"] is False
    assert client.get("/donors/me", headers=headers).json()["available"] is False

    on = client.patch("/donors/me/availability", json={"available": True}, headers=headers)
    assert on.status_code == 200
    assert on.json()["available"] is True


def test_availability_rejects_non_boolean_values(client: TestClient) -> None:
    _, headers = make_donor(client, email="badavail@example.com", phone="+919800000011")
    client.put("/donors/me", json=donor_payload(), headers=headers)

    res = client.patch("/donors/me/availability", json={"available": "maybe"}, headers=headers)
    assert res.status_code == 422


def test_availability_without_profile_returns_404(client: TestClient) -> None:
    _, headers = make_donor(client, email="noavail@example.com", phone="+919800000012")
    res = client.patch("/donors/me/availability", json={"available": False}, headers=headers)
    assert res.status_code == 404


# ---------------------------------------------------------------------------
# Hospital profile
# ---------------------------------------------------------------------------


def test_hospital_creates_and_reads_own_profile(client: TestClient) -> None:
    _, headers = make_hospital(client, email="hosp1@example.com", phone="+918022220001")

    assert client.get("/hospitals/me", headers=headers).status_code == 404

    created = client.put("/hospitals/me", json=hospital_payload(), headers=headers)
    assert created.status_code == 200, created.text
    body = created.json()
    assert set(body.keys()) == HOSPITAL_KEYS
    assert body["name"] == "City General Hospital"
    assert body["latitude"] == 12.9716
    assert body["longitude"] == 77.5946
    assert body["verified"] is False

    fetched = client.get("/hospitals/me", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["id"] == body["id"]


def test_hospital_update_keeps_verification_status_set_by_admin(
    client: TestClient,
    app,
) -> None:
    _, headers = make_hospital(client, email="hosp2@example.com", phone="+918022220002")
    client.put("/hospitals/me", json=hospital_payload(), headers=headers)

    # Administrators verify hospitals outside this API (future stage). Simulate that here.
    with app.state.session_factory() as session:
        hospital = session.scalar(select(Hospital))
        assert hospital is not None
        hospital.verified = True
        session.commit()

    updated = client.put(
        "/hospitals/me",
        json=hospital_payload(name="City General Hospital Annex"),
        headers=headers,
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["name"] == "City General Hospital Annex"
    assert updated.json()["verified"] is True


def test_hospital_cannot_set_verification_status(client: TestClient, app) -> None:
    _, headers = make_hospital(client, email="hosp3@example.com", phone="+918022220003")

    res = client.put("/hospitals/me", json=hospital_payload(verified=True), headers=headers)
    assert res.status_code == 422

    assert client.get("/hospitals/me", headers=headers).status_code == 404
    with app.state.session_factory() as session:
        assert session.scalar(select(Hospital)) is None


INVALID_HOSPITAL_PAYLOADS = [
    {"name": "   "},
    {"name": "x" * 201},
    {"name": "Bad\x00Name"},
    {"latitude": 95.0},
    {"latitude": -91.0},
    {"longitude": -200.0},
    {"longitude": 181.0},
]


@pytest.mark.parametrize("overrides", INVALID_HOSPITAL_PAYLOADS)
def test_invalid_hospital_values_are_rejected(client: TestClient, overrides: dict) -> None:
    _, headers = make_hospital(client, email="hosp4@example.com", phone="+918022220004")

    res = client.put("/hospitals/me", json=hospital_payload(**overrides), headers=headers)
    assert res.status_code == 422, res.text
    assert client.get("/hospitals/me", headers=headers).status_code == 404


def test_hospital_location_update(client: TestClient) -> None:
    _, headers = make_hospital(client, email="hosp5@example.com", phone="+918022220005")
    client.put("/hospitals/me", json=hospital_payload(), headers=headers)

    res = client.patch(
        "/hospitals/me/location",
        json={"latitude": 13.0, "longitude": 77.6},
        headers=headers,
    )
    assert res.status_code == 200, res.text
    assert res.json()["latitude"] == 13.0
    assert res.json()["longitude"] == 77.6
    assert res.json()["name"] == "City General Hospital"

    bad = client.patch(
        "/hospitals/me/location",
        json={"latitude": 100.0, "longitude": 77.6},
        headers=headers,
    )
    assert bad.status_code == 422


def test_location_update_without_profile_returns_404(client: TestClient) -> None:
    _, headers = make_hospital(client, email="hosp6@example.com", phone="+918022220006")
    res = client.patch(
        "/hospitals/me/location",
        json={"latitude": 13.0, "longitude": 77.6},
        headers=headers,
    )
    assert res.status_code == 404


def test_hospitals_cannot_access_each_others_profiles(client: TestClient, app) -> None:
    _, headers_a = make_hospital(
        client, email="hosp7a@example.com", phone="+918022220007", name="Hospital A"
    )
    _, headers_b = make_hospital(
        client, email="hosp7b@example.com", phone="+918022220008", name="Hospital B"
    )

    client.put("/hospitals/me", json=hospital_payload(name="Alpha Hospital"), headers=headers_a)

    # Hospital B has no profile yet and must not see Hospital A's profile
    assert client.get("/hospitals/me", headers=headers_b).status_code == 404

    client.put("/hospitals/me", json=hospital_payload(name="Beta Hospital"), headers=headers_b)
    assert client.get("/hospitals/me", headers=headers_a).json()["name"] == "Alpha Hospital"
    assert client.get("/hospitals/me", headers=headers_b).json()["name"] == "Beta Hospital"

    with app.state.session_factory() as session:
        assert len(session.scalars(select(Hospital)).all()) == 2


# ---------------------------------------------------------------------------
# Role-based access and authentication
# ---------------------------------------------------------------------------


def test_hospital_cannot_access_donor_endpoints(client: TestClient) -> None:
    _, headers = make_hospital(client, email="hosp8@example.com", phone="+918022220009")

    assert client.get("/donors/me", headers=headers).status_code == 403
    assert client.put("/donors/me", json=donor_payload(), headers=headers).status_code == 403
    assert client.get("/donors/me/eligibility", headers=headers).status_code == 403
    assert (
        client.patch("/donors/me/availability", json={"available": False}, headers=headers).status_code
        == 403
    )


def test_donor_cannot_access_hospital_endpoints(client: TestClient) -> None:
    _, headers = make_donor(client, email="donor9@example.com", phone="+919800000013")

    assert client.get("/hospitals/me", headers=headers).status_code == 403
    assert client.put("/hospitals/me", json=hospital_payload(), headers=headers).status_code == 403
    assert (
        client.patch(
            "/hospitals/me/location",
            json={"latitude": 13.0, "longitude": 77.6},
            headers=headers,
        ).status_code
        == 403
    )


def test_admin_cannot_access_donor_or_hospital_profile_endpoints(client: TestClient, app) -> None:
    with app.state.session_factory() as session:
        create_admin_user(
            session,
            name="Platform Admin",
            email="admin-profiles@example.com",
            phone="+919100000050",
            password=PASSWORD,
            confirm_password=PASSWORD,
        )
    login = client.post(
        "/auth/login",
        json={"email": "admin-profiles@example.com", "password": PASSWORD},
    )
    assert login.status_code == 200, login.text
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    assert client.get("/donors/me", headers=headers).status_code == 403
    assert client.get("/hospitals/me", headers=headers).status_code == 403


def test_profile_endpoints_require_authentication(client: TestClient) -> None:
    requests = [
        ("GET", "/donors/me", None),
        ("PUT", "/donors/me", donor_payload()),
        ("GET", "/donors/me/eligibility", None),
        ("PATCH", "/donors/me/availability", {"available": False}),
        ("GET", "/hospitals/me", None),
        ("PUT", "/hospitals/me", hospital_payload()),
        ("PATCH", "/hospitals/me/location", {"latitude": 13.0, "longitude": 77.6}),
    ]
    for method, path, body in requests:
        res = client.request(method, path, json=body)
        assert res.status_code == 401, (method, path, res.text)


def test_invalid_and_expired_tokens_are_rejected(client: TestClient) -> None:
    user_id, _ = make_donor(client, email="tokens@example.com", phone="+919800000014")

    assert (
        client.get("/donors/me", headers={"Authorization": "Bearer not-a-real-token"}).status_code
        == 401
    )

    past = datetime.now(timezone.utc) - timedelta(hours=2)
    expired_token = jwt.encode(
        {
            "sub": str(user_id),
            "iat": int(past.timestamp()),
            "exp": int((past + timedelta(minutes=30)).timestamp()),
            "jti": "expiredprofilejti01",
            "type": "access",
        },
        SECRET,
        algorithm="HS256",
    )
    res = client.get("/donors/me", headers={"Authorization": f"Bearer {expired_token}"})
    assert res.status_code == 401


def test_users_cannot_change_their_role_through_profile_apis(client: TestClient, app) -> None:
    donor_id, donor_headers = make_donor(client, email="roleguard@example.com", phone="+919800000015")
    hospital_id, hospital_headers = make_hospital(
        client, email="roleguard-h@example.com", phone="+918022220010"
    )

    assert (
        client.put("/donors/me", json=donor_payload(role="admin"), headers=donor_headers).status_code
        == 422
    )
    assert (
        client.put(
            "/hospitals/me",
            json=hospital_payload(role="admin"),
            headers=hospital_headers,
        ).status_code
        == 422
    )

    me = client.get("/auth/me", headers=donor_headers)
    assert me.json()["role"] == "donor"
    with app.state.session_factory() as session:
        assert session.get(User, donor_id).role == "donor"
        assert session.get(User, hospital_id).role == "hospital"


def test_existing_records_are_preserved_by_profile_operations(client: TestClient, app) -> None:
    with app.state.session_factory() as session:
        admin = create_admin_user(
            session,
            name="Existing Admin",
            email="existing-admin@example.com",
            phone="+919100000099",
            password=PASSWORD,
            confirm_password=PASSWORD,
        )
        admin_snapshot = (admin.id, admin.name, admin.email, admin.role, admin.password_hash)

    _, donor_headers = make_donor(client, email="keep-d@example.com", phone="+919800000016")
    _, hospital_headers = make_hospital(client, email="keep-h@example.com", phone="+918022220011")

    assert client.put("/donors/me", json=donor_payload(), headers=donor_headers).status_code == 200
    assert (
        client.put("/hospitals/me", json=hospital_payload(), headers=hospital_headers).status_code
        == 200
    )
    assert (
        client.patch(
            "/donors/me/availability",
            json={"available": False},
            headers=donor_headers,
        ).status_code
        == 200
    )

    with app.state.session_factory() as session:
        stored_admin = session.get(User, admin_snapshot[0])
        assert stored_admin is not None
        assert (
            stored_admin.id,
            stored_admin.name,
            stored_admin.email,
            stored_admin.role,
            stored_admin.password_hash,
        ) == admin_snapshot
        assert len(session.scalars(select(User)).all()) == 3
