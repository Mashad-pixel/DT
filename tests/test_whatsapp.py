"""Tests for WhatsApp Accept / Reject buttons, the webhook, invited-only decisions, and account safety."""

import hashlib
import hmac
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import PROJECT_ROOT, Settings
from app.main import create_app
from app.security.passwords import unusable_password_hash, _pwd_context
from app.services import whatsapp as wa

TEST_PW = "SafeMatch#2026"
APP_SECRET = "test-meta-app-secret"
VERIFY_TOKEN = "verify-me-please"
DEMO_PASSWORD = "DemoUser#2026"


def _settings(temp_db_path: Path, **overrides: Any) -> Settings:
    base: dict[str, Any] = {"app_env": "testing", "database_path": temp_db_path}
    base.update(overrides)
    return Settings(**base)


def _signup(client: TestClient, name: str, email: str, phone: str, role_gender: str, blood: str) -> dict[str, str]:
    res = client.post(
        "/api/platform/signup",
        json={
            "name": name,
            "email": email,
            "phone": phone,
            "password": TEST_PW,
            "confirm_password": TEST_PW,
            "gender": role_gender,
            "blood_group": blood,
            "city": "Bengaluru",
            "location_consent": True,
            "latitude": 12.9716,
            "longitude": 77.5946,
        },
    )
    assert res.status_code == 201, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def _register_donor(client: TestClient, headers: dict[str, str], lat: float = 12.9750, lon: float = 77.5980) -> int:
    res = client.post(
        "/api/platform/donor-register",
        headers=headers,
        json={"latitude": lat, "longitude": lon, "available": True, "contact_consent": True},
    )
    assert res.status_code == 200, res.text
    return int(res.json()["donor_id"])


def _create_emergency(client: TestClient, requester_headers: dict[str, str]) -> int:
    res = client.post(
        "/api/platform/emergency-requests",
        headers=requester_headers,
        json={"patient_age": 40, "patient_gender": "male", 
            "units_needed": 2,
            "blood_group": "A+",
            "manual_hospital_name": "Sunrise Trauma Care Hospital",
            "hospital_location": "MG Road, Bengaluru",
            "latitude": 12.9716,
            "longitude": 77.5946,
            "emergency_description": "Road accident, heavy bleeding",
        },
    )
    assert res.status_code == 201, res.text
    return int(res.json()["request"]["id"])


def _contact(client: TestClient, requester_headers: dict[str, str], donor_id: int, req_id: int) -> dict[str, Any]:
    res = client.post(
        "/api/platform/contact-whatsapp",
        headers=requester_headers,
        json={
            "donor_id": donor_id,
            "request_id": req_id,
            "blood_group": "A+",
            "units_needed": 2,
            "patient_age": 30,
            "hospital_name": "Sunrise Trauma Care Hospital",
            "hospital_location": "MG Road, Bengaluru",
        },
    )
    assert res.status_code == 200, res.text
    return res.json()


def _signed_post(client: TestClient, body: dict[str, Any], secret: str = APP_SECRET) -> Any:
    raw = json.dumps(body).encode("utf-8")
    signature = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return client.post(
        "/api/whatsapp/webhook",
        content=raw,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": signature},
    )


def _inbound(sender_digits: str, *, button_payload: str | None = None, text: str | None = None) -> dict[str, Any]:
    if button_payload is not None:
        message = {"from": sender_digits, "type": "button", "button": {"payload": button_payload, "text": "Accept"}}
    else:
        message = {"from": sender_digits, "type": "text", "text": {"body": text}}
    return {"entry": [{"changes": [{"value": {"messages": [message]}}]}]}


