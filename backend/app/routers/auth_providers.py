"""Sign-in methods for each lab: passwords, Microsoft Entra ID and Google Workspace single
sign-on.

Lab admins configure their own lab's providers; the super admin can configure any lab's.
Client secrets are encrypted before they are stored and are never sent back to the browser.
The discover endpoint tells the sign-in page which methods to offer once someone types their
email.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from slowapi import Limiter
from slowapi.util import get_remote_address
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.services.lab_seat_service import find_login_user
from app.core.database import get_db
from app.middleware.auth import require_role
from app.models.models import AuthProviderType, ExternalIdentity, Lab, LabAuthProvider, User, UserRole
from app.schemas.schemas import (
    AuthProviderCreate,
    AuthProviderOut,
    AuthProviderUpdate,
    DiscoverRequest,
    DiscoverResponse,
)
from app.services.audit import log_audit
from app.services.oidc_service import store_secret

limiter = Limiter(key_func=get_remote_address)

router = APIRouter(prefix="/api/auth/providers", tags=["auth-providers"])


_REQUIRED_OIDC_FIELDS = {"client_id"}
_REQUIRED_MICROSOFT_FIELDS = {"client_id", "tenant_id"}

_PROVIDER_REQUIRED_CONFIG = {
    AuthProviderType.PASSWORD: set(),
    AuthProviderType.OIDC_GOOGLE: _REQUIRED_OIDC_FIELDS,
    AuthProviderType.OIDC_MICROSOFT: _REQUIRED_MICROSOFT_FIELDS,
    AuthProviderType.SAML: {"entity_id", "sso_url"},
}


def password_enabled(db: Session, lab_id) -> bool:
    """Whether people in this lab may sign in with a password. On unless the lab added a
    password provider row and switched it off; users without a lab always can.
    """
    if not lab_id:
        return True
    pw = db.query(LabAuthProvider).filter(
        LabAuthProvider.lab_id == lab_id,
        LabAuthProvider.provider_type == AuthProviderType.PASSWORD,
    ).first()
    if not pw:
        return True
    return pw.is_enabled


def _check_password_disable_safe(db: Session, lab_id: UUID) -> None:
    """Refuse to turn passwords off unless SSO is set up and at least one lab admin has
    already signed in with it, so the lab can't lock every admin out.
    """
    admins = db.query(User).filter(
        User.lab_id == lab_id,
        User.role == UserRole.LAB_ADMIN,
        User.is_active.is_(True),
    ).all()
    if not admins:
        return

    sso_types = {
        p.provider_type.value
        for p in db.query(LabAuthProvider).filter(
            LabAuthProvider.lab_id == lab_id,
            LabAuthProvider.provider_type != AuthProviderType.PASSWORD,
            LabAuthProvider.is_enabled.is_(True),
        ).all()
    }
    if not sso_types:
        raise HTTPException(
            status_code=400,
            detail="Cannot disable password: no enabled SSO provider configured for this lab",
        )

    admin_ids = [a.id for a in admins]
    admins_with_sso = db.query(ExternalIdentity).filter(
        ExternalIdentity.user_id.in_(admin_ids),
        ExternalIdentity.provider_type.in_(sso_types),
    ).count()
    if admins_with_sso == 0:
        raise HTTPException(
            status_code=400,
            detail="Cannot disable password: no lab admin has logged in via SSO yet. "
            "At least one lab admin must complete an SSO login before password can be disabled.",
        )


def _validate_provider_config(provider_type: AuthProviderType, config: dict, email_domain: str | None) -> None:
    """Refuse a provider config that can't work: missing required fields, a Microsoft tenant
    that isn't the directory's GUID (Entra issues tokens with the GUID, and "common" would
    admit any tenant), or Google without the email domain that limits sign-in to the lab's
    Workspace.
    """
    required = _PROVIDER_REQUIRED_CONFIG.get(provider_type, set())
    missing = required - set(config.keys())
    if missing:
        raise HTTPException(
            status_code=400,
            detail=f"Missing required config fields for {provider_type.value}: {', '.join(sorted(missing))}",
        )
    if provider_type == AuthProviderType.OIDC_MICROSOFT:
        # Entra signs tokens with the tenant's GUID as issuer, so a domain name or
        # "common" here would refuse every login, and "common" would let in any tenant.
        try:
            UUID(str(config["tenant_id"]).strip())
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail="Tenant ID must be your Directory (tenant) ID from Microsoft Entra, "
                "like 0a1b2c3d-1111-2222-3333-444455556666.",
            )
    if provider_type == AuthProviderType.OIDC_GOOGLE and not email_domain:
        # The domain is what limits sign-in to the lab's own Google Workspace.
        raise HTTPException(status_code=400, detail="Google Workspace needs your email domain, like hospital.org")


def _store_raw_secret_if_present(config: dict, lab_id: UUID, provider_type: AuthProviderType) -> dict:
    """Encrypt a newly entered client secret and keep only the encrypted reference in the
    config. The masked placeholder the form sends back means "unchanged" and is ignored.
    """
    raw = config.pop("client_secret", None)
    if raw and raw != "••••••••":
        try:
            ref = store_secret(str(lab_id), provider_type.value, raw)
        except Exception as e:
            raise HTTPException(
                status_code=502,
                detail=f"Failed to store client secret: {e}",
            )
        config["client_secret_ref"] = ref
    return config


def _sanitize_config_for_response(config: dict) -> dict:
    """Mask the client secret (and its encrypted form) before a provider config is returned to the browser."""
    sanitized = dict(config)
    for key in ("client_secret", "client_secret_ref"):
        if key in sanitized:
            sanitized[key] = "••••••••"
    return sanitized


@router.get("/{lab_id}", response_model=list[AuthProviderOut])
def list_providers(
    lab_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_role(UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN)
    ),
):
    """The lab's sign-in providers with secrets masked. Lab admins see only their own lab."""
    if current_user.role != UserRole.SUPER_ADMIN and current_user.lab_id != lab_id:
        raise HTTPException(status_code=403, detail="Not your lab")

    providers = db.query(LabAuthProvider).filter(LabAuthProvider.lab_id == lab_id).all()
    for p in providers:
        p.config = _sanitize_config_for_response(p.config)
    return providers


