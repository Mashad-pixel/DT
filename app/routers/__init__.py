"""API routers package."""

from app.routers.auth import router as auth_router
from app.routers.donors import router as donors_router
from app.routers.hospitals import router as hospitals_router
from app.routers.requests import router as requests_router

__all__ = ["auth_router", "donors_router", "hospitals_router", "requests_router"]
