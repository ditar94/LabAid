"""FastAPI app: middleware (security headers, lab suspension), routers and the built frontend."""

import logging
import os
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.security import create_access_token, decode_access_token
from app.middleware.auth import COOKIE_NAME, session_is_current
from app.models.models import Lab, User, UserRole
from app.routers.auth import _set_auth_cookies

from app.routers import admin, antibodies, audit, auth, auth_providers, bootstrap, cocktail_documents, cocktails, demo, internal, lots, lot_requests, order_documents, orders, reports, scan, search, sso, storage, stripe_webhook, supplies, vials, labs, documents, fluorochromes, tickets
from app.routers import billing_support, organizations, stock_count, super_admins

# ── Structured JSON logging ──────────────────────────────────────────────


class JSONFormatter(logging.Formatter):
    """Formats each log line as one JSON object, so Render's log search can filter by level and logger."""
    def format(self, record: logging.LogRecord) -> str:
        """One JSON line with the UTC time, level, logger, message and any traceback."""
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
    """Send all logs to stdout as JSON at INFO level, and quiet the request log and the R2
    (boto) client, which would drown out the app's own lines.
    """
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
        """Reissue the session cookie with a fresh expiry once it is past half its lifetime."""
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
            if not user_id:
                return response
            db = SessionLocal()
            try:
                user = db.query(User).filter(User.id == UUID(user_id)).first()
                if not user or not user.is_active:
                    return response
                login_user = db.get(User, user.primary_user_id) if user.primary_user_id else user
                # Never renew a session that was signed out or ended; the
                # renewed token would otherwise bring it back.
                if not login_user or not session_is_current(db, payload, login_user):
                    return response
                fresh_role = user.role.value if user.role else payload.get("role")
                fresh_lab_id = str(user.lab_id) if user.lab_id else payload.get("lab_id")
            finally:
                db.close()

            new_token = create_access_token({
                "sub": payload["sub"],
                "lab_id": fresh_lab_id,
                "role": fresh_role,
                "impersonating": payload.get("impersonating"),
                "sid": payload["sid"],
                "auth_time": payload["auth_time"],
            })
            _set_auth_cookies(response, new_token)

        return response