@pytest.fixture()
def scenario(temp_db_path: Path) -> dict[str, Any]:
    """Requester, invited donor (Donor A) and uninvited donor (Donor B, outside the radius) with an open request."""
    settings = _settings(temp_db_path, whatsapp_app_secret=APP_SECRET, whatsapp_verify_token=VERIFY_TOKEN)
    client = TestClient(create_app(settings))
    client.__enter__()
    req_headers = _signup(client, "Anita Requester", "anita@example.com", "+919811100001", "female", "A+")
    a_headers = _signup(client, "Ravi Donor", "ravi@example.com", "+919811100002", "male", "A+")
    b_headers = _signup(client, "Meena Donor", "meena@example.com", "+919811100003", "female", "A+")
    donor_a = _register_donor(client, a_headers)
    # Donor B lives in Mumbai, far outside the 5 km search radius, so matching never invites them.
    donor_b = _register_donor(client, b_headers, lat=19.0760, lon=72.8777)
    req_id = _create_emergency(client, req_headers)
    contact = _contact(client, req_headers, donor_a, req_id)
    try:
        yield {
            "client": client,
            "settings": settings,
            "req_id": req_id,
            "donor_a": donor_a,
            "donor_b": donor_b,
            "a_headers": a_headers,
            "b_headers": b_headers,
            "contact": contact,
            "a_digits": "919811100002",
            "b_digits": "919811100003",
        }
    finally:
        client.__exit__(None, None, None)


# ---------------------------------------------------------------------------
# Payload signing
# ---------------------------------------------------------------------------


def test_button_payload_round_trips_and_fits_whatsapp_limit() -> None:
    payload = wa.build_button_payload("k" * 40, wa.ACTION_ACCEPT, 123456, 654321)
    assert len(payload) <= 128
    parsed = wa.parse_button_payload("k" * 40, payload)
    assert parsed == wa.ButtonPayload(action="accept", request_id=123456, donor_id=654321)


def test_tampered_or_forged_button_payloads_are_rejected() -> None:
    secret = "k" * 40
    good = wa.build_button_payload(secret, wa.ACTION_ACCEPT, 7, 8)
    assert wa.parse_button_payload(secret, good) is not None

    # Changing the request or donor without re-signing breaks the signature.
    action, _rid, did, sig = good.split(":")
    assert wa.parse_button_payload(secret, f"{action}:99:{did}:{sig}") is None
    # Flipping accept to decline breaks it too.
    assert wa.parse_button_payload(secret, good.replace("accept:", "decline:", 1)) is None
    # A different server secret cannot validate it.
    assert wa.parse_button_payload("x" * 40, good) is None
    # Garbage input is refused without raising.
    assert wa.parse_button_payload(secret, "accept:abc:def:ghi") is None
    assert wa.parse_button_payload(secret, None) is None


def test_meta_webhook_signature_is_verified() -> None:
    body = b'{"object":"whatsapp_business_account"}'
    good = "sha256=" + hmac.new(b"app-secret", body, hashlib.sha256).hexdigest()
    assert wa.verify_webhook_signature("app-secret", body, good) is True
    assert wa.verify_webhook_signature("app-secret", body + b" ", good) is False
    assert wa.verify_webhook_signature("other-secret", body, good) is False
    assert wa.verify_webhook_signature("app-secret", body, None) is False
    assert wa.verify_webhook_signature("", body, good) is False


# ---------------------------------------------------------------------------
# Webhook endpoints
# ---------------------------------------------------------------------------


