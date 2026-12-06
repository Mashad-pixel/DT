"""WhatsApp integration for emergency donor invitations.

Tappable Accept / Reject buttons can only be sent through the WhatsApp Business Cloud API. A
wa.me link can prefill text but cannot contain buttons, and clicking a link opens the website,
which is what this module replaces.

How it works when the Cloud API is configured:
1. The server sends an approved template with two quick-reply buttons to the donor's number.
   Each button carries a signed payload that identifies the request, the donor and the action.
2. When the donor taps a button, Meta posts an event to our webhook. The webhook verifies Meta's
   signature, verifies our payload signature, confirms the sender is the invited donor, and records
   the decision. The donor never leaves WhatsApp.

When the Cloud API is not configured the app stays fully local and returns a manual click-to-chat
link with the same message text and no website links.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import hmac
import logging
import re
from typing import Any, Optional

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.config import Settings
from app.models import BloodRequest, DonorProfile, DonorResponse, DonorResponseStatus, RequestStatus, User
from app.services.emergency_response import EmergencyResponseError, apply_invited_donor_decision
from app.services.pack_guidance import liters_for_packs

logger = logging.getLogger(__name__)

GRAPH_BASE_URL = "https://graph.facebook.com"
HTTP_TIMEOUT_SECONDS = 10.0

ACTION_ACCEPT = "accept"
ACTION_DECLINE = "decline"
_SIGNATURE_HEX_LENGTH = 24
_PARAMETER_MAX_CHARS = 1000  # Meta allows 1024 characters per template parameter.


# ---------------------------------------------------------------------------
# Phone helpers
# ---------------------------------------------------------------------------


def last_ten_digits(raw: Optional[str]) -> str:
    """Return the last 10 digits of a phone number, which identifies an Indian mobile number."""
    digits = "".join(ch for ch in (raw or "") if ch.isdigit())
    return digits[-10:] if len(digits) >= 10 else digits


# ---------------------------------------------------------------------------
# Signed button payloads (stop a donor's button from being reused for another request)
# ---------------------------------------------------------------------------


def _sign(secret_key: str, action: str, request_id: int, donor_id: int) -> str:
    message = f"{action}:{request_id}:{donor_id}".encode("utf-8")
    return hmac.new(secret_key.encode("utf-8"), message, hashlib.sha256).hexdigest()[
        :_SIGNATURE_HEX_LENGTH
    ]


def build_button_payload(secret_key: str, action: str, request_id: int, donor_id: int) -> str:
    """Return a payload such as `accept:12:34:<signature>` (well under WhatsApp's 128-character limit)."""
    return f"{action}:{request_id}:{donor_id}:{_sign(secret_key, action, request_id, donor_id)}"


@dataclass(frozen=True)
class ButtonPayload:
    action: str
    request_id: int
    donor_id: int


def parse_button_payload(secret_key: str, raw: Optional[str]) -> Optional[ButtonPayload]:
    """Return the decoded payload only if its signature is valid. Anything else returns None."""
    if not raw:
        return None
    parts = raw.split(":")
    if len(parts) != 4:
        return None
    action, request_part, donor_part, signature = parts
    if action not in (ACTION_ACCEPT, ACTION_DECLINE):
        return None
    if not (request_part.isdigit() and donor_part.isdigit()):
        return None
    request_id, donor_id = int(request_part), int(donor_part)
    expected = _sign(secret_key, action, request_id, donor_id)
    if not hmac.compare_digest(expected, signature):
        return None
    return ButtonPayload(action=action, request_id=request_id, donor_id=donor_id)


# ---------------------------------------------------------------------------
# Sending
# ---------------------------------------------------------------------------


def is_cloud_api_configured(settings: Settings) -> bool:
    return bool(settings.whatsapp_access_token and settings.whatsapp_phone_number_id)


@dataclass(frozen=True)
class EmergencyInvite:
    request_id: int
    donor_id: int
    to_digits: str  # International format without "+", for example 919876543210.
    patient_name: str
    patient_age: int
    patient_sex: str
    blood_group: str
    units_needed: int
    hospital_name: str
    hospital_location: str
    reason: Optional[str]
    requester_phone: str


@dataclass(frozen=True)
class SendResult:
    delivered: bool
    detail: str


def _clean_parameter(value: Optional[str]) -> str:
    """Template parameters cannot contain newlines or runs of spaces, so collapse whitespace."""
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:_PARAMETER_MAX_CHARS] or "-"