@router.post("/", response_model=AuthProviderOut, status_code=status.HTTP_201_CREATED)
def create_provider(
    body: AuthProviderCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN)),
):
    """Add a sign-in provider to a lab after checking its config; the client secret is
    encrypted before saving.
    """
    if current_user.role != UserRole.SUPER_ADMIN:
        if current_user.lab_id != body.lab_id:
            raise HTTPException(status_code=403, detail="Not your lab")

    lab = db.query(Lab).filter(Lab.id == body.lab_id).first()
    if not lab:
        raise HTTPException(status_code=404, detail="Lab not found")

    if body.provider_type != AuthProviderType.PASSWORD and not (lab.settings or {}).get("sso_enabled"):
        raise HTTPException(status_code=403, detail="SSO is not enabled for this lab")

    existing = db.query(LabAuthProvider).filter(
        LabAuthProvider.lab_id == body.lab_id,
        LabAuthProvider.provider_type == body.provider_type,
    ).first()
    if existing:
        raise HTTPException(status_code=400, detail=f"Provider {body.provider_type.value} already configured for this lab")

    if body.provider_type == AuthProviderType.PASSWORD and not body.is_enabled:
        _check_password_disable_safe(db, body.lab_id)

    _validate_provider_config(body.provider_type, body.config, body.email_domain)
    config = _store_raw_secret_if_present(dict(body.config), body.lab_id, body.provider_type)

    provider = LabAuthProvider(
        lab_id=body.lab_id,
        provider_type=body.provider_type,
        config=config,
        email_domain=body.email_domain.lower().strip() if body.email_domain else None,
        is_enabled=body.is_enabled,
    )
    db.add(provider)
    db.flush()

    log_audit(
        db,
        lab_id=body.lab_id,
        user_id=current_user.id,
        action="auth_provider.created",
        entity_type="auth_provider",
        entity_id=provider.id,
        after_state={"provider_type": body.provider_type.value, "email_domain": provider.email_domain},
    )

    db.commit()
    db.refresh(provider)
    provider.config = _sanitize_config_for_response(provider.config)
    return provider