def test_webhook_verification_handshake(scenario: dict[str, Any]) -> None:
    client: TestClient = scenario["client"]
    ok = client.get(
        "/api/whatsapp/webhook",
        params={"hub.mode": "subscribe", "hub.verify_token": VERIFY_TOKEN, "hub.challenge": "12345"},
    )
    assert ok.status_code == 200
    assert ok.text == "12345"

    bad = client.get(
        "/api/whatsapp/webhook",
        params={"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "12345"},
    )
    assert bad.status_code == 403


def test_webhook_rejects_unsigned_requests(scenario: dict[str, Any]) -> None:
    client: TestClient = scenario["client"]
    body = _inbound(scenario["a_digits"], button_payload="accept:1:1:x")
    unsigned = client.post("/api/whatsapp/webhook", json=body)
    assert unsigned.status_code == 403


def test_webhook_is_disabled_until_app_secret_is_configured(temp_db_path: Path) -> None:
    client = TestClient(create_app(_settings(temp_db_path)))
    with client:
        res = client.post("/api/whatsapp/webhook", json={"entry": []})
        assert res.status_code == 503


def test_invited_donor_tapping_accept_records_acceptance(scenario: dict[str, Any]) -> None:
    client: TestClient = scenario["client"]
    payload = wa.build_button_payload(
        scenario["settings"].secret_key, wa.ACTION_ACCEPT, scenario["req_id"], scenario["donor_a"]
    )
    res = _signed_post(client, _inbound(scenario["a_digits"], button_payload=payload))
    assert res.status_code == 200
    assert res.json() == {"received": True, "processed": 1}

    session = client.get(f"/api/hub/request-session/{scenario['req_id']}").json()
    assert session["donor_response_status"] == "accepted"
    assert session["location_sharing_active"] is True


def test_button_forwarded_to_another_phone_is_ignored(scenario: dict[str, Any]) -> None:
    client: TestClient = scenario["client"]
    payload = wa.build_button_payload(
        scenario["settings"].secret_key, wa.ACTION_ACCEPT, scenario["req_id"], scenario["donor_a"]
    )
    # Donor B forwards Donor A's button. It must not be accepted on A's behalf.
    res = _signed_post(client, _inbound(scenario["b_digits"], button_payload=payload))
    assert res.json()["processed"] == 0

    session = client.get(f"/api/hub/request-session/{scenario['req_id']}").json()
    assert session["donor_response_status"] == "notified"


def test_typed_accept_matches_the_pending_invitation(scenario: dict[str, Any]) -> None:
    client: TestClient = scenario["client"]
    res = _signed_post(client, _inbound(scenario["a_digits"], text="Accept"))
    assert res.json()["processed"] == 1
    session = client.get(f"/api/hub/request-session/{scenario['req_id']}").json()
    assert session["donor_response_status"] == "accepted"


def test_unrelated_text_never_changes_a_response(scenario: dict[str, Any]) -> None:
    client: TestClient = scenario["client"]
    res = _signed_post(client, _inbound(scenario["a_digits"], text="ok thanks"))
    assert res.json()["processed"] == 0
    session = client.get(f"/api/hub/request-session/{scenario['req_id']}").json()
    assert session["donor_response_status"] == "notified"


# ---------------------------------------------------------------------------
# Invited-only decisions (fixes the bug where any donor could accept any request)
# ---------------------------------------------------------------------------


def test_uninvited_donor_cannot_accept_through_the_dashboard(scenario: dict[str, Any]) -> None:
    client: TestClient = scenario["client"]
    res = client.post(
        f"/api/platform/donor-respond/{scenario['req_id']}?action=accept",
        headers=scenario["b_headers"],
    )
    assert res.status_code == 403
    session = client.get(f"/api/hub/request-session/{scenario['req_id']}").json()
    assert session["location_sharing_active"] is False


def test_uninvited_donor_cannot_accept_through_the_hub(scenario: dict[str, Any]) -> None:
    client: TestClient = scenario["client"]
    res = client.post(
        "/api/hub/donor-decision",
        json={"request_id": scenario["req_id"], "donor_id": scenario["donor_b"], "decision": "accept"},
    )
    assert res.status_code == 403


# ---------------------------------------------------------------------------
# Message content and delivery
# ---------------------------------------------------------------------------


def test_message_has_no_website_links_and_no_fake_buttons(scenario: dict[str, Any]) -> None:
    message = scenario["contact"]["prefilled_message"]
    assert "http" not in message
    assert "respond=" not in message
    assert "ACCEPT NEED" not in message
    assert "VITALINK" in message


def test_cloud_api_sends_template_with_two_signed_quick_reply_buttons(
    temp_db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[dict[str, Any]] = []

    class FakeResponse:
        status_code = 200

    def fake_post(url: str, json: dict[str, Any], headers: dict[str, str], timeout: float) -> FakeResponse:
        sent.append({"url": url, "json": json, "headers": headers})
        return FakeResponse()

    monkeypatch.setattr(wa.httpx, "post", fake_post)
    settings = _settings(
        temp_db_path,
        whatsapp_access_token="meta-token",
        whatsapp_phone_number_id="1234567890",
        whatsapp_app_secret=APP_SECRET,
        whatsapp_verify_token=VERIFY_TOKEN,
    )
    client = TestClient(create_app(settings))
    with client:
        req_headers = _signup(client, "Anita Requester", "anita2@example.com", "+919811100011", "female", "A+")
        d_headers = _signup(client, "Ravi Donor", "ravi2@example.com", "+919811100012", "male", "A+")
        donor_id = _register_donor(client, d_headers)
        req_id = _create_emergency(client, req_headers)
        result = _contact(client, req_headers, donor_id, req_id)

    assert result["delivery"] == "sent"
    assert result["whatsapp_url"] is None
    assert len(sent) == 1
    assert sent[0]["url"].startswith("https://graph.facebook.com/v21.0/1234567890/messages")
    assert sent[0]["headers"]["Authorization"] == "Bearer meta-token"

    body = sent[0]["json"]
    assert body["type"] == "template"
    assert body["to"] == "919811100012"
    buttons = [c for c in body["template"]["components"] if c["type"] == "button"]
    assert [b["sub_type"] for b in buttons] == ["quick_reply", "quick_reply"]
    actions = []
    for button in buttons:
        payload = button["parameters"][0]["payload"]
        parsed = wa.parse_button_payload(settings.secret_key, payload)
        assert parsed is not None and parsed.donor_id == donor_id and parsed.request_id == req_id
        actions.append(parsed.action)
    assert actions == ["accept", "decline"]
    for component in body["template"]["components"]:
        for param in component.get("parameters", []):
            text = param.get("text", "")
            assert "\n" not in text and "http" not in text


def test_failed_cloud_send_falls_back_to_manual_link(temp_db_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken_post(*_args: Any, **_kwargs: Any) -> None:
        raise httpx.ConnectError("network down")

    monkeypatch.setattr(wa.httpx, "post", broken_post)
    settings = _settings(
        temp_db_path,
        whatsapp_access_token="meta-token",
        whatsapp_phone_number_id="1234567890",
    )
    client = TestClient(create_app(settings))
    with client:
        req_headers = _signup(client, "Anita Requester", "anita3@example.com", "+919811100021", "female", "A+")
        d_headers = _signup(client, "Ravi Donor", "ravi3@example.com", "+919811100022", "male", "A+")
        donor_id = _register_donor(client, d_headers)
        req_id = _create_emergency(client, req_headers)
        result = _contact(client, req_headers, donor_id, req_id)

    assert result["delivery"] == "manual"
    assert result["whatsapp_url"].startswith("https://wa.me/919811100022?text=")
    assert "could not be reached" in result["delivery_note"]


# ---------------------------------------------------------------------------
# Auto-created accounts must never be signable with the public demo password
# ---------------------------------------------------------------------------


def test_auto_created_accounts_do_not_accept_the_demo_password() -> None:
    assert _pwd_context.verify(DEMO_PASSWORD, unusable_password_hash()) is False


def test_no_route_creates_accounts_with_the_demo_password() -> None:
    for name in ("platform.py", "public_hub.py"):
        source = (PROJECT_ROOT / "app" / "routers" / name).read_text(encoding="utf-8")
        assert "_get_demo_hash" not in source, f"{name} still uses the demo password for new accounts"
