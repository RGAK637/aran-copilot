"""FastAPI routers, server-authoritative auth, and API schemas for AranPay."""

from app.api.auth import AuthService, PrincipalRecord, default_demo_principals
from app.api.routes_governance import router as governance_router
from app.api.routes_ops import router as ops_router

__all__ = [
    "AuthService",
    "PrincipalRecord",
    "default_demo_principals",
    "governance_router",
    "ops_router",
]