def _post_messages(settings: Settings, body: dict[str, Any]) -> SendResult:
    url = (
        f"{GRAPH_BASE_URL}/{settings.whatsapp_api_version}/"
        f"{settings.whatsapp_phone_number_id}/messages"
    )
    headers = {"Authorization": f"Bearer {settings.whatsapp_access_token}"}
    try:
        response = httpx.post(url, json=body, headers=headers, timeout=HTTP_TIMEOUT_SECONDS)
    except httpx.HTTPError as exc:
        logger.error("WhatsApp request failed: %s", exc.__class__.__name__)
        return SendResult(False, "WhatsApp could not be reached. The message was not sent.")
    if response.status_code >= 400:
        logger.error("WhatsApp API returned HTTP %s", response.status_code)
        return SendResult(False, f"WhatsApp rejected the message (HTTP {response.status_code}).")
    return SendResult(True, "Sent with Accept and Reject buttons.")


def send_emergency_invite(settings: Settings, invite: EmergencyInvite) -> SendResult:
    """Send the approved template with two quick-reply buttons to the invited donor."""
    if not is_cloud_api_configured(settings):
        return SendResult(False, "WhatsApp Cloud API is not configured.")

    parameters = [
        f"{invite.patient_name} ({invite.patient_age} yrs, {invite.patient_sex})",
        invite.blood_group,
        f"{invite.units_needed} pack(s), about {liters_for_packs(invite.units_needed):.2f} L",
        invite.hospital_name,
        invite.hospital_location,
        invite.reason or "-",
        invite.requester_phone,
    ]
    accept_payload = build_button_payload(
        settings.secret_key, ACTION_ACCEPT, invite.request_id, invite.donor_id
    )
    decline_payload = build_button_payload(
        settings.secret_key, ACTION_DECLINE, invite.request_id, invite.donor_id
    )
    body = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": invite.to_digits,
        "type": "template",
        "template": {
            "name": settings.whatsapp_emergency_template,
            "language": {"code": settings.whatsapp_template_language},
            "components": [
                {
                    "type": "body",
                    "parameters": [
                        {"type": "text", "text": _clean_parameter(value)} for value in parameters
                    ],
                },
                {
                    "type": "button",
                    "sub_type": "quick_reply",
                    "index": "0",
                    "parameters": [{"type": "payload", "payload": accept_payload}],
                },
                {
                    "type": "button",
                    "sub_type": "quick_reply",
                    "index": "1",
                    "parameters": [{"type": "payload", "payload": decline_payload}],
                },
            ],
        },
    }
    return _post_messages(settings, body)


def send_text(settings: Settings, to_digits: str, text: str) -> SendResult:
    """Send a plain confirmation message. It only succeeds inside WhatsApp's 24-hour reply window."""
    if not is_cloud_api_configured(settings):
        return SendResult(False, "WhatsApp Cloud API is not configured.")
    body = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to_digits,
        "type": "text",
        "text": {"preview_url": False, "body": text[:4000]},
    }
    return _post_messages(settings, body)


# ---------------------------------------------------------------------------
# Webhook: verification, signature check and inbound events
# ---------------------------------------------------------------------------


def verify_webhook_signature(app_secret: str, raw_body: bytes, header_value: Optional[str]) -> bool:
    """Check Meta's X-Hub-Signature-256 header against the app secret."""
    if not app_secret or not header_value or not header_value.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(f"sha256={expected}", header_value)