class SameOriginWriteMiddleware(BaseHTTPMiddleware):
    """Refuse cookie-authenticated writes that a browser sent from another site.

    SameSite=lax keeps the session cookie off cross-site POSTs, but not off
    requests from sibling subdomains, which count as the same site. Browsers
    send Origin (or at least Referer) on every write, so a write carrying the
    session cookie must come from the app itself or a configured frontend
    origin. Requests without either header (API clients, scripts) and
    bearer-token requests aren't affected, since a browser can't be tricked
    into sending a bearer token.
    """

    _SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

    def __init__(self, app, allowed_origins: list[str]) -> None:
        super().__init__(app)
        self.allowed_hosts = {urlsplit(o.strip()).netloc for o in allowed_origins if o.strip()}

    async def dispatch(self, request: Request, call_next):
        """Refuse a cookie-signed write whose Origin or Referer names another site.

        Reads and bearer-token calls pass, since a forged cross-site request can only ride
        on the cookie. A request with neither header passes too; SameSite=lax cookies cover
        that case.
        """
        if request.method in self._SAFE_METHODS or not _is_cookie_auth(request):
            return await call_next(request)
        source = request.headers.get("origin") or request.headers.get("referer")
        if source:
            host = urlsplit(source).netloc
            if host != request.headers.get("host") and host not in self.allowed_hosts:
                return JSONResponse(status_code=403, content={"detail": "Request blocked: it came from another site."})
        return await call_next(request)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Add security headers and cache-control to all responses."""

    # GET endpoints that carry cacheable list data (revalidate on every request)
    _CACHEABLE = {"/api/antibodies/", "/api/fluorochromes/", "/api/storage/units", "/api/lots/"}
    # Endpoints that must never be cached
    _NO_STORE = {"/api/auth/login", "/api/auth/me", "/api/auth/setup", "/api/auth/signup"}
    _CSP_COMMON = (
        "default-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; img-src 'self' data: https:; "
        "frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'"
    )
    _CONNECT = "connect-src 'self' https://*.labaid.io"
    # The app runs no inline script, so an injected <script> can't run there.
    # 'wasm-unsafe-eval' lets the camera barcode reader compile its own
    # WebAssembly file; it doesn't allow eval() of JavaScript.
    _APP_CSP = f"{_CSP_COMMON}; {_CONNECT}; script-src 'self' 'wasm-unsafe-eval'"
    # The public marketing pages use inline onclick handlers, and hold no data. They also
    # load Cloudflare Web Analytics' cookieless beacon, which counts homepage visits:
    # labaid.io's DNS isn't proxied by Cloudflare, so Cloudflare sees no traffic otherwise.
    # The app pages don't load it.
    _MARKETING_CSP = (
        f"{_CSP_COMMON}; {_CONNECT} https://cloudflareinsights.com; "
        "script-src 'self' 'unsafe-inline' https://static.cloudflareinsights.com"
    )
    _MARKETING_PAGES = {"/", "/index.html", "/about", "/about.html", "/pricing", "/pricing.html"}

    async def dispatch(self, request: Request, call_next):
        """Add the browser security headers to every response, plus the page CSP and cache
        rules.

        The app and the marketing pages get different script rules (see the class
        constants); hashed build assets are cached for a year, and API responses get a CSP
        that allows nothing, since they are never rendered as pages.
        """
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        # "0" turns off the legacy XSS auditor, which could itself be abused
        # to blank out parts of a page; the CSP is the protection now.
        response.headers["X-XSS-Protection"] = "0"
        response.headers["Permissions-Policy"] = (
            "camera=(self), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()"
        )
        if settings.COOKIE_SECURE:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

        path = request.url.path
        if not path.startswith("/api"):
            # Frontend pages and static assets
            csp = self._MARKETING_CSP if path in self._MARKETING_PAGES else self._APP_CSP
            response.headers["Content-Security-Policy"] = csp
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
        """Refuse writes when the lab, or the lab paying for it, is suspended, cancelled or past its trial."""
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
                # A sister site runs on the subscription of the lab that pays for it.
                payer = db.get(Lab, lab.billed_with_lab_id) if lab and lab.billed_with_lab_id else None
                billing = payer or lab
                is_active = (lab.is_active and (payer is None or payer.is_active)) if lab else True
                billing_status = billing.billing_status if billing else None
                trial_ends_at = billing.trial_ends_at if billing else None
                stripe_subscription_id = billing.stripe_subscription_id if billing else None
                if billing and (lab.suspended_by_admin or billing.suspended_by_admin):
                    # The Stripe check below only covers a missed webhook; it
                    # must never lift a super admin's suspension.
                    stripe_subscription_id = None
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

# Middleware, in the order added (Starlette runs the last one added outermost):
# SameOriginWrite → SecurityHeaders → SlidingWindow → Suspension → CORS
# CSRF protection is SameSite=lax cookies plus SameOriginWriteMiddleware's
# Origin check (the auth cookie is named __session, a name kept from the old
# Firebase Hosting setup, which stripped every other cookie).
app.add_middleware(SameOriginWriteMiddleware, allowed_origins=[*settings.CORS_ORIGINS.split(","), settings.APP_URL])
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(SlidingWindowMiddleware)
app.add_middleware(LabSuspensionMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.CORS_ORIGINS.split(",")],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept"],
    expose_headers=["Content-Disposition", "X-Open-Check"],
)
if settings.PROXY_HOPS:
    app.add_middleware(TrustedProxyMiddleware, hops=settings.PROXY_HOPS)

app.include_router(auth.router)
app.include_router(auth_providers.router)
app.include_router(auth_providers.discover_router)
app.include_router(bootstrap.router)
app.include_router(labs.router)
app.include_router(billing_support.router)
app.include_router(organizations.router)
app.include_router(antibodies.router)
app.include_router(lots.router)
app.include_router(stock_count.router)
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
app.include_router(supplies.router)
app.include_router(reports.router)
app.include_router(cocktails.router)
app.include_router(cocktail_documents.router)
app.include_router(order_documents.router)
app.include_router(sso.router)
app.include_router(admin.router)
app.include_router(super_admins.router)
app.include_router(stripe_webhook.router)
app.include_router(internal.router)
app.include_router(demo.router)


@app.get("/api/health")
def health():
    """Report whether the database and file storage respond, and which commit is running.

    The deploy pipeline polls this after each release and rolls back when it isn't ok.
    Querying each core model catches a model that no longer matches the database schema,
    which a bare connection test would miss.
    """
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
    # Render sets RENDER_GIT_COMMIT at runtime. The deploy pipeline polls for
    # it to know when staging or production is serving the commit it tested.
    return {"status": overall, "checks": checks, "commit": os.environ.get("RENDER_GIT_COMMIT")}


# ── Frontend (built Vite app, served when FRONTEND_DIST_DIR is set) ─────────


def mount_frontend(app: FastAPI, dist_dir: str) -> None:
    """Serve the built SPA: `/` is the landing page, `/x` serves `x` or `x.html`,
    and any other non-API path falls back to app.html."""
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
