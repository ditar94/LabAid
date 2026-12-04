"""SSO as an Enterprise feature, and SSO for people who work in several sister labs.

Covers who may switch SSO on, the upgrade switching it on by itself, the
provider settings that would silently break or loosen sign-in, and that an
SSO login opens the person's account in the lab whose provider verified them.
"""

import asyncio
import uuid
from unittest.mock import AsyncMock, patch

import pytest

from app.core.config import settings
from app.core.security import create_access_token, decode_access_token, hash_password
from app.models.models import (
    AuditLog,
    AuthProviderType,
    ExternalIdentity,
    Lab,
    LabAuthProvider,
    Organization,
    User,
    UserRole,
)
from app.routers.stripe_webhook import _sync_plan_tier
from app.services.oidc_service import validate_id_token

TENANT = "0a1b2c3d-1111-4222-8333-444455556666"


def _bearer(user):
    """Bearer headers for a user, minted directly so tests skip the rate-limited login."""
    token = create_access_token({"sub": str(user.id), "lab_id": str(user.lab_id), "role": user.role.value})
    return {"Authorization": f"Bearer {token}"}


def _session_claims(res):
    """The claims of the session cookie an SSO callback set."""
    cookie = res.headers.get("set-cookie", "")
    token = cookie.split("__session=", 1)[1].split(";", 1)[0]
    return decode_access_token(token)


# ── Who can switch SSO on ────────────────────────────────────────────────────


def test_lab_admin_cannot_switch_sso_on(client, db, lab, admin_user):
    res = client.patch(f"/api/labs/{lab.id}/settings", headers=_bearer(admin_user), json={"sso_enabled": True})
    assert res.status_code == 403
    db.refresh(lab)
    assert not (lab.settings or {}).get("sso_enabled")


def test_lab_admin_cannot_switch_sso_off(client, db, lab, admin_user):
    lab.settings = {"sso_enabled": True}
    db.commit()
    res = client.patch(f"/api/labs/{lab.id}/settings", headers=_bearer(admin_user), json={"sso_enabled": False})
    assert res.status_code == 403


def test_lab_admin_still_saves_other_settings(client, db, lab, admin_user):
    lab.settings = {"sso_enabled": True}
    db.commit()
    res = client.patch(
        f"/api/labs/{lab.id}/settings", headers=_bearer(admin_user),
        json={"sso_enabled": True, "cocktails_enabled": True},
    )
    assert res.status_code == 200
    db.refresh(lab)
    assert lab.settings["cocktails_enabled"] is True


def test_super_admin_can_switch_sso_on(client, db, lab, super_token):
    res = client.patch(
        f"/api/labs/{lab.id}/settings", headers={"Authorization": f"Bearer {super_token}"},
        json={"sso_enabled": True},
    )
    assert res.status_code == 200
    db.refresh(lab)
    assert lab.settings["sso_enabled"] is True


# ── Enterprise switches SSO on by itself ─────────────────────────────────────


@pytest.fixture()
def enterprise_price(monkeypatch):
    """Set the Enterprise price id so the lab's plan can be read as Enterprise."""
    monkeypatch.setattr(settings, "STRIPE_ENTERPRISE_PRICE_ID", "price_enterprise_test")
    return "price_enterprise_test"


def test_upgrade_to_enterprise_switches_sso_on(db, lab, admin_user, enterprise_price):
    _sync_plan_tier(db, lab, {"price_id": enterprise_price})
    db.commit()
    db.refresh(lab)
    assert lab.plan_tier == "enterprise"
    assert lab.settings["sso_enabled"] is True
    entry = db.query(AuditLog).filter(
        AuditLog.lab_id == lab.id, AuditLog.note == "Single sign-on included with Enterprise"
    ).one()
    assert entry.action == "lab.settings_updated"


def test_standard_plan_does_not_get_sso(db, lab, admin_user, enterprise_price):
    _sync_plan_tier(db, lab, {"price_id": "price_standard_test"})
    db.commit()
    db.refresh(lab)
    assert not (lab.settings or {}).get("sso_enabled")


