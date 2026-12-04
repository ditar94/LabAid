"""Single sign-on with Microsoft Entra ID and Google Workspace over OpenID Connect.

Builds the provider's sign-in URL, trades the returned code for tokens, and checks the
id_token's signature, audience, issuer, nonce and provider-specific claims (Google's
verified email and hosted domain, Microsoft's tenant) before the router signs anyone in.
Each lab's client secret is stored encrypted with a key derived from SSO_SECRET_KEY.
"""

import base64
import hashlib
import logging
import time
from urllib.parse import urlencode

import httpx
import jwt
from cryptography.fernet import Fernet, InvalidToken
from jwt.exceptions import PyJWTError

from app.models.models import AuthProviderType, LabAuthProvider

logger = logging.getLogger("labaid.oidc")

# ── Provider endpoint configs ─────────────────────────────────────────────

_PROVIDER_ENDPOINTS = {
    AuthProviderType.OIDC_MICROSOFT: {
        "authorize": "https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/authorize",
        "token": "https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/token",
        "jwks": "https://login.microsoftonline.com/{tenant_id}/discovery/v2.0/keys",
        "issuer": "https://login.microsoftonline.com/{tenant_id}/v2.0",
    },
    AuthProviderType.OIDC_GOOGLE: {
        "authorize": "https://accounts.google.com/o/oauth2/v2/auth",
        "token": "https://oauth2.googleapis.com/token",
        "jwks": "https://www.googleapis.com/oauth2/v3/certs",
        "issuer": "https://accounts.google.com",
    },
}

OIDC_SCOPES = "openid email profile"

# ── JWKS cache (in-memory, 1-hour TTL) ───────────────────────────────────

_jwks_cache: dict[str, tuple[dict, float]] = {}
_JWKS_TTL = 3600  # 1 hour


def _get_endpoints(provider: LabAuthProvider) -> dict[str, str]:
    """The provider's authorize, token, key-set and issuer URLs, with the lab's Microsoft
    tenant filled in ("common" when none is set).
    """
    base = _PROVIDER_ENDPOINTS[provider.provider_type]
    tenant_id = provider.config.get("tenant_id", "common")
    return {k: v.format(tenant_id=tenant_id) for k, v in base.items()}


# ── Secret resolution ─────────────────────────────────────────────────────

_ENC_PREFIX = "enc:v1:"


def _fernet():
    """The cipher for stored client secrets, keyed from SSO_SECRET_KEY. Fails loudly when
    the key is missing so a secret is never stored in the clear.
    """
    from app.core.config import settings
    if not settings.SSO_SECRET_KEY:
        raise ValueError("SSO_SECRET_KEY not configured — cannot store secrets")
    key = base64.urlsafe_b64encode(hashlib.sha256(settings.SSO_SECRET_KEY.encode()).digest())
    return Fernet(key)


def store_secret(lab_id: str, provider_type: str, raw_secret: str) -> str:
    """Encrypt a lab's SSO client secret for storage in its provider config. The ``enc:v1:``
    prefix lets the format change later without guessing.
    """
    return _ENC_PREFIX + _fernet().encrypt(raw_secret.encode("UTF-8")).decode("ascii")


def resolve_secret(provider: LabAuthProvider) -> str | None:
    """The lab's SSO client secret in plain text, or None if it can't be decrypted (for
    example after SSO_SECRET_KEY changed).

    Falls back to an unencrypted ``client_secret`` for providers configured before secrets
    were encrypted.
    """
    config = provider.config
    ref = config.get("client_secret_ref")
    if ref and ref.startswith(_ENC_PREFIX):
        try:
            return _fernet().decrypt(ref[len(_ENC_PREFIX):].encode("ascii")).decode("UTF-8")
        except (ValueError, InvalidToken):
            logger.exception("Failed to decrypt SSO client secret for provider %s", provider.id)
            return None
    return config.get("client_secret")


# ── JWKS fetching ─────────────────────────────────────────────────────────

async def _fetch_jwks(jwks_uri: str) -> dict:
    """The provider's public signing keys, cached for an hour so each sign-in doesn't fetch them again."""
    now = time.time()
    cached = _jwks_cache.get(jwks_uri)
    if cached and (now - cached[1]) < _JWKS_TTL:
        return cached[0]

    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.get(jwks_uri)
        resp.raise_for_status()
        jwks = resp.json()

    _jwks_cache[jwks_uri] = (jwks, now)
    return jwks


