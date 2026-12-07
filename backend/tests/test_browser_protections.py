"""Browser-side protections: the same-origin check on writes and security headers.

These back the answers to hospital security questionnaires on CSRF, XSS and
clickjacking, so each rule has a test that fails if it is loosened.
"""

import pytest

from app.middleware.auth import COOKIE_NAME


@pytest.fixture()
def cookie_client(client, admin_token):
    """A test client signed in the way the browser is, with the session cookie, so the
    same-origin check applies.
    """
    client.cookies.set(COOKIE_NAME, admin_token)
    return client


def _write(client, **headers):
    # Any cookie-authenticated write will do; a password change with the wrong
    # current password returns 400 once it gets past the middleware.
    """Send a cookie-authenticated write with the given headers (Origin, Referer)."""
    return client.post(
        "/api/auth/change-password",
        json={"current_password": "wrong", "new_password": "NewPass1234"},
        headers=headers,
    )


class TestSameOriginWrites:
    """Writes signed in by cookie must come from LabAid's own site or a configured frontend,
    so another site can't act as the user. Bearer-token writes and reads aren't checked.
    """
    def test_write_from_another_site_is_blocked(self, cookie_client):
        res = _write(cookie_client, origin="https://evil.example")
        assert res.status_code == 403
        assert "another site" in res.json()["detail"]

    def test_write_with_only_a_foreign_referer_is_blocked(self, cookie_client):
        assert _write(cookie_client, referer="https://evil.example/page").status_code == 403

    def test_write_from_a_sibling_subdomain_is_blocked(self, cookie_client):
        # SameSite=lax treats sibling subdomains as the same site, so only
        # this check stops them.
        assert _write(cookie_client, origin="https://marketing.labaid.io").status_code == 403

    def test_write_from_the_app_itself_is_allowed(self, cookie_client):
        assert _write(cookie_client, origin="http://testserver").status_code == 400

    def test_write_from_a_configured_frontend_origin_is_allowed(self, cookie_client):
        assert _write(cookie_client, origin="http://localhost:5173").status_code == 400

    def test_write_without_origin_or_referer_is_allowed(self, cookie_client):
        assert _write(cookie_client).status_code == 400

    def test_bearer_token_writes_are_not_checked(self, client, auth_headers):
        res = _write(client, origin="https://evil.example", **auth_headers)
        assert res.status_code == 400

    def test_reads_are_not_checked(self, cookie_client):
        res = cookie_client.get("/api/auth/me", headers={"origin": "https://evil.example"})
        assert res.status_code == 200


class TestSecurityHeaders:
    """Content Security Policy and other security headers for app pages, marketing pages,
    API responses and blocked writes.
    """
    def test_app_pages_allow_no_inline_script(self, client):
        csp = client.get("/dashboard").headers["content-security-policy"]
        script_src = next(d for d in csp.split("; ") if d.startswith("script-src"))
        assert script_src == "script-src 'self' 'wasm-unsafe-eval'"
        for directive in ("frame-ancestors 'none'", "object-src 'none'", "base-uri 'self'", "form-action 'self'"):
            assert directive in csp

    def test_marketing_pages_keep_their_inline_handlers(self, client):
        csp = client.get("/pricing").headers["content-security-policy"]
        assert "script-src 'self' 'unsafe-inline'" in csp
        assert "frame-ancestors 'none'" in csp

    def test_only_marketing_pages_allow_the_visit_counter(self, client):
        marketing = client.get("/pricing").headers["content-security-policy"]
        app_page = client.get("/dashboard").headers["content-security-policy"]
        assert "https://static.cloudflareinsights.com" in marketing
        assert "https://cloudflareinsights.com" in marketing
        assert "cloudflareinsights" not in app_page

    def test_api_responses_allow_nothing(self, client):
        assert client.get("/api/health").headers["content-security-policy"] == "default-src 'none'; frame-ancestors 'none'"

    def test_common_headers(self, client):
        headers = client.get("/api/health").headers
        assert headers["x-content-type-options"] == "nosniff"
        assert headers["x-frame-options"] == "DENY"
        assert headers["x-xss-protection"] == "0"
        assert "camera=(self)" in headers["permissions-policy"]
        assert "microphone=()" in headers["permissions-policy"]

    def test_blocked_write_still_gets_security_headers(self, cookie_client):
        res = _write(cookie_client, origin="https://evil.example")
        assert res.headers["x-frame-options"] == "DENY"