def test_upgrade_keeps_other_lab_settings(db, lab, admin_user, enterprise_price):
    lab.settings = {"storage_enabled": True}
    db.commit()
    _sync_plan_tier(db, lab, {"price_id": enterprise_price})
    db.commit()
    db.refresh(lab)
    assert lab.settings == {"storage_enabled": True, "sso_enabled": True}


# ── Provider settings that would break or loosen sign-in ─────────────────────


@pytest.fixture()
def sso_lab(db, lab):
    """The test lab with SSO turned on in its settings."""
    lab.settings = {"sso_enabled": True}
    db.commit()
    return lab


@pytest.mark.parametrize("tenant", ["common", "organizations", "hospital.onmicrosoft.com", ""])
def test_microsoft_needs_the_tenant_guid(client, sso_lab, admin_user, tenant):
    res = client.post("/api/auth/providers/", headers=_bearer(admin_user), json={
        "lab_id": str(sso_lab.id), "provider_type": "oidc_microsoft", "email_domain": "hospital.org",
        "config": {"client_id": "cid", "tenant_id": tenant},
    })
    assert res.status_code == 400
    assert "Directory (tenant) ID" in res.json()["detail"]


def test_microsoft_accepts_the_tenant_guid(client, sso_lab, admin_user):
    res = client.post("/api/auth/providers/", headers=_bearer(admin_user), json={
        "lab_id": str(sso_lab.id), "provider_type": "oidc_microsoft", "email_domain": "hospital.org",
        "config": {"client_id": "cid", "tenant_id": TENANT},
    })
    assert res.status_code == 201, res.text


def test_microsoft_tenant_cannot_be_edited_to_common(client, db, sso_lab, admin_user):
    provider = LabAuthProvider(lab_id=sso_lab.id, provider_type=AuthProviderType.OIDC_MICROSOFT,
                               config={"client_id": "cid", "tenant_id": TENANT}, email_domain="hospital.org")
    db.add(provider)
    db.commit()
    res = client.patch(f"/api/auth/providers/{provider.id}", headers=_bearer(admin_user),
                       json={"config": {"tenant_id": "common"}})
    assert res.status_code == 400
    db.refresh(provider)
    assert provider.config["tenant_id"] == TENANT


def test_google_needs_an_email_domain(client, sso_lab, admin_user):
    res = client.post("/api/auth/providers/", headers=_bearer(admin_user), json={
        "lab_id": str(sso_lab.id), "provider_type": "oidc_google", "config": {"client_id": "gid"},
    })
    assert res.status_code == 400
    assert "email domain" in res.json()["detail"]


def test_google_domain_cannot_be_cleared(client, db, sso_lab, admin_user):
    provider = LabAuthProvider(lab_id=sso_lab.id, provider_type=AuthProviderType.OIDC_GOOGLE,
                               config={"client_id": "gid"}, email_domain="university.edu")
    db.add(provider)
    db.commit()
    res = client.patch(f"/api/auth/providers/{provider.id}", headers=_bearer(admin_user), json={"email_domain": ""})
    assert res.status_code == 400
    db.refresh(provider)
    assert provider.email_domain == "university.edu"


@pytest.mark.parametrize("verified", [False, None])
def test_google_unverified_email_is_refused(verified):
    provider = LabAuthProvider(provider_type=AuthProviderType.OIDC_GOOGLE,
                               config={"client_id": "gid"}, email_domain="university.edu")
    claims = {"sub": "g-1", "email": "a@university.edu", "hd": "university.edu", "nonce": "n"}
    if verified is not None:
        claims["email_verified"] = verified
    with patch("app.services.oidc_service._fetch_jwks", new=AsyncMock(return_value={"keys": [{"kid": "k"}]})), \
         patch("app.services.oidc_service.jwt.get_unverified_header", return_value={"kid": "k"}), \
         patch("app.services.oidc_service.jwt.PyJWK"), \
         patch("app.services.oidc_service.jwt.decode", return_value=claims):
        with pytest.raises(ValueError, match="not verified"):
            asyncio.run(validate_id_token(provider, "token", "n"))


