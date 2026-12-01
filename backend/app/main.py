import logging
import time
from datetime import datetime, timezone
from uuid import UUID

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.security import create_access_token, decode_access_token
from app.middleware.auth import COOKIE_NAME
from app.models.models import Lab, User, UserRole
from app.routers.auth import _set_auth_cookies

from app.routers import admin, antibodies, audit, auth, auth_providers, bootstrap, cocktail_documents, cocktails, demo, internal, lots, lot_requests, orders, reports, scan, search, sso, storage, stripe_webhook, vials, labs, documents, fluorochromes, tickets

# ── Structured JSON logging ──────────────────────────────────────────────

logger = logging.getLogger("labaid")


class JSONFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        import json
        log = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info and record.exc_info[0]:
            log["exception"] = self.formatException(record.exc_info)
        return json.dumps(log)


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JSONFormatter())
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    # Reduce noise from third-party libs
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("botocore").setLevel(logging.WARNING)
    logging.getLogger("boto3").setLevel(logging.WARNING)


configure_logging()


# ── Paths exempt from suspension / CSRF ──────────────────────────────────

_SUSPENSION_EXEMPT = {
    "/api/auth/login",
    "/api/auth/logout",
    "/api/auth/change-password",
    "/api/auth/me",
    "/api/auth/setup",
    "/api/auth/signup",
    "/api/auth/accept-invite",
    "/api/auth/impersonate",
    "/api/auth/end-impersonate",
    "/api/demo/try",
    "/api/demo/login",
    "/api/auth/sso/callback",
    "/api/stripe/webhook",
    "/api/stripe/events/cleanup",
    "/api/internal/stripe-cleanup",
    "/api/internal/reconcile-subscriptions",
    "/api/labs/billing/checkout",
    "/api/labs/billing/portal",
    "/api/labs/billing/invoice",
    "/api/health",
}


def _extract_token(request: Request) -> str | None:
    """Extract JWT from Authorization header or HttpOnly cookie."""
    auth_header = request.headers.get("authorization", "")
    if auth_header.startswith("Bearer "):
        return auth_header[7:]
    return request.cookies.get(COOKIE_NAME)


def _is_cookie_auth(request: Request) -> bool:
    """True if the request is authenticated via cookie (not Bearer header)."""
    auth_header = request.headers.get("authorization", "")
    return not auth_header.startswith("Bearer ") and COOKIE_NAME in request.cookies


# ── Middleware ────────────────────────────────────────────────────────────


