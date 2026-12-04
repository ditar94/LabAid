"""App settings read from environment variables (database, auth, Stripe, email, storage)."""

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """Every setting can be overridden by an environment variable of the same name."""
    DATABASE_URL: str = "postgresql://labaid:labaid@localhost:5432/labaid"
    DATABASE_URL_MIGRATE: str | None = None  # Alembic uses this if set, falls back to DATABASE_URL
    SECRET_KEY: str = "change-me-in-production-use-a-real-secret"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 240  # 4 hours
    # A session is renewed while in use, but never lasts longer than this
    # after the person signed in (about one long lab shift).
    SESSION_MAX_HOURS: int = 12

    # CORS
    CORS_ORIGINS: str = "http://localhost:5173"

    # Database pool
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 10
    DB_POOL_TIMEOUT: int = 30
    DB_POOL_RECYCLE: int = 1800

    # Object Storage (S3-compatible)
    S3_ENDPOINT_URL: str | None = None
    S3_ACCESS_KEY: str | None = None
    S3_SECRET_KEY: str | None = None
    S3_BUCKET: str = "labaid-documents"
    S3_REGION: str = "us-east-1"
    S3_USE_PATH_STYLE: bool = True
    S3_OBJECT_TAGGING: bool = True  # Cloudflare R2 does not support object tags

    # Server
    PORT: int = 8000
    # Number of reverse proxies in front of the app that append to
    # X-Forwarded-For (1 on Render). 0 uses the direct peer address.
    PROXY_HOPS: int = 0

    # Cookie settings
    COOKIE_SECURE: bool = False  # Set True in production (requires HTTPS)
    COOKIE_DOMAIN: str | None = None  # Set to your domain in production
    COOKIE_SAMESITE: str = "lax"

    # File upload limits
    MAX_UPLOAD_SIZE_MB: int = 50

    # "development" (default), "staging" or "production". Anything other than
    # development turns on production safety checks and hides the API docs.
    ENVIRONMENT: str = "development"

    # Built frontend (Vite dist) served by the backend when set
    FRONTEND_DIST_DIR: str | None = None

    # Key used to encrypt SSO client secrets stored in the database
    SSO_SECRET_KEY: str | None = None

    # Inbox that receives support-ticket notifications
    ADMIN_EMAIL: str | None = None

    # Email-based account invitations (Resend)
    EMAIL_BACKEND: str = "console"  # "console" or "resend"
    RESEND_API_KEY: str | None = None
    APP_URL: str = "http://localhost:5173"

    # Stripe billing
    STRIPE_SECRET_KEY: str | None = None
    STRIPE_WEBHOOK_SECRET: str | None = None
    STRIPE_PRICE_ID: str | None = None  # Standard, billed yearly
    STRIPE_MONTHLY_PRICE_ID: str | None = None  # Standard, billed monthly (card only)
    STRIPE_ENTERPRISE_PRICE_ID: str | None = None
    STRIPE_SITE_PRICE_ID: str | None = None  # Each extra site, billed yearly
    STRIPE_SITE_MONTHLY_PRICE_ID: str | None = None  # Each extra site on a monthly plan
    STRIPE_CHECK_ADDRESS: str | None = None

    # Shared secret that scheduled jobs send to /api/internal/* endpoints
    INTERNAL_CRON_SECRET: str | None = None

    # Demo environment
    DEMO_SEND_EMAIL: bool = False  # True on staging/prod to email magic links
    # Requests beyond the existing demo labs create new ones up to this many,
    # and only then join the waitlist.
    DEMO_POOL_MAX: int = 25

    class Config:
        env_file = ".env"

    @property
    def is_production(self) -> bool:
        """True everywhere except local development, including staging.

        Startup refuses a default SECRET_KEY or insecure cookies when this is true, and
        main.py hides the API docs, so staging is held to production's rules.
        """
        return self.ENVIRONMENT != "development"


settings = Settings()

_DEFAULT_SECRET = "change-me-in-production-use-a-real-secret"
if settings.is_production:
    if settings.SECRET_KEY == _DEFAULT_SECRET:
        raise RuntimeError(
            "SECRET_KEY is still the default value. "
            "Set a real secret via the SECRET_KEY environment variable."
        )
    if not settings.COOKIE_SECURE:
        raise RuntimeError(
            "COOKIE_SECURE must be True in production. "
            "Set COOKIE_SECURE=True via environment variable."
        )