def test_google_verified_email_passes():
    provider = LabAuthProvider(provider_type=AuthProviderType.OIDC_GOOGLE,
                               config={"client_id": "gid"}, email_domain="university.edu")
    claims = {"sub": "g-1", "email": "a@university.edu", "hd": "university.edu", "nonce": "n", "email_verified": True}
    with patch("app.services.oidc_service._fetch_jwks", new=AsyncMock(return_value={"keys": [{"kid": "k"}]})), \
         patch("app.services.oidc_service.jwt.get_unverified_header", return_value={"kid": "k"}), \
         patch("app.services.oidc_service.jwt.PyJWK"), \
         patch("app.services.oidc_service.jwt.decode", return_value=claims):
        assert asyncio.run(validate_id_token(provider, "token", "n"))["sub"] == "g-1"


# ── SSO across sister labs ───────────────────────────────────────────────────


@pytest.fixture()
def sisters(db, lab, admin_user):
    """Two labs in one organization, each with Microsoft SSO on the same tenant.

    ``admin_user`` (home lab ``lab``) has a tech seat in the sister lab.
    """
    org = Organization(id=uuid.uuid4(), name="Path Network")
    sister = Lab(id=uuid.uuid4(), name="Sister Lab", is_active=True, organization_id=org.id,
                 settings={"sso_enabled": True})
    lab.organization_id = org.id
    lab.settings = {"sso_enabled": True}
    seat = User(id=uuid.uuid4(), lab_id=sister.id, primary_user_id=admin_user.id, email=admin_user.email,
                full_name=admin_user.full_name, hashed_password=hash_password("unused-secret"),
                role=UserRole.TECH, is_active=True, must_change_password=False)
    providers = {}
    for key, owner in (("home_sso", lab), ("sister_sso", sister)):
        providers[key] = LabAuthProvider(
            id=uuid.uuid4(), lab_id=owner.id, provider_type=AuthProviderType.OIDC_MICROSOFT,
            config={"client_id": "cid", "tenant_id": TENANT, "client_secret": "s"},
            email_domain="test.com", is_enabled=True,
        )
    db.add_all([org, sister, seat, *providers.values()])
    db.commit()
    return {"sister": sister, "seat": seat, **providers}


def _callback(client, provider, sub="ms-sub-1", email="admin@test.com"):
    """Complete an SSO sign-in through `provider` for the given identity, with Microsoft mocked."""
    state = create_access_token({"purpose": "oidc_state", "provider_id": str(provider.id), "nonce": "n"},
                                expires_minutes=5)
    with patch("app.routers.sso.exchange_code", new=AsyncMock(return_value={"id_token": "t"})), \
         patch("app.routers.sso.validate_id_token",
               new=AsyncMock(return_value={"sub": sub, "email": email, "nonce": "n"})):
        return client.get("/api/auth/sso/callback", params={"code": "c", "state": state}, follow_redirects=False)


def test_sso_through_sister_lab_opens_the_seat(client, db, admin_user, sisters):
    # The identity is first linked to the home row through the home lab
    assert _session_claims(_callback(client, sisters["home_sso"]))["sub"] == str(admin_user.id)
    claims = _session_claims(_callback(client, sisters["sister_sso"]))
    assert claims["sub"] == str(sisters["seat"].id)
    assert claims["lab_id"] == str(sisters["sister"].id)
    assert claims["role"] == "tech"


def test_sso_through_home_lab_opens_the_home_row_after_seat_link(client, db, lab, admin_user, sisters):
    # Linked first through the sister lab, so the identity points at the seat
    _callback(client, sisters["sister_sso"])
    link = db.query(ExternalIdentity).one()
    assert link.user_id == sisters["seat"].id
    claims = _session_claims(_callback(client, sisters["home_sso"]))
    assert claims["sub"] == str(admin_user.id)
    assert claims["lab_id"] == str(lab.id)


