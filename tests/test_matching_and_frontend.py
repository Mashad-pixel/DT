"""End-to-end tests for frontend serving, compatibility, matching, inbox, and fulfillment."""

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.services.compatibility import COMPATIBLE_DONORS, can_donate

TEST_PW = "SafeMatch#2026"


def _register_and_login(
    client: TestClient,
    *,
    name: str,
    email: str,
    phone: str,
    role: str,
) -> dict[str, str]:
    reg = client.post(
        "/auth/register",
        json={
            "name": name,
            "email": email,
            "phone": phone,
            "password": TEST_PW,
            "confirm_password": TEST_PW,
            "role": role,
        },
    )
    assert reg.status_code == 201
    tok = client.post(
        "/auth/login",
        json={"email": email, "password": TEST_PW},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}


def test_frontend_html_and_static_assets_are_served(temp_db_path: Path) -> None:
    settings = Settings(app_env="testing", database_path=temp_db_path)
    with TestClient(create_app(settings)) as client:
        index_res = client.get("/")
        assert index_res.status_code == 200
        assert "text/html" in index_res.headers["content-type"]
        assert "Blood Donor Match" in index_res.text
        assert "/static/app.js" in index_res.text

        css_res = client.get("/static/styles.css")
        assert css_res.status_code == 200
        assert "--crimson" in css_res.text

        js_res = client.get("/static/app.js")
        assert js_res.status_code == 200
        assert "loadDonorDashboard" in js_res.text


def test_red_cell_compatibility_matrix() -> None:
    all_groups = list(COMPATIBLE_DONORS.keys())
    for recipient in all_groups:
        assert can_donate("O-", recipient) is True
    for donor in all_groups:
        assert can_donate(donor, "AB+") is True
    assert can_donate("A+", "O+") is False
    assert can_donate("B-", "A+") is False
    assert can_donate("O+", "O-") is False


def test_full_matching_privacy_accept_cancel_and_fulfillment_flow(
    temp_db_path: Path,
) -> None:
    settings = Settings(app_env="testing", database_path=temp_db_path)
    with TestClient(create_app(settings)) as client:
        hosp_hdr = _register_and_login(
            client,
            name="Metro Trauma Hospital",
            email="metro@example.com",
            phone="+918011112222",
            role="hospital",
        )
        assert (
            client.put(
                "/hospitals/me",
                headers=hosp_hdr,
                json={
                    "name": "Metro Trauma Hospital",
                    "latitude": 12.9716,
                    "longitude": 77.5946,
                },
            ).status_code
            == 200
        )

        # Eligible nearby O- donor (~1.2 km away)
        d1_hdr = _register_and_login(
            client,
            name="Eligible O-Neg Donor",
            email="d1@example.com",
            phone="+919800000001",
            role="donor",
        )
        assert (
            client.put(
                "/donors/me",
                headers=d1_hdr,
                json={
                    "blood_group": "O-",
                    "sex": "male",
                    "dob": "1996-04-10",
                    "weight_kg": 70.0,
                    "latitude": 12.9780,
                    "longitude": 77.6010,
                    "last_donation_date": "2025-10-01",
                    "deferred_until": None,
                    "available": True,
                },
            ).status_code
            == 200
        )

        # Incompatible AB+ donor nearby (must NOT match A- request)
        d2_hdr = _register_and_login(
            client,
            name="Incompatible AB+ Donor",
            email="d2@example.com",
            phone="+919800000002",
            role="donor",
        )
        client.put(
            "/donors/me",
            headers=d2_hdr,
            json={
                "blood_group": "AB+",
                "sex": "female",
                "dob": "1995-08-20",
                "weight_kg": 60.0,
                "latitude": 12.9720,
                "longitude": 77.5950,
                "available": True,
            },
        )

        # Farther A- donor (~16 km away -> matched via 10->25 km radius expansion!)
        d3_hdr = _register_and_login(
            client,
            name="Outer Ring A-Neg Donor",
            email="d3@example.com",
            phone="+919800000003",
            role="donor",
        )
        client.put(
            "/donors/me",
            headers=d3_hdr,
            json={
                "blood_group": "A-",
                "sex": "female",
                "dob": "1993-02-12",
                "weight_kg": 58.0,
                "latitude": 13.1100,
                "longitude": 77.6100,
                "available": True,
            },
        )

        # Hospital posts urgent A- request (1 unit needed, 10 km initial radius)
        req_res = client.post(
            "/requests",
            headers=hosp_hdr,
            json={
                "blood_group": "A-",
                "units_needed": 1,
                "urgency": "critical",
                "radius_km": 10.0,
            },
        )
        assert req_res.status_code == 201
        req_summary = req_res.json()
        req_id = req_summary["id"]
        assert req_summary["radius_expanded"] is True
        assert req_summary["effective_radius_km"] == 25.0
        assert req_summary["matched_count"] == 2  # d1 (O-) and d3 (A-), NOT d2 (AB+)

        # Before acceptance, donor name and phone are hidden from hospital
        matches_before = client.get(
            f"/requests/{req_id}/matches",
            headers=hosp_hdr,
        ).json()
        assert len(matches_before["matches"]) == 2
        assert matches_before["matches"][0]["donor_name"] is None
        assert matches_before["matches"][0]["donor_phone"] is None
        assert matches_before["matches"][0]["location_precision"] == "approximate"

        # Donor 1 sees the request in inbox and accepts -> fulfills the 1-unit request
        inbox = client.get("/donors/me/inbox", headers=d1_hdr).json()
        assert len(inbox) == 1
        assert inbox[0]["request_id"] == req_id

        accept_res = client.post(
            f"/requests/{req_id}/respond",
            headers=d1_hdr,
            json={"action": "accept"},
        )
        assert accept_res.status_code == 200
        assert accept_res.json()["request_status"] == "fulfilled"
        assert accept_res.json()["units_fulfilled"] == 1

        # Hospital now sees Donor 1's exact contact details
        matches_after = client.get(
            f"/requests/{req_id}/matches",
            headers=hosp_hdr,
        ).json()
        accepted_entry = matches_after["matches"][0]
        assert accepted_entry["status"] == "accepted"
        assert accepted_entry["donor_name"] == "Eligible O-Neg Donor"
        assert accepted_entry["donor_phone"] == "+919800000001"
        assert accepted_entry["location_precision"] == "exact"

        # Donor 1 cancels commitment -> request re-opens cleanly
        cancel_res = client.post(
            f"/requests/{req_id}/respond",
            headers=d1_hdr,
            json={"action": "cancel"},
        )
        assert cancel_res.status_code == 200
        assert cancel_res.json()["request_status"] == "open"
        assert cancel_res.json()["units_fulfilled"] == 0


