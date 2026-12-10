"""Tests for pack suggestions, litres per pack, and the reason sent to donors."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.services.pack_guidance import (
    DEFAULT_PACKS,
    LITERS_PER_PACK,
    classify_severity,
    liters_for_packs,
    recommend_packs,
)

TEST_PW = "SafeMatch#2026"
FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"


@pytest.mark.parametrize(
    ("description", "expected"),
    [
        ("Gunshot wound to the abdomen", "critical"),
        ("Stab wound with heavy bleeding", "critical"),
        ("Road accident, massive bleeding from thigh", "critical"),
        ("Shot in the leg", "critical"),
        ("Severe internal haemorrhage after a fall", "critical"),
        ("Road accident, broken leg, needs surgery today", "major"),
        ("Fell from a ladder, fracture of the wrist", "major"),
        ("Burn injury on the arm", "major"),
        ("Bleeding after delivery", "major"),
        ("Minor cut on finger while cooking", "minor"),
        ("Nosebleed for two hours", "minor"),
        ("Patient needs blood for a planned treatment", "unclear"),
    ],
)
def test_injury_description_maps_to_severity(description: str, expected: str) -> None:
    assert classify_severity(description) == expected


def test_most_serious_match_wins_when_several_terms_appear() -> None:
    # "accident" alone is major, but "massive bleeding" makes it critical.
    assert classify_severity("Accident with massive bleeding") == "critical"


@pytest.mark.parametrize(
    ("severity_text", "expected_packs"),
    [
        ("Gunshot wound", 4),
        ("Road accident, broken leg", 2),
        ("Minor cut", 1),
        ("Needs blood for a planned treatment", DEFAULT_PACKS),
    ],
)
def test_recommended_packs_follow_severity(severity_text: str, expected_packs: int) -> None:
    assert recommend_packs(severity_text).packs == expected_packs


def test_empty_description_gives_default_without_a_severity_claim() -> None:
    guidance = recommend_packs("   ")
    assert guidance.severity == "unclear"
    assert guidance.packs == DEFAULT_PACKS


def test_each_pack_is_point_forty_five_litres_and_totals_round_cleanly() -> None:
    assert LITERS_PER_PACK == 0.45
    assert liters_for_packs(0) == 0.0
    assert liters_for_packs(1) == 0.45
    assert liters_for_packs(2) == 0.9
    assert liters_for_packs(4) == 1.8
    assert liters_for_packs(3) == 1.35


def test_negative_pack_count_is_rejected() -> None:
    with pytest.raises(ValueError):
        liters_for_packs(-1)


def test_pack_guidance_endpoint_is_public_and_returns_litres(temp_db_path: Path) -> None:
    settings = Settings(app_env="testing", database_path=temp_db_path)
    with TestClient(create_app(settings)) as client:
        res = client.get(
            "/api/platform/pack-guidance",
            params={"description": "Road accident, broken leg with heavy bleeding"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["severity"] == "critical"
        assert body["suggested_packs"] == 4
        assert body["suggested_liters"] == 1.8
        assert body["liters_per_pack"] == 0.45
        assert isinstance(body["reason"], str) and body["reason"]

        empty = client.get("/api/platform/pack-guidance")
        assert empty.status_code == 200
        assert empty.json()["severity"] == "unclear"
        assert empty.json()["suggested_packs"] == DEFAULT_PACKS


def test_reason_and_litres_reach_the_donor_in_the_whatsapp_message(temp_db_path: Path) -> None:
    settings = Settings(app_env="testing", database_path=temp_db_path)
    reason = "Road accident on Hosur Road, broken leg with heavy bleeding. Surgery needed today."

    with TestClient(create_app(settings)) as client:
        req_signup = client.post(
            "/api/platform/signup",
            json={
                "name": "Anita Requester",
                "email": "anita.req@example.com",
                "phone": "+919811100001",
                "password": TEST_PW,
                "confirm_password": TEST_PW,
                "gender": "female",
                "blood_group": "A+",
                "city": "Bengaluru",
                "location_consent": True,
                "latitude": 12.9716,
                "longitude": 77.5946,
            },
        )
        assert req_signup.status_code == 201
        req_hdr = {"Authorization": f"Bearer {req_signup.json()['access_token']}"}

        don_signup = client.post(
            "/api/platform/signup",
            json={
                "name": "Ravi Donor",
                "email": "ravi.don@example.com",
                "phone": "+919811100002",
                "password": TEST_PW,
                "confirm_password": TEST_PW,
                "gender": "male",
                "blood_group": "O-",
                "city": "Bengaluru",
                "location_consent": True,
                "latitude": 12.9750,
                "longitude": 77.5980,
            },
        )
        assert don_signup.status_code == 201
        don_hdr = {"Authorization": f"Bearer {don_signup.json()['access_token']}"}

        don_reg = client.post(
            "/api/platform/donor-register",
            headers=don_hdr,
            json={
                "latitude": 12.9750,
                "longitude": 77.5980,
                "available": True,
                "contact_consent": True,
            },
        )
        assert don_reg.status_code == 200
        registered_donor_id = don_reg.json()["donor_id"]

        er = client.post(
            "/api/platform/emergency-requests",
            headers=req_hdr,
            json={"patient_age": 40, "patient_gender": "male", 
                "units_needed": 2,
                "blood_group": "A+",
                "manual_hospital_name": "Sunrise Trauma Care Hospital",
                "hospital_location": "MG Road, Bengaluru",
                "latitude": 12.9716,
                "longitude": 77.5946,
                "emergency_description": reason,
            },
        )
        assert er.status_code == 201
        er_body = er.json()
        req_id = er_body["request"]["id"]
        assert "Packs Required: 2 (about 0.90 L)" in er_body["summary_text"]
        assert f"Reason / how it happened: {reason}" in er_body["summary_text"]
        assert er_body["request"]["emergency_description"] == reason

        donor_id = registered_donor_id

        wa_payload = {
            "donor_id": donor_id,
            "request_id": req_id,
            "blood_group": "A+",
            "units_needed": 2,
            "patient_age": 26,
            "hospital_name": "Sunrise Trauma Care Hospital",
            "hospital_location": "MG Road, Bengaluru",
            "origin_url": "http://localhost:8000",
            "emergency_description": reason,
        }
        wa = client.post("/api/platform/contact-whatsapp", headers=req_hdr, json=wa_payload)
        assert wa.status_code == 200
        message = wa.json()["prefilled_message"]
        assert f"Reason / how it happened: {reason}" in message
        assert "Blood Needed: A+ (2 pack(s), about 0.90 L)" in message
        # The message carries no website links: tapping anything in it must not open the site.
        assert "http" not in message
        assert "respond=" not in message
        assert wa.json()["delivery"] == "manual"  # no Cloud API credentials in tests

        # Without a reason the donor message simply has no reason line (backward compatible).
        wa_payload.pop("emergency_description")
        wa_plain = client.post("/api/platform/contact-whatsapp", headers=req_hdr, json=wa_payload)
        assert wa_plain.status_code == 200
        assert "Reason / how it happened" not in wa_plain.json()["prefilled_message"]


def test_description_is_placed_before_the_pack_stepper_and_is_wired_up() -> None:
    html = (FRONTEND_DIR / "index.html").read_text(encoding="utf-8")
    js = (FRONTEND_DIR / "app.js").read_text(encoding="utf-8")

    description_at = html.index('id="er-description"')
    packs_at = html.index('id="er-units"')
    assert description_at < packs_at, "the reason must be asked before the pack count"

    for element_id in (
        "er-pack-suggestion",
        "er-pack-suggestion-text",
        "btn-er-apply-suggestion",
        "er-liters-text",
    ):
        assert f'id="{element_id}"' in html

    assert "/api/platform/pack-guidance" in js
    assert "emergency_description: reasonText" in js
    assert "emergency_description: description" in js
