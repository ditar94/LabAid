"""Tests for running on Render: encrypted SSO secrets, the cron secret, security headers,
the trusted proxy, serving the built frontend, R2 object tags, and the least-privilege
database user.
"""

import importlib.util
import uuid
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from app.core.config import settings
from app.models.models import AuthProviderType, LabAuthProvider
from app.services.oidc_service import resolve_secret, store_secret


def _provider(config):
    """An unsaved Microsoft SSO provider with the given config."""
    return LabAuthProvider(
        id=uuid.uuid4(), lab_id=uuid.uuid4(),
        provider_type=AuthProviderType.OIDC_MICROSOFT, config=config,
    )


class TestSsoSecretEncryption:
    """SSO client secrets are stored encrypted, can't be read with the wrong key, and older
    plain secrets still work.
    """
    def test_round_trip(self):
        with patch.object(settings, "SSO_SECRET_KEY", "k" * 40):
            ref = store_secret("lab", "oidc_microsoft", "my-client-secret")
            assert ref.startswith("enc:v1:")
            assert "my-client-secret" not in ref
            assert resolve_secret(_provider({"client_secret_ref": ref})) == "my-client-secret"

    def test_store_without_key_raises(self):
        with patch.object(settings, "SSO_SECRET_KEY", None):
            with pytest.raises(ValueError):
                store_secret("lab", "oidc_microsoft", "x")

    def test_wrong_key_returns_none(self):
        with patch.object(settings, "SSO_SECRET_KEY", "key-one"):
            ref = store_secret("lab", "oidc_microsoft", "secret")
        with patch.object(settings, "SSO_SECRET_KEY", "key-two"):
            assert resolve_secret(_provider({"client_secret_ref": ref})) is None

    def test_legacy_secret_manager_ref_is_not_resolved(self):
        assert resolve_secret(_provider({"client_secret_ref": "projects/p/secrets/s/versions/1"})) is None

    def test_plain_secret_still_supported(self):
        assert resolve_secret(_provider({"client_secret": "plain"})) == "plain"


class TestInternalCronSecret:
    """The internal cron endpoints run only with the right shared secret, and are off when none is set."""
    def test_disabled_without_secret(self, client):
        with patch.object(settings, "INTERNAL_CRON_SECRET", None):
            res = client.post("/api/internal/stripe-cleanup", headers={"Authorization": "Bearer x"})
        assert res.status_code == 403

    def test_wrong_secret_rejected(self, client):
        with patch.object(settings, "INTERNAL_CRON_SECRET", "right-secret"):
            res = client.post("/api/internal/stripe-cleanup", headers={"Authorization": "Bearer wrong"})
        assert res.status_code == 401

    def test_missing_header_rejected(self, client):
        with patch.object(settings, "INTERNAL_CRON_SECRET", "right-secret"):
            res = client.post("/api/internal/stripe-cleanup")
        assert res.status_code == 401

    def test_correct_secret_runs_cleanup(self, client):
        with patch.object(settings, "INTERNAL_CRON_SECRET", "right-secret"):
            res = client.post("/api/internal/stripe-cleanup", headers={"Authorization": "Bearer right-secret"})
        assert res.status_code == 200
        assert res.json() == {"deleted": 0}


class TestSecurityHeaders:
    """API responses keep the strict Content Security Policy."""
    def test_api_keeps_strict_csp(self, client):
        res = client.get("/api/health")
        assert res.headers["Content-Security-Policy"] == "default-src 'none'; frame-ancestors 'none'"