def test_demo_seed_endpoint_is_idempotent(temp_db_path: Path) -> None:
    settings = Settings(app_env="testing", database_path=temp_db_path)
    with TestClient(create_app(settings)) as client:
        first = client.post("/demo/seed")
        assert first.status_code == 200
        assert first.json()["seeded"] is True

        second = client.post("/demo/seed")
        assert second.status_code == 200
        assert second.json()["seeded"] is False


def test_public_hub_ask_blood_donate_search_nearest_and_demo_batches(
    temp_db_path: Path,
) -> None:
    settings = Settings(app_env="testing", database_path=temp_db_path)
    with TestClient(create_app(settings)) as client:
        # 1. Seed base demo users + add an extra fake demo batch
        seed_base = client.post("/api/hub/generate-demo", json={"mode": "ensure"})
        assert seed_base.status_code == 200
        assert seed_base.json()["donors_added"] == 36
        assert seed_base.json()["requests_added"] == 6

        seed_extra = client.post("/api/hub/generate-demo", json={"mode": "add_batch"})
        assert seed_extra.status_code == 200
        assert seed_extra.json()["donors_added"] == 8
        assert seed_extra.json()["requests_added"] == 2

        overview = client.get("/api/hub/overview").json()
        assert overview["stats"]["total_donors"] == 44
        assert len(overview["requests"]) == 8

        # 2. Search nearest donors for O+ (returns ranked eligible + excluded reasons)
        search = client.get(
            "/api/hub/search-donors?blood_group=O%2B&latitude=12.9716&longitude=77.5946&radius_km=15"
        )
        assert search.status_code == 200
        s_body = search.json()
        assert len(s_body["matched_donors"]) > 0
        assert len(s_body["excluded_nearby_donors"]) > 0
        distances = [d["distance_km"] for d in s_body["matched_donors"]]
        assert distances == sorted(distances)

        # 3. Ask for blood directly from the website
        ask_res = client.post(
            "/api/hub/ask-blood",
            json={
                "requester_name": "Sunrise Emergency ICU",
                "contact_phone": "+919845099888",
                "blood_group": "A+",
                "units_needed": 1,
                "urgency": "critical",
                "radius_km": 10.0,
                "latitude": 12.9716,
                "longitude": 77.5946,
            },
        )
        assert ask_res.status_code == 201
        req_id = ask_res.json()["id"]

        # 4. Register a brand-new O- donor from the website and fulfill the request
        reg_donor = client.post(
            "/api/hub/donate-register",
            json={
                "name": "Website Volunteer Donor",
                "phone": "+919888777666",
                "blood_group": "O-",
                "sex": "male",
                "dob": "1997-03-10",
                "weight_kg": 71.0,
                "latitude": 12.9725,
                "longitude": 77.5955,
            },
        )
        assert reg_donor.status_code == 201
        new_donor_id = reg_donor.json()["donor_id"]
        assert reg_donor.json()["eligible_today"] is True

        fulfill_res = client.post(
            "/api/hub/donate-fulfill",
            json={"request_id": req_id, "donor_id": new_donor_id},
        )
        assert fulfill_res.status_code == 200
        assert fulfill_res.json()["request_status"] == "fulfilled"
        assert fulfill_res.json()["units_fulfilled"] == 1

