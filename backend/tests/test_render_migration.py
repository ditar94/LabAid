import uuid
from unittest.mock import patch

import pytest

from app.core.config import settings
from app.models.models import AuthProviderType, LabAuthProvider
from app.services.oidc_service import resolve_secret, store_secret


def _provider(config):
    return LabAuthProvider(
        id=uuid.uuid4(), lab_id=uuid.uuid4(),
        provider_type=AuthProviderType.OIDC_MICROSOFT, config=config,
    )


class TestSsoSecretEncryption:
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

    @patch("google.cloud.secretmanager.SecretManagerServiceClient", side_effect=RuntimeError("no credentials"))
    def test_unreadable_gcp_ref_returns_none(self, _client):
        assert resolve_secret(_provider({"client_secret_ref": "projects/p/secrets/s/versions/1"})) is None

    @patch("app.services.oidc_service._store_gcp_secret", return_value="projects/p/secrets/s/versions/1")
    def test_google_cloud_without_key_uses_secret_manager(self, mock_store):
        with patch.object(settings, "SSO_SECRET_KEY", None), patch.object(settings, "GCP_PROJECT", "p"):
            assert store_secret("lab", "oidc_microsoft", "x") == "projects/p/secrets/s/versions/1"
        mock_store.assert_called_once()

    @patch("app.services.oidc_service._store_gcp_secret")
    def test_key_takes_precedence_over_google_cloud(self, mock_store):
        with patch.object(settings, "SSO_SECRET_KEY", "k"), patch.object(settings, "GCP_PROJECT", "p"):
            assert store_secret("lab", "oidc_microsoft", "x").startswith("enc:v1:")
        mock_store.assert_not_called()

    def test_plain_secret_still_supported(self):
        assert resolve_secret(_provider({"client_secret": "plain"})) == "plain"


class TestInternalCronSecret:
    def test_disabled_without_secret(self, client):
        with patch.object(settings, "INTERNAL_CRON_SECRET", None), patch.object(settings, "GCP_PROJECT", None):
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


    @patch("app.routers.internal._verify_google_oidc_token")
    def test_google_cloud_scheduler_token_still_accepted(self, mock_verify, client):
        with patch.object(settings, "INTERNAL_CRON_SECRET", None), patch.object(settings, "GCP_PROJECT", "p"):
            res = client.post("/api/internal/stripe-cleanup", headers={"Authorization": "Bearer google-token"})
        assert res.status_code == 200
        mock_verify.assert_called_once_with("google-token")


class TestSecurityHeaders:
    def test_api_keeps_strict_csp(self, client):
        res = client.get("/api/health")
        assert res.headers["Content-Security-Policy"] == "default-src 'none'; frame-ancestors 'none'"
