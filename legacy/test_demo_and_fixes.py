"""Regression coverage for demo data switching and the hardening fixes in this revision."""

from pathlib import Path

import pytest

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.database import build_session_factory, build_sqlite_engine
from app.main import create_app
from app.models import BloodRequest, DonorProfile, DonorResponse, DonorResponseStatus
from app.services.emergency_response import EmergencyResponseError, apply_invited_donor_decision

SECRET = "test-only-demo-and-fixes-secret-key-with-32-bytes-or-more"
DEMO_PW = "DemoUser#2026"


def _settings(tmp_path: Path, name: str, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "app_env": "testing",
        "database_path": tmp_path / name / "data" / "app.db",
        "secret_key": SECRET,
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def _login(client: TestClient, email: str, password: str = DEMO_PW) -> dict[str, str]:
    res = client.post("/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


# ---------------------------------------------------------------------------
# Demo data switch
# ---------------------------------------------------------------------------


def test_demo_status_reports_accounts_when_enabled_and_hides_them_when_disabled(tmp_path: Path) -> None:
    with TestClient(create_app(_settings(tmp_path, "on"))) as client:
        status = client.get("/demo/status").json()
        assert status["enabled"] is True
        assert {a["role"] for a in status["accounts"]} == {"hospital", "donor", "admin"}
        assert status["quick_generator"] is True

    with TestClient(create_app(_settings(tmp_path, "off", enable_demo_data=False))) as client:
        status = client.get("/demo/status").json()
        assert status == {"enabled": False, "quick_generator": False, "accounts": []}
        assert client.post("/api/hub/generate-demo", json={"mode": "ensure"}).status_code == 404


def test_production_is_demo_free_by_default_and_on_when_explicitly_enabled(tmp_path: Path) -> None:
    prod_off = _settings(tmp_path, "prod-default", app_env="production")
    assert prod_off.demo_data_enabled is False

    prod_on = _settings(tmp_path, "prod-on", app_env="production", enable_demo_data=True)
    assert prod_on.demo_data_enabled is True
    with TestClient(create_app(prod_on)) as client:
        # Seeded at startup, so the demo sign-in works on a fresh production database.
        _login(client, "hospital@bloodmatch.org")
        assert client.get("/demo/status").json()["enabled"] is True


def test_development_seeds_demo_data_at_startup_before_any_request(tmp_path: Path) -> None:
    settings = _settings(tmp_path, "dev-seed", app_env="development")
    with TestClient(create_app(settings)) as client:
        overview = client.get("/api/hub/overview").json()
        assert overview["stats"]["total_donors"] == 36
        assert overview["stats"]["open_requests"] == 6
        _login(client, "donor@bloodmatch.org")


def test_demo_seeding_still_runs_when_a_real_account_already_exists(tmp_path: Path) -> None:
    """Old behaviour seeded only when there were zero users, so one real signup blocked the demo."""
    # A testing-mode server creates the database without seeding, the way an older install would.
    with TestClient(create_app(_settings(tmp_path, "dev-existing", app_env="testing"))) as client:
        client.post("/auth/register", json={
            "name": "Real Person", "email": "real.person@example.com", "phone": "+919811122233",
            "password": "Strong#Pass2026", "confirm_password": "Strong#Pass2026", "role": "donor",
        })
    # Starting in development on that same database must still add the demo data.
    with TestClient(create_app(_settings(tmp_path, "dev-existing", app_env="development"))) as client:
        assert client.get("/api/hub/overview").json()["stats"]["total_donors"] == 36


# ---------------------------------------------------------------------------
# Public website hardening
# ---------------------------------------------------------------------------


def _ask_blood(client: TestClient, name: str, lat: float, lon: float) -> int:
    res = client.post(
        "/api/hub/ask-blood",
        json={
            "requester_name": name,
            "contact_phone": "+919811100001",
            "blood_group": "A+",
            "units_needed": 1,
            "urgency": "critical",
            "radius_km": 5,
            "latitude": lat,
            "longitude": lon,
        },
    )
    assert res.status_code == 201, res.text
    return int(res.json()["id"])


def test_public_request_never_moves_an_existing_hospital(tmp_path: Path) -> None:
    with TestClient(create_app(_settings(tmp_path, "move"))) as client:
        _ask_blood(client, "Lakeside Care Hospital", 12.9100, 77.6100)
        hospital = next(h for h in client.get("/api/platform/hospitals").json() if h["name"] == "Lakeside Care Hospital")
        original = (hospital["latitude"], hospital["longitude"])

        # A visitor types the same hospital name from somewhere else.
        second = _ask_blood(client, "Lakeside Care Hospital", 13.5, 78.5)
        assert second > 0
        hospital = next(h for h in client.get("/api/platform/hospitals").json() if h["name"] == "Lakeside Care Hospital")
        assert (hospital["latitude"], hospital["longitude"]) == original


def test_public_requesters_are_never_listed_as_verified(tmp_path: Path) -> None:
    with TestClient(create_app(_settings(tmp_path, "verify", app_env="development"))) as client:
        _ask_blood(client, "Walk In Visitor Hospital", 12.97, 77.59)
        listing = {h["name"]: h for h in client.get("/api/platform/hospitals").json()}
        assert listing["Walk In Visitor Hospital"]["verified"] is False


def test_bank_search_and_issues_are_open_to_signed_in_users_in_production(tmp_path: Path) -> None:
    settings = _settings(tmp_path, "prod-guard", app_env="production", enable_demo_data=True)
    with TestClient(create_app(settings)) as client:
        donor = _login(client, "donor@bloodmatch.org")
        assert client.get("/api/hub/search-banks?latitude=12.97&longitude=77.59", headers=donor).status_code == 200
        assert client.get("/api/hub/issues", headers=donor).status_code == 200
        # Donor directories with names and phone numbers stay administrator-only.
        assert client.get("/api/hub/overview", headers=donor).status_code == 403
        assert client.get("/api/hub/search-banks?latitude=12.97&longitude=77.59").status_code == 401


def test_website_phone_numbers_are_stored_in_the_same_form_as_app_signup(tmp_path: Path) -> None:
    body = {
        "name": "Canonical Phone", "phone": "98111 22334", "blood_group": "O+", "sex": "female",
        "dob": "1995-05-05", "weight_kg": 60, "latitude": 12.97, "longitude": 77.59,
    }
    with TestClient(create_app(_settings(tmp_path, "phone"))) as client:
        assert client.post("/api/hub/donate-register", json=body).status_code == 201
        body["name"] = "Second Try"
        body["phone"] = "+919811122334"
        assert client.post("/api/hub/donate-register", json=body).status_code == 409


def test_forgot_password_never_returns_a_token_in_production(tmp_path: Path) -> None:
    settings = _settings(tmp_path, "reset-prod", app_env="production")
    with TestClient(create_app(settings)) as client:
        registered = client.post("/auth/register", json={
            "name": "Prod Person", "email": "prod.person@example.com", "phone": "+919811144455",
            "password": "Strong#Pass2026", "confirm_password": "Strong#Pass2026", "role": "donor",
        })
        assert registered.status_code == 201, registered.text
        res = client.post("/api/platform/forgot-password", json={"email": "prod.person@example.com"})
        assert res.status_code == 200
        assert res.json()["reset_token"] is None


def test_forgot_password_still_returns_a_token_on_a_local_server(tmp_path: Path) -> None:
    with TestClient(create_app(_settings(tmp_path, "reset-local"))) as client:
        client.post("/demo/seed")
        res = client.post("/api/platform/forgot-password", json={"email": "donor@bloodmatch.org"})
        assert res.json()["reset_token"]


# ---------------------------------------------------------------------------
# Donor reviews and eligibility enforcement
# ---------------------------------------------------------------------------


def test_unrelated_signed_in_user_cannot_rewrite_a_donor_review(tmp_path: Path) -> None:
    with TestClient(create_app(_settings(tmp_path, "review"))) as client:
        client.post("/demo/seed")
        donor_row = client.get("/api/hub/overview").json()["donors"][0]
        donor_id = donor_row["id"]
        donor_hdr = _login(client, "donor@bloodmatch.org")
        payload = {"availability_rating": 1.0, "donor_nature": "Rude", "donor_review": "Rewritten by a stranger"}

        assert client.post(f"/api/platform/donors/{donor_id}/review", headers=donor_hdr, json=payload).status_code == 403


def test_hospital_that_posted_a_request_can_review_a_donor_who_responded(tmp_path: Path) -> None:
    with TestClient(create_app(_settings(tmp_path, "review-ok"))) as client:
        client.post("/demo/seed")
        hospital_hdr = _login(client, "hospital@bloodmatch.org")
        requests = client.get("/requests", headers=hospital_hdr).json()
        matches = client.get(f"/requests/{requests[0]['id']}/matches", headers=hospital_hdr).json()["matches"]
        donor_id = matches[0]["donor_id"]

        res = client.post(
            f"/api/platform/donors/{donor_id}/review",
            headers=hospital_hdr,
            json={"availability_rating": 4.5, "donor_nature": "Calm", "donor_review": "Arrived quickly and calm."},
        )
        assert res.status_code == 200, res.text


def test_whatsapp_contact_is_refused_for_a_deferred_donor(tmp_path: Path) -> None:
    with TestClient(create_app(_settings(tmp_path, "wa-defer"))) as client:
        client.post("/demo/seed")
        hospital_hdr = _login(client, "hospital@bloodmatch.org")
        deferred = next(d for d in client.get("/api/hub/overview").json()["donors"] if d["deferred_until"])
        res = client.post(
            "/api/platform/contact-whatsapp",
            headers=hospital_hdr,
            json={"donor_id": deferred["id"], "blood_group": deferred["blood_group"], "units_needed": 1},
        )
        assert res.status_code == 409
        assert "not eligible" in res.json()["detail"]


def test_emergency_accept_is_refused_for_a_donor_who_is_now_deferred(tmp_path: Path) -> None:
    settings = _settings(tmp_path, "accept-defer")
    with TestClient(create_app(settings)) as client:
        client.post("/demo/seed")
    session_factory = build_session_factory(build_sqlite_engine(settings.database_path))
    with session_factory() as db:
        req = db.scalar(select(BloodRequest).where(BloodRequest.blood_group == "O+").limit(1))
        assert req is not None
        donor = db.scalar(
            select(DonorProfile).where(DonorProfile.blood_group == "O+", DonorProfile.deferred_until.is_not(None))
        )
        assert donor is not None
        # Invite the deferred donor to the request, as if they were notified before the deferral.
        db.add(DonorResponse(request_id=req.id, donor_id=donor.id, status=DonorResponseStatus.NOTIFIED.value))
        db.commit()
        try:
            apply_invited_donor_decision(db, req, donor, "accept")
        except EmergencyResponseError as exc:
            assert exc.status_code == 409
            assert "not eligible" in exc.detail
        else:
            raise AssertionError("A deferred donor must not be able to accept.")


# ---------------------------------------------------------------------------
# WhatsApp test number
# ---------------------------------------------------------------------------


def test_demo_test_phone_is_normalised_and_invalid_values_are_rejected() -> None:
    from pydantic import ValidationError

    base = {"app_env": "testing", "secret_key": SECRET}
    assert Settings(**base, demo_test_phone="90000 00001").demo_test_phone == "+919000000001"
    assert Settings(**base, demo_test_phone="+91 9000000001").demo_test_phone == "+919000000001"
    assert Settings(**base, demo_test_phone="").demo_test_phone == ""
    with pytest.raises(ValidationError):
        Settings(**base, demo_test_phone="12345")


def test_test_phone_goes_to_the_demo_donor_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import seed

    test_phone = "+919000000001"
    monkeypatch.setattr(
        seed,
        "get_settings",
        lambda: Settings(app_env="testing", database_path=tmp_path / "unused.db", secret_key=SECRET, demo_test_phone=test_phone),
    )
    with TestClient(create_app(_settings(tmp_path, "test-phone"))) as client:
        assert client.post("/demo/seed").status_code == 200
        donor_hdr = _login(client, "donor@bloodmatch.org")
        hospital_hdr = _login(client, "hospital@bloodmatch.org")
        assert client.get("/api/platform/profile", headers=donor_hdr).json()["phone"] == test_phone
        assert client.get("/api/platform/profile", headers=hospital_hdr).json()["phone"] != test_phone
        phones = [d for d in client.get("/api/hub/overview").json()["donors"] if d["phone"] == test_phone]
        assert len(phones) == 1
def test_demo_admin_and_extended_demo_records_are_seeded(tmp_path: Path) -> None:
    settings = _settings(tmp_path, "demo-extended", app_env="development")
    with TestClient(create_app(settings)) as client:
        admin_hdr = _login(client, "admin@bloodmatch.org")
        overview = client.get("/api/hub/overview", headers=admin_hdr).json()
        assert overview["stats"]["total_donors"] == 36
        assert overview["stats"]["open_requests"] == 6
        assert overview["stats"]["units_fulfilled_total"] >= 4
        issues = client.get("/api/hub/issues", headers=admin_hdr).json()
        assert len(issues) >= 3