class SlidingWindowMiddleware(BaseHTTPMiddleware):
    """Extend session by reissuing JWT cookie when past 50% of lifetime."""

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)

        if not _is_cookie_auth(request):
            return response

        token = request.cookies.get(COOKIE_NAME)
        if not token:
            return response

        payload = decode_access_token(token)
        if not payload:
            return response

        exp = payload.get("exp")
        if not exp:
            return response

        total_lifetime = settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60
        remaining = exp - time.time()

        # Reissue if past 50% of lifetime (skip demo sessions — they have fixed expiry)
        if remaining < total_lifetime * 0.5 and not payload.get("is_demo"):
            user_id = payload.get("sub")
            if user_id:
                db = SessionLocal()
                try:
                    user = db.query(User).filter(User.id == UUID(user_id)).first()
                    if not user or not user.is_active:
                        return response
                    fresh_role = user.role.value if user.role else payload.get("role")
                    fresh_lab_id = str(user.lab_id) if user.lab_id else payload.get("lab_id")
                finally:
                    db.close()
            else:
                fresh_role = payload.get("role")
                fresh_lab_id = payload.get("lab_id")

            new_token = create_access_token({
                "sub": payload["sub"],
                "lab_id": fresh_lab_id,
                "role": fresh_role,
                "impersonating": payload.get("impersonating"),
            })
            _set_auth_cookies(response, new_token)

        return response


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Add security headers and cache-control to all responses."""

    # GET endpoints that carry cacheable list data (revalidate on every request)
    _CACHEABLE = {"/api/antibodies/", "/api/fluorochromes/", "/api/storage/units", "/api/lots/"}
    # Endpoints that must never be cached
    _NO_STORE = {"/api/auth/login", "/api/auth/me", "/api/auth/setup", "/api/auth/signup"}
    _FRONTEND_CSP = (
        "default-src 'self'; script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; img-src 'self' data: https:; "
        "connect-src 'self' https://*.labaid.io; frame-ancestors 'none'"
    )

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["X-XSS-Protection"] = "1; mode=block"
        if settings.COOKIE_SECURE:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

        path = request.url.path
        if not path.startswith("/api"):
            # Frontend pages and static assets
            response.headers["Content-Security-Policy"] = self._FRONTEND_CSP
            response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
            if path.startswith("/assets/"):
                response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            elif path.startswith("/screenshots/"):
                response.headers["Cache-Control"] = "public, max-age=2592000"
            else:
                response.headers.setdefault("Cache-Control", "no-cache")
            return response

        response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"

        # Cache-control: allow conditional caching for list endpoints, no-store for auth
        if request.method != "GET" or path in self._NO_STORE:
            response.headers.setdefault("Cache-Control", "no-store")
        elif path in self._CACHEABLE:
            response.headers.setdefault("Cache-Control", "no-cache")
        else:
            response.headers.setdefault("Cache-Control", "no-store")

        return response


from app.core.cache import suspension_cache as _suspension_cache, SUSPENSION_TTL as _SUSPENSION_TTL, stripe_verify_cache as _stripe_verify_cache


def _stripe_says_active(lab_id_str: str, subscription_id: str) -> bool | None:
    """Check Stripe to verify a subscription is truly cancelled.
    Returns True if Stripe says active, False if cancelled, None on error (fail-closed)."""
    now = time.time()
    cached = _stripe_verify_cache.get(lab_id_str)
    if cached and (now - cached[1]) < _SUSPENSION_TTL:
        return not cached[0]
    try:
        from app.services.stripe_service import get_stripe_client
        client = get_stripe_client()
        sub = client.subscriptions.retrieve(subscription_id)
        is_blocked = sub.status in ("canceled", "unpaid", "incomplete_expired")
        _stripe_verify_cache[lab_id_str] = (is_blocked, now)
        if not is_blocked:
            _suspension_cache.pop(lab_id_str, None)
        return not is_blocked
    except Exception:
        return None


class TrustedProxyMiddleware:
    """Set the client IP from X-Forwarded-For, trusting only the last `hops` entries.

    Each proxy appends the address it received the request from, so the entry
    `hops` from the right is the real client. Anything to its left was sent by
    the client and is ignored.
    """

    def __init__(self, app, hops: int) -> None:
        self.app = app
        self.hops = hops

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            forwarded = b",".join(v for k, v in scope["headers"] if k == b"x-forwarded-for")
            hosts = [h.strip() for h in forwarded.decode("latin-1").split(",") if h.strip()]
            if len(hosts) >= self.hops:
                scope = {**scope, "client": (hosts[-self.hops], 0)}
        await self.app(scope, receive, send)


class LabSuspensionMiddleware(BaseHTTPMiddleware):
    """Block write operations for suspended labs. Read-only access is preserved."""

    async def dispatch(self, request: Request, call_next):
        if request.method in ("GET", "HEAD", "OPTIONS"):
            return await call_next(request)

        if request.url.path in _SUSPENSION_EXEMPT:
            return await call_next(request)

        token = _extract_token(request)
        if not token:
            return await call_next(request)

        payload = decode_access_token(token)
        if not payload:
            return await call_next(request)

        if payload.get("role") == UserRole.SUPER_ADMIN.value:
            return await call_next(request)

        lab_id_str = payload.get("lab_id")
        if not lab_id_str:
            return await call_next(request)

        # Check TTL cache first
        now = time.time()
        cached = _suspension_cache.get(lab_id_str)
        if cached and (now - cached[3]) < _SUSPENSION_TTL:
            is_active, billing_status, trial_ends_at = cached[0], cached[1], cached[2]
            stripe_subscription_id = cached[4] if len(cached) > 4 else None
        else:
            try:
                lab_uuid = UUID(lab_id_str)
            except (ValueError, AttributeError):
                return await call_next(request)
            db = SessionLocal()
            try:
                lab = db.query(Lab).filter(Lab.id == lab_uuid).first()
                is_active = lab.is_active if lab else True
                billing_status = lab.billing_status if lab else None
                trial_ends_at = lab.trial_ends_at if lab else None
                stripe_subscription_id = lab.stripe_subscription_id if lab else None
            finally:
                db.close()
            _suspension_cache[lab_id_str] = (is_active, billing_status, trial_ends_at, now, stripe_subscription_id)

        if not is_active:
            if not (stripe_subscription_id and _stripe_says_active(lab_id_str, stripe_subscription_id)):
                return JSONResponse(
                    status_code=403,
                    content={"detail": "Lab is suspended. Read-only access only."},
                )

        if billing_status == "trial" and trial_ends_at:
            # SQLite returns naive datetimes; treat as UTC for comparison
            trial_aware = trial_ends_at if trial_ends_at.tzinfo else trial_ends_at.replace(tzinfo=timezone.utc)
            if trial_aware < datetime.now(timezone.utc):
                if not (stripe_subscription_id and _stripe_says_active(lab_id_str, stripe_subscription_id)):
                    return JSONResponse(
                        status_code=403,
                        content={"detail": "Your free trial has expired. Subscribe to continue."},
                    )

        return await call_next(request)


# ── App setup ─────────────────────────────────────────────────────────────

from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from app.routers.auth import limiter

_docs_kwargs = {}
if settings.is_production:
    _docs_kwargs = {"docs_url": None, "redoc_url": None, "openapi_url": None}
app = FastAPI(title="LabAid - Flow Cytometry Inventory", version="1.0.0", **_docs_kwargs)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# Google Cloud Error Reporting (enabled when GCP_PROJECT is set). Remove after the Render cutover.
if settings.GCP_PROJECT:
    try:
        from google.cloud import error_reporting
        _error_client = error_reporting.Client(project=settings.GCP_PROJECT)

        @app.exception_handler(Exception)
        async def gcp_error_handler(request: Request, exc: Exception):
            _error_client.report_exception()
            logger.exception("Unhandled exception: %s %s", request.method, request.url.path)
            return JSONResponse(status_code=500, content={"detail": "Internal server error"})

        logger.info("Google Cloud Error Reporting enabled for project: %s", settings.GCP_PROJECT)
    except ImportError:
        logger.warning("google-cloud-error-reporting not installed; GCP_PROJECT is set but reporting is disabled")
    except Exception:
        logger.warning("Google Cloud Error Reporting could not be initialized (missing credentials?)")

# Middleware order: outermost runs first
# SecurityHeaders → SlidingWindow → Suspension → CORS
# CSRF protection relies on SameSite=lax cookies (the auth cookie is named
# __session, a holdover from Firebase Hosting which stripped all other cookies).
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(SlidingWindowMiddleware)
app.add_middleware(LabSuspensionMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.CORS_ORIGINS.split(",")],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept"],
    expose_headers=["Content-Disposition"],
)
if settings.PROXY_HOPS:
    app.add_middleware(TrustedProxyMiddleware, hops=settings.PROXY_HOPS)

app.include_router(auth.router)
app.include_router(auth_providers.router)
app.include_router(auth_providers.discover_router)
app.include_router(bootstrap.router)
app.include_router(labs.router)
app.include_router(antibodies.router)
app.include_router(lots.router)
app.include_router(vials.router)
app.include_router(storage.router)
app.include_router(scan.router)
app.include_router(audit.router)
app.include_router(documents.router)
app.include_router(fluorochromes.router)
app.include_router(tickets.router)
app.include_router(search.router)
app.include_router(lot_requests.router)
app.include_router(orders.router)
app.include_router(reports.router)
app.include_router(cocktails.router)
app.include_router(cocktail_documents.router)
app.include_router(sso.router)
app.include_router(admin.router)
app.include_router(stripe_webhook.router)
app.include_router(internal.router)
app.include_router(demo.router)


@app.get("/api/health")
def health():
    checks: dict = {}

    # Database connectivity + ORM schema validation
    # Queries core models via the ORM so any mismatch between
    # SQLAlchemy model definitions and actual DB schema is caught.
    from app.models.models import Antibody, AuditLog, CocktailLot, Lot, Vial

    db = SessionLocal()
    try:
        for model in (Lab, Antibody, Lot, Vial, AuditLog, CocktailLot):
            db.query(model).first()
        checks["database"] = "ok"
    except Exception as e:
        checks["database"] = f"error: {type(e).__name__}"
    finally:
        db.close()

    # Object storage connectivity
    from app.services.object_storage import object_storage

    if object_storage.enabled:
        try:
            object_storage._client.head_bucket(Bucket=object_storage._bucket)
            checks["storage"] = "ok"
        except Exception:
            checks["storage"] = "error"
    else:
        checks["storage"] = "disabled"

    overall = "ok" if all(v == "ok" or v == "disabled" for v in checks.values()) else "degraded"
    return {"status": overall, "checks": checks}


# ── Frontend (built Vite app, served when FRONTEND_DIST_DIR is set) ─────────


def mount_frontend(app: FastAPI, dist_dir: str) -> None:
    """Serve the built SPA: `/` is the landing page, `/x` serves `x` or `x.html`,
    and any other non-API path falls back to app.html (mirrors firebase.json)."""
    from pathlib import Path

    from fastapi import HTTPException
    from fastapi.responses import FileResponse

    dist = Path(dist_dir).resolve()

    @app.api_route("/{full_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    def serve_frontend(full_path: str):
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")
        if not full_path:
            return FileResponse(dist / "index.html")
        candidate = (dist / full_path).resolve()
        if candidate != dist and candidate.is_relative_to(dist):
            if candidate.is_file():
                return FileResponse(candidate)
            html = candidate.with_name(candidate.name + ".html")
            if html.is_relative_to(dist) and html.is_file():
                return FileResponse(html)
        return FileResponse(dist / "app.html")


if settings.FRONTEND_DIST_DIR:
    mount_frontend(app, settings.FRONTEND_DIST_DIR)