# ── Authorize URL generation ──────────────────────────────────────────────

def get_authorize_url(
    provider: LabAuthProvider,
    redirect_uri: str,
    state: str,
    nonce: str,
    login_hint: str | None = None,
) -> str:
    """URL that sends the user to the provider's sign-in page.

    ``state`` ties the callback to this browser and ``nonce`` ties the id_token to this
    attempt. With a known email the provider pre-fills it; otherwise it asks which account
    to use, so a shared bench computer doesn't silently reuse someone else's session.
    """
    endpoints = _get_endpoints(provider)
    params = {
        "client_id": provider.config["client_id"],
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "scope": OIDC_SCOPES,
        "state": state,
        "nonce": nonce,
    }
    if login_hint:
        params["login_hint"] = login_hint
    else:
        params["prompt"] = "select_account"
    return f"{endpoints['authorize']}?{urlencode(params)}"


# ── Code → token exchange ─────────────────────────────────────────────────

async def exchange_code(
    provider: LabAuthProvider,
    code: str,
    redirect_uri: str,
) -> dict:
    """Trade the one-time code from the provider's callback for tokens. Only the HTTP status
    is logged on failure, never the response, which can hold tokens.
    """
    endpoints = _get_endpoints(provider)
    client_secret = resolve_secret(provider)
    if not client_secret:
        raise ValueError("Client secret not configured or could not be resolved")

    data = {
        "client_id": provider.config["client_id"],
        "client_secret": client_secret,
        "code": code,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }

    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.post(endpoints["token"], data=data)
        if resp.status_code != 200:
            logger.error("Token exchange failed: %s", resp.status_code)
            raise ValueError(f"Token exchange failed: {resp.status_code}")
        return resp.json()


# ── id_token validation ───────────────────────────────────────────────────

async def validate_id_token(
    provider: LabAuthProvider,
    id_token: str,
    nonce: str,
) -> dict:
    """Verify the id_token and return its claims, raising ValueError on anything wrong.

    Checks the RS256 signature against the provider's keys, the audience (this lab's client
    id), the issuer and the nonce. Google accounts must have a verified email in the lab's
    hosted domain, since a personal Google account can claim any address. A Microsoft token
    must come from the lab's own tenant unless the lab is configured for any tenant.
    """
    endpoints = _get_endpoints(provider)
    jwks = await _fetch_jwks(endpoints["jwks"])

    # Extract the key ID from the token header to find the right key
    unverified_header = jwt.get_unverified_header(id_token)
    kid = unverified_header.get("kid")

    rsa_key = None
    for key in jwks.get("keys", []):
        if key.get("kid") == kid:
            rsa_key = key
            break

    if not rsa_key:
        raise ValueError("Unable to find matching JWKS key for id_token")

    try:
        signing_key = jwt.PyJWK(rsa_key).key
        claims = jwt.decode(
            id_token,
            signing_key,
            algorithms=["RS256"],
            audience=provider.config["client_id"],
            issuer=endpoints["issuer"],
        )
    except PyJWTError as e:
        raise ValueError(f"id_token validation failed: {e}")

    # Validate nonce
    if claims.get("nonce") != nonce:
        raise ValueError("id_token nonce mismatch")

    # Provider-specific validation
    if provider.provider_type == AuthProviderType.OIDC_GOOGLE:
        # Any Google account can carry an outside address it never proved it owns.
        if claims.get("email_verified") is not True:
            raise ValueError("Google account email is not verified")
        hd = claims.get("hd")
        if provider.email_domain and hd != provider.email_domain:
            raise ValueError(
                f"Google hosted domain mismatch: expected {provider.email_domain}, got {hd}"
            )

    if provider.provider_type == AuthProviderType.OIDC_MICROSOFT:
        # For multi-tenant apps (tenant_id="common" or "organizations"),
        # validate the tid claim matches the provider config
        config_tenant = provider.config.get("tenant_id", "")
        if config_tenant not in ("common", "organizations"):
            tid = claims.get("tid")
            if tid and tid != config_tenant:
                raise ValueError(
                    f"Microsoft tenant mismatch: expected {config_tenant}, got {tid}"
                )

    return claims
