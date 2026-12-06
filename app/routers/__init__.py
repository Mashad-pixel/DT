"""API routers package."""

from app.routers.auth import router as auth_router
from app.routers.donors import router as donors_router
from app.routers.hospitals import router as hospitals_router
from app.routers.platform import router as platform_router
from app.routers.public_hub import router as public_hub_router
from app.routers.requests import router as requests_router
from app.routers.whatsapp import router as whatsapp_router

__all__ = [
    "auth_router",
    "donors_router",
    "hospitals_router",
    "platform_router",
    "public_hub_router",
    "requests_router",
    "whatsapp_router",
]
