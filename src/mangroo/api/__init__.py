"""HTTP API service layer with FastAPI optional support and stdlib fallback."""

from mangroo.api.server import (
    FASTAPI_AVAILABLE,
    MangrooService,
    create_app,
    create_stdlib_server,
)

__all__ = [
    "FASTAPI_AVAILABLE",
    "MangrooService",
    "create_app",
    "create_stdlib_server",
]