@router.patch("/{provider_id}", response_model=AuthProviderOut)
def update_provider(
    provider_id: UUID,
    body: AuthProviderUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN)),
):
    """Enable, disable or reconfigure a provider. Turning passwords off is only allowed when
    an admin can already sign in with SSO.
    """
    provider = db.query(LabAuthProvider).filter(LabAuthProvider.id == provider_id).first()
    if not provider:
        raise HTTPException(status_code=404, detail="Provider not found")

    if current_user.role != UserRole.SUPER_ADMIN and current_user.lab_id != provider.lab_id:
        raise HTTPException(status_code=403, detail="Not your lab")

    if provider.provider_type != AuthProviderType.PASSWORD:
        lab = db.query(Lab).filter(Lab.id == provider.lab_id).first()
        if lab and not (lab.settings or {}).get("sso_enabled"):
            raise HTTPException(status_code=403, detail="SSO is not enabled for this lab")

    before = {"provider_type": provider.provider_type.value, "is_enabled": provider.is_enabled, "email_domain": provider.email_domain}

    if body.config is not None:
        merged = dict(provider.config)
        merged.update(body.config)
        domain = provider.email_domain if body.email_domain is None else body.email_domain
        _validate_provider_config(provider.provider_type, merged, domain)
        merged = _store_raw_secret_if_present(merged, provider.lab_id, provider.provider_type)
        provider.config = merged

    if body.email_domain is not None:
        if provider.provider_type == AuthProviderType.OIDC_GOOGLE and not body.email_domain.strip():
            raise HTTPException(status_code=400, detail="Google Workspace needs your email domain, like hospital.org")
        provider.email_domain = body.email_domain.lower().strip() if body.email_domain else None

    if body.is_enabled is not None:
        if provider.provider_type == AuthProviderType.PASSWORD and body.is_enabled is False:
            _check_password_disable_safe(db, provider.lab_id)
        provider.is_enabled = body.is_enabled

    after = {"provider_type": provider.provider_type.value, "is_enabled": provider.is_enabled, "email_domain": provider.email_domain}

    log_audit(
        db,
        lab_id=provider.lab_id,
        user_id=current_user.id,
        action="auth_provider.updated",
        entity_type="auth_provider",
        entity_id=provider.id,
        before_state=before,
        after_state=after,
    )

    db.commit()
    db.refresh(provider)
    provider.config = _sanitize_config_for_response(provider.config)
    return provider


# ── Public discovery endpoint ─────────────────────────────────────────────

discover_router = APIRouter(prefix="/api/auth", tags=["auth"])


@discover_router.post("/discover", response_model=DiscoverResponse)
@limiter.limit("10/minute")
def discover_providers(
    request: Request,
    body: DiscoverRequest,
    db: Session = Depends(get_db),
):
    """Which sign-in methods to offer for an email, for the second step of sign-in.

    Finds the person's lab (or, for someone without an account yet, a lab whose SSO is set
    up for their email domain) and returns its enabled methods. SSO methods are only offered
    when the lab has SSO switched on. Unknown emails get "password" so the response doesn't
    reveal who has an account. Rate-limited.
    """
    email = body.email.lower()
    domain = email.split("@")[1] if "@" in email else None
    if not domain:
        return DiscoverResponse(providers=["password"])

    # Look up the user to scope providers to their lab
    user = find_login_user(db, email)
    if user and user.lab_id:
        lab_id = user.lab_id
    else:
        # No user found — fall back to domain-based lookup for the lab
        provider_row = db.query(LabAuthProvider).filter(
            func.lower(LabAuthProvider.email_domain) == domain,
            LabAuthProvider.is_enabled.is_(True),
        ).first()
        lab_id = provider_row.lab_id if provider_row else None

    if not lab_id:
        return DiscoverResponse(providers=["password"])

    lab = db.query(Lab).filter(Lab.id == lab_id).first()
    sso_enabled = (lab.settings or {}).get("sso_enabled", False) if lab else False

    providers_q = db.query(LabAuthProvider).filter(
        LabAuthProvider.lab_id == lab_id,
        LabAuthProvider.is_enabled.is_(True),
    ).all()

    seen = set()
    provider_types = []
    for p in providers_q:
        pval = p.provider_type.value
        if pval in seen:
            continue
        seen.add(pval)
        if p.provider_type == AuthProviderType.PASSWORD or sso_enabled:
            provider_types.append(pval)

    if "password" not in provider_types and password_enabled(db, lab_id):
        provider_types.insert(0, "password")

    return DiscoverResponse(providers=provider_types)
