from fastapi import APIRouter

# Use direct relative import
from .auth.router import router as auth_router
from .auth.api_keys import router as api_keys_router  # ADR-054
from .auth.device import router as device_auth_router  # ADR-055
from .auth.gdrive import router as gdrive_auth_router  # Google Drive OAuth
from .app_meta import router as app_meta_router  # ADR-074 branded-app discovery

api_router = APIRouter(prefix="/v1")

api_router.include_router(auth_router)
# app_meta_router → ``/v1/app`` (public: name, theme, allowed upload doors)
api_router.include_router(app_meta_router)
# api_keys_router carries its own ``/auth/api-keys`` prefix → final
# routes are ``/v1/auth/api-keys/...``.
api_router.include_router(api_keys_router)
# device_auth_router → ``/v1/auth/device/...``
api_router.include_router(device_auth_router)
# gdrive_auth_router → ``/v1/auth/gdrive/...``
api_router.include_router(gdrive_auth_router)