class TestTrustedProxyMiddleware:
    """The client IP is taken from the entry Render's proxy appended, never from entries the
    client sent, so rate limits can't be dodged.
    """
    @staticmethod
    def _client_seen(hops, forwarded):
        """The client address the app sees for a request with the given forwarded headers,
        behind `hops` proxies.
        """
        import asyncio
        from app.main import TrustedProxyMiddleware

        seen = {}

        async def app(scope, receive, send):
            seen["client"] = scope["client"]

        headers = [(b"x-forwarded-for", v.encode()) for v in forwarded]
        scope = {"type": "http", "client": ("10.0.0.5", 1234), "headers": headers}
        asyncio.run(TrustedProxyMiddleware(app, hops=hops)(scope, None, None))
        return seen["client"][0]

    def test_uses_entry_appended_by_proxy(self):
        assert self._client_seen(1, ["203.0.113.7"]) == "203.0.113.7"

    def test_ignores_client_supplied_entries(self):
        assert self._client_seen(1, ["1.2.3.4, 5.6.7.8, 203.0.113.7"]) == "203.0.113.7"

    def test_multiple_headers_are_combined(self):
        assert self._client_seen(1, ["1.2.3.4", "203.0.113.7"]) == "203.0.113.7"

    def test_two_hops(self):
        assert self._client_seen(2, ["1.2.3.4, 203.0.113.7, 10.1.1.1"]) == "203.0.113.7"

    def test_too_few_entries_keeps_peer(self):
        assert self._client_seen(2, ["203.0.113.7"]) == "10.0.0.5"

    def test_no_header_keeps_peer(self):
        assert self._client_seen(1, []) == "10.0.0.5"