def test_sso_into_lab_without_a_seat_is_refused(client, db, admin_user, sisters):
    _callback(client, sisters["home_sso"])
    db.delete(sisters["seat"])
    db.commit()
    res = _callback(client, sisters["sister_sso"])
    assert "error=user_not_found" in res.headers["location"]
    assert "__session" not in res.headers.get("set-cookie", "")


def test_sso_into_lab_with_deactivated_seat_is_refused(client, db, admin_user, sisters):
    _callback(client, sisters["home_sso"])
    sisters["seat"].is_active = False
    db.commit()
    res = _callback(client, sisters["sister_sso"])
    assert "__session" not in res.headers.get("set-cookie", "")


def test_sso_audit_entry_is_in_the_lab_signed_into(client, db, admin_user, sisters):
    _callback(client, sisters["home_sso"])
    _callback(client, sisters["sister_sso"])
    entry = db.query(AuditLog).filter(AuditLog.action == "user.login_sso",
                                      AuditLog.lab_id == sisters["sister"].id).one()
    assert entry.user_id == sisters["seat"].id


def _sso_only(db, lab_id):
    """Turn password sign-in off for a lab, so only SSO is allowed."""
    db.add(LabAuthProvider(lab_id=lab_id, provider_type=AuthProviderType.PASSWORD, is_enabled=False, config={}))
    db.commit()


def test_lab_switcher_marks_sso_only_sister_lab(client, db, admin_user, sisters):
    _sso_only(db, sisters["sister"].id)
    labs = {row["lab_id"]: row for row in client.get("/api/auth/my-labs", headers=_bearer(admin_user)).json()}
    assert labs[str(sisters["sister"].id)]["sso_provider"] == "oidc_microsoft"
    assert labs[str(admin_user.lab_id)]["sso_provider"] is None


def test_lab_switcher_needs_no_sso_for_password_lab(client, admin_user, sisters):
    labs = client.get("/api/auth/my-labs", headers=_bearer(admin_user)).json()
    assert all(row["sso_provider"] is None for row in labs)


def test_bootstrap_lab_switcher_marks_sso_only_lab(client, db, admin_user, sisters):
    _sso_only(db, sisters["sister"].id)
    labs = {row["lab_id"]: row for row in client.get("/api/bootstrap", headers=_bearer(admin_user)).json()["my_labs"]}
    assert labs[str(sisters["sister"].id)]["sso_provider"] == "oidc_microsoft"


def test_password_switch_into_sso_only_lab_still_refused(client, db, admin_user, sisters):
    _sso_only(db, sisters["sister"].id)
    res = client.post("/api/auth/switch-lab", headers=_bearer(admin_user), json={"lab_id": str(sisters["sister"].id)})
    assert res.status_code == 403


def test_authorize_for_a_named_lab_uses_that_labs_provider(client, admin_user, sisters):
    res = client.get("/api/auth/sso/oidc_microsoft/authorize", follow_redirects=False, params={
        "email_domain": "test.com", "login_hint": admin_user.email, "lab_id": str(sisters["sister"].id),
    })
    assert res.status_code == 302
    state = res.headers["location"].split("state=", 1)[1].split("&", 1)[0]
    assert decode_access_token(state)["provider_id"] == str(sisters["sister_sso"].id)


def test_authorize_for_lab_without_provider_does_not_fall_back(client, db, admin_user, sisters):
    # Without the lab scope this would fall back to the home lab's provider for test.com
    sisters["sister_sso"].is_enabled = False
    db.commit()
    res = client.get("/api/auth/sso/oidc_microsoft/authorize", follow_redirects=False, params={
        "email_domain": "test.com", "login_hint": admin_user.email, "lab_id": str(sisters["sister"].id),
    })
    assert res.status_code == 404
