"""WhatsApp Cloud API webhook. Meta calls these endpoints; access is controlled by signatures, not logins."""

import hmac
import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import PlainTextResponse
from sqlalchemy.orm import Session

from app.security.dependencies import get_request_db
from app.services.whatsapp import (
    extract_inbound_replies,
    handle_inbound_reply,
    verify_webhook_signature,
)

router = APIRouter(prefix="/api/whatsapp", tags=["WhatsApp"])


@router.get("/webhook", response_class=PlainTextResponse, summary="Meta webhook verification")
def verify_webhook(
    request: Request,
    hub_mode: Optional[str] = Query(default=None, alias="hub.mode"),
    hub_verify_token: Optional[str] = Query(default=None, alias="hub.verify_token"),
    hub_challenge: Optional[str] = Query(default=None, alias="hub.challenge"),
) -> PlainTextResponse:
    settings = request.app.state.settings
    expected = settings.whatsapp_verify_token
    if (
        hub_mode == "subscribe"
        and expected
        and hub_verify_token is not None
        and hmac.compare_digest(hub_verify_token, expected)
        and hub_challenge is not None
    ):
        return PlainTextResponse(hub_challenge)
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Webhook verification failed.")


@router.post("/webhook", status_code=status.HTTP_200_OK, summary="Receive WhatsApp button taps and replies")
async def receive_webhook(
    request: Request,
    db: Session = Depends(get_request_db),
) -> dict[str, object]:
    settings = request.app.state.settings
    if not settings.whatsapp_app_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="WhatsApp webhook is not configured.",
        )

    raw_body = await request.body()
    if not verify_webhook_signature(
        settings.whatsapp_app_secret,
        raw_body,
        request.headers.get("x-hub-signature-256"),
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid signature.")

    try:
        body = json.loads(raw_body)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Malformed payload.") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Malformed payload.")

    processed = 0
    for reply in extract_inbound_replies(body):
        if handle_inbound_reply(db, settings, reply):
            processed += 1
    return {"received": True, "processed": processed}