@pytest.fixture()
def frontend_client(tmp_path):
    """A test app serving a fake built frontend from a temporary folder."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.main import SecurityHeadersMiddleware, mount_frontend

    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "screenshots").mkdir()
    (dist / "index.html").write_text("landing")
    (dist / "app.html").write_text("spa")
    (dist / "pricing.html").write_text("pricing")
    (dist / "about.html").write_text("about")
    (dist / "robots.txt").write_text("robots")
    (dist / "assets" / "main.js").write_text("js")
    (dist / "screenshots" / "shot.png").write_bytes(b"png")
    (tmp_path / "dist.html").write_text("outside")
    (tmp_path / "secret.txt").write_text("outside")

    app = FastAPI()
    app.add_middleware(SecurityHeadersMiddleware)

    @app.get("/api/ping")
    def ping():
        return {"ok": True}

    mount_frontend(app, str(dist))
    return TestClient(app)


class TestFrontendRoute:
    """Serving the built frontend: real files, the app for other paths, never for /api or
    outside the build folder.
    """
    @pytest.mark.parametrize("path,body", [
        ("/", "landing"),
        ("/pricing", "pricing"),
        ("/about", "about"),
        ("/app", "spa"),
        ("/robots.txt", "robots"),
        ("/assets/main.js", "js"),
        ("/dashboard", "spa"),
        ("/inventory/123/lots", "spa"),
        ("/assets/missing.js", "spa"),
    ])
    def test_serves_files_and_falls_back_to_app(self, frontend_client, path, body):
        res = frontend_client.get(path)
        assert res.status_code == 200
        assert res.text == body

    @pytest.mark.parametrize("path", ["/api", "/api/", "/api/unknown", "/api/auth/nope"])
    def test_api_paths_are_not_served_the_spa(self, frontend_client, path):
        res = frontend_client.get(path)
        assert res.status_code == 404
        assert res.json() == {"detail": "Not Found"}

    def test_api_routes_still_work(self, frontend_client):
        assert frontend_client.get("/api/ping").json() == {"ok": True}

    @pytest.mark.parametrize("path", [
        "/../secret.txt", "/%2e%2e/secret.txt", "/assets/../../secret.txt", "/.", "/assets/..", "/%2e",
    ])
    def test_never_serves_files_outside_dist(self, frontend_client, path):
        res = frontend_client.get(path)
        assert res.status_code == 200
        assert res.text in ("spa", "landing")

    def test_head_requests_are_allowed(self, frontend_client):
        assert frontend_client.head("/dashboard").status_code == 200


class TestFrontendHeaders:
    """Caching and CSP headers for pages, hashed assets and screenshots."""
    def test_pages_get_frontend_csp_and_no_cache(self, frontend_client):
        res = frontend_client.get("/dashboard")
        assert "default-src 'self'" in res.headers["Content-Security-Policy"]
        assert "frame-ancestors 'none'" in res.headers["Content-Security-Policy"]
        assert res.headers["Cross-Origin-Opener-Policy"] == "same-origin"
        assert res.headers["X-Frame-Options"] == "DENY"
        assert res.headers["Cache-Control"] == "no-cache"

    def test_hashed_assets_are_immutable(self, frontend_client):
        assert frontend_client.get("/assets/main.js").headers["Cache-Control"] == "public, max-age=31536000, immutable"

    def test_screenshots_cache_for_30_days(self, frontend_client):
        assert frontend_client.get("/screenshots/shot.png").headers["Cache-Control"] == "public, max-age=2592000"

    def test_api_keeps_strict_headers(self, frontend_client):
        res = frontend_client.get("/api/ping")
        assert res.headers["Content-Security-Policy"] == "default-src 'none'; frame-ancestors 'none'"
        assert res.headers["Cache-Control"] == "no-store"
        assert "Cross-Origin-Opener-Policy" not in res.headers


class TestIsProduction:
    """Which ENVIRONMENT values count as production."""
    @pytest.mark.parametrize("environment,expected", [
        ("development", False),
        ("staging", True),
        ("production", True),
    ])
    def test_matrix(self, environment, expected):
        from app.core.config import Settings
        s = Settings(_env_file=None, ENVIRONMENT=environment)
        assert s.is_production is expected


class TestObjectTagging:
    """Tags on uploaded files in R2 are sent only when tagging is turned on."""
    @staticmethod
    def _service():
        """An object storage service with a mocked client, built without connecting."""
        from unittest.mock import MagicMock
        from app.services.object_storage import ObjectStorageService

        service = ObjectStorageService.__new__(ObjectStorageService)
        service._client = MagicMock()
        service._bucket = "bucket"
        return service

    def test_upload_sends_tags_when_enabled(self):
        import io
        service = self._service()
        with patch.object(settings, "S3_OBJECT_TAGGING", True):
            service.upload("k", io.BytesIO(b"x"), "application/pdf", tags={"storage-class": "hot"})
        extra = service._client.upload_fileobj.call_args.kwargs["ExtraArgs"]
        assert extra == {"ContentType": "application/pdf", "Tagging": "storage-class=hot"}

    def test_upload_skips_tags_when_disabled(self):
        import io
        service = self._service()
        with patch.object(settings, "S3_OBJECT_TAGGING", False):
            service.upload("k", io.BytesIO(b"x"), "application/pdf", tags={"storage-class": "hot"})
        assert service._client.upload_fileobj.call_args.kwargs["ExtraArgs"] == {"ContentType": "application/pdf"}

    def test_update_tags_when_enabled(self):
        service = self._service()
        with patch.object(settings, "S3_OBJECT_TAGGING", True):
            service.update_tags("k", {"storage-class": "cold"})
        service._client.put_object_tagging.assert_called_once()

    def test_update_tags_is_noop_when_disabled(self):
        service = self._service()
        with patch.object(settings, "S3_OBJECT_TAGGING", False):
            service.update_tags("k", {"storage-class": "cold"})
        service._client.put_object_tagging.assert_not_called()


class TestLeastPrivilegeDatabaseUser:
    """The web service must connect as the DML-only role, never the owner."""

    ROOT = Path(__file__).resolve().parents[2]

    def _web_services(self):
        """The web services declared in render.yaml."""
        blueprint = yaml.safe_load((self.ROOT / "render.yaml").read_text())
        return [s for s in blueprint["services"] if s["type"] == "web"]

    def test_app_url_is_not_the_owner_connection_string(self):
        for service in self._web_services():
            env = {e["key"]: e for e in service["envVars"]}
            assert env["DATABASE_URL"] == {"key": "DATABASE_URL", "sync": False}, service["name"]
            assert env["DATABASE_URL_MIGRATE"]["fromDatabase"]["property"] == "connectionString"

    def test_owner_credentials_are_dropped_before_the_server_starts(self):
        cmd = next(
            line for line in (self.ROOT / "Dockerfile").read_text().splitlines()
            if line.startswith("CMD ")
        )
        order = ["alembic upgrade head", "scripts/setup_app_role.py", "unset DATABASE_URL_MIGRATE", "uvicorn"]
        positions = [cmd.index(step) for step in order]
        assert positions == sorted(positions)


def _load_setup_app_role():
    """Load scripts/setup_app_role.py as a module, since scripts/ isn't a package."""
    spec = importlib.util.spec_from_file_location(
        "setup_app_role", Path(__file__).resolve().parents[1] / "scripts" / "setup_app_role.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestSetupAppRole:
    """The deploy step that creates the app's database role: does nothing until needed,
    grants only data access, and never prints the password.
    """
    OWNER = "postgresql://labaid:owner@db/labaid"
    APP = "postgresql://labaid_app:s3cret@db/labaid"

    def _run(self, monkeypatch, *, can_connect, scalars=None, execute_error=None):
        """Run the script against mocked databases; return its exit code and the SQL statements and parameters it sent."""
        module = _load_setup_app_role()
        monkeypatch.setenv("DATABASE_URL_MIGRATE", self.OWNER)
        monkeypatch.setenv("DATABASE_URL", self.APP)
        with patch.object(module, "create_engine") as engine, \
                patch.object(module, "_can_connect", side_effect=can_connect):
            conn = engine.return_value.begin.return_value.__enter__.return_value
            conn.execute.return_value.scalar.side_effect = scalars
            if execute_error is not None:
                conn.execute.side_effect = execute_error
            result = module.main()
        statements = [str(c.args[0]) for c in conn.execute.call_args_list]
        params = [c.args[1] for c in conn.execute.call_args_list if len(c.args) > 1]
        return result, statements, params

    def test_does_nothing_without_owner_url(self, monkeypatch):
        module = _load_setup_app_role()
        monkeypatch.delenv("DATABASE_URL_MIGRATE", raising=False)
        monkeypatch.setenv("DATABASE_URL", self.APP)
        with patch.object(module, "create_engine") as engine:
            assert module.main() == 0
        engine.assert_not_called()

    def test_leaves_database_alone_while_app_still_uses_owner(self, monkeypatch, capsys):
        module = _load_setup_app_role()
        monkeypatch.setenv("DATABASE_URL_MIGRATE", self.OWNER)
        monkeypatch.setenv("DATABASE_URL", self.OWNER)
        with patch.object(module, "create_engine") as engine:
            assert module.main() == 0
        engine.assert_not_called()
        assert "WARNING" in capsys.readouterr().out

    def test_creates_role_and_grants_dml(self, monkeypatch):
        result, statements, params = self._run(
            monkeypatch, can_connect=[False, True], scalars=[None, "ALTER ROLE ...", "labaid"]
        )
        assert result == 0
        assert "CREATE ROLE labaid_app LOGIN" in statements
        assert {"r": "labaid_app", "p": "s3cret"} in params
        assert not any("s3cret" in s for s in statements)
        assert 'GRANT CONNECT ON DATABASE "labaid" TO labaid_app' in statements
        for grant in (
            "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO labaid_app",
            "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO labaid_app",
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO labaid_app",
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO labaid_app",
        ):
            assert grant in statements

    def test_does_not_resend_a_working_password(self, monkeypatch):
        result, statements, params = self._run(monkeypatch, can_connect=[True, True], scalars=[1, "labaid"])
        assert result == 0
        assert not any(p.get("p") for p in params)
        assert not any(s.startswith("CREATE ROLE") for s in statements)

    def test_failure_does_not_print_the_password(self, monkeypatch, capsys):
        from sqlalchemy.exc import ProgrammingError

        error = ProgrammingError("ALTER ROLE labaid_app WITH LOGIN PASSWORD 's3cret'", {}, Exception("denied"))
        result, _, _ = self._run(monkeypatch, can_connect=[False], execute_error=error)
        assert result == 1
        out = capsys.readouterr().out
        assert "ERROR" in out and "s3cret" not in out

    def test_fails_when_the_app_role_still_cannot_connect(self, monkeypatch):
        result, _, _ = self._run(monkeypatch, can_connect=[False, False], scalars=[1, "ALTER ROLE ...", "labaid"])
        assert result == 1