@dataclass(frozen=True)
class InboundReply:
    sender_digits: str
    button_payload: Optional[str]
    text: Optional[str]


def extract_inbound_replies(body: dict[str, Any]) -> list[InboundReply]:
    """Pull button taps and text messages out of a Meta webhook payload. Other events are ignored."""
    replies: list[InboundReply] = []
    for entry in body.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            for message in value.get("messages") or []:
                sender = str(message.get("from") or "")
                kind = message.get("type")
                if not sender:
                    continue
                if kind == "button":
                    payload = (message.get("button") or {}).get("payload")
                    replies.append(InboundReply(sender, str(payload) if payload else None, None))
                elif kind == "interactive":
                    reply = (message.get("interactive") or {}).get("button_reply") or {}
                    identifier = reply.get("id")
                    replies.append(InboundReply(sender, str(identifier) if identifier else None, None))
                elif kind == "text":
                    text = (message.get("text") or {}).get("body")
                    replies.append(InboundReply(sender, None, str(text) if text else None))
    return replies


def find_donor_by_phone(db: Session, sender_digits: str) -> Optional[DonorProfile]:
    """Find the donor whose registered number matches the WhatsApp sender."""
    ten = last_ten_digits(sender_digits)
    if len(ten) != 10:
        return None
    candidates = db.scalars(
        select(DonorProfile)
        .join(User, User.id == DonorProfile.user_id)
        .options(joinedload(DonorProfile.user))
        .where(User.phone.like(f"%{ten}"))
    ).all()
    for donor in candidates:
        if donor.user is not None and last_ten_digits(donor.user.phone) == ten:
            return donor
    return None


_TEXT_DECISIONS = {"accept": ACTION_ACCEPT, "reject": ACTION_DECLINE}


def handle_inbound_reply(db: Session, settings: Settings, reply: InboundReply) -> bool:
    """Record a donor's Accept or Reject from WhatsApp. Returns True when a decision was recorded."""
    donor = find_donor_by_phone(db, reply.sender_digits)
    if donor is None:
        return False

    if reply.button_payload is not None:
        parsed = parse_button_payload(settings.secret_key, reply.button_payload)
        # Reject payloads that fail verification, or that were signed for a different donor
        # (for example a button forwarded to someone else).
        if parsed is None or parsed.donor_id != donor.id:
            logger.warning("Rejected WhatsApp button payload that failed verification.")
            return False
        action, request_id = parsed.action, parsed.request_id
    elif reply.text is not None:
        action = _TEXT_DECISIONS.get(reply.text.strip().lower())
        if action is None:
            return False
        # A typed reply is matched to the donor's most recent pending invitation.
        pending = db.scalar(
            select(DonorResponse)
            .join(BloodRequest, BloodRequest.id == DonorResponse.request_id)
            .where(
                DonorResponse.donor_id == donor.id,
                DonorResponse.status == DonorResponseStatus.NOTIFIED.value,
                BloodRequest.status == RequestStatus.OPEN.value,
            )
            .order_by(DonorResponse.id.desc())
        )
        if pending is None:
            return False
        request_id = pending.request_id
    else:
        return False

    req = db.get(BloodRequest, request_id)
    if req is None:
        return False

    try:
        apply_invited_donor_decision(db, req, donor, action)  # type: ignore[arg-type]
        db.commit()
    except EmergencyResponseError as exc:
        db.rollback()
        send_text(settings, reply.sender_digits, exc.detail)
        return False

    if action == ACTION_ACCEPT:
        confirmation = (
            "Thank you. You have accepted this emergency blood request. "
            "The requester has been notified and will contact you."
        )
    else:
        confirmation = "Thank you for responding. The requester has been notified."
    send_text(settings, reply.sender_digits, confirmation)
    return True
