"""Sign-in and accounts: password sign-in, the signed-in user, switching labs, self-service
sign-up, first-run setup, invites and password resets, user management, and super admin
support access.

Sessions are JWTs in an httpOnly cookie. Setting a user's `sessions_revoked_at` ends every
session issued before it, which is how a password change or reset signs the person out
elsewhere.
"""

import logging
import secrets
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from slowapi import Limiter
from slowapi.util import get_remote_address
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, aliased

from app.core.config import settings
from app.core.database import get_db
from app.core.security import (
    create_access_token,
    decode_access_token,
    generate_invite_token,
    hash_password,
    verify_password,
)
from app.middleware.auth import COOKIE_NAME, get_current_user, require_role, revoke_session, same_session
from app.models.models import AuthProviderType, Lab, LabAuthProvider, User, UserRole
from app.routers.auth_providers import password_enabled
from app.services.audit import log_audit, snapshot_lab, snapshot_user
from app.services.storage import create_temporary_storage
from app.services import lab_seat_service, sso_service
from app.services.email import (
    send_admin_access_changed_email,
    send_forgot_password_email,
    send_invite_email,
    send_reset_email,
)
from app.schemas.schemas import (
    AcceptInviteRequest,
    ChangePasswordRequest,
    ForgotPasswordRequest,
    ImpersonateRequest,
    ImpersonateResponse,
    LabSeatOut,
    LoginRequest,
    ResetPasswordResponse,
    RoleUpdateRequest,
    SetupRequest,
    SignupRequest,
    SwitchLabRequest,
    TokenResponse,
    UserCreate,
    UserCreateResponse,
    UserOut,
    UserUpdateRequest,
)

logger = logging.getLogger("labaid")
limiter = Limiter(key_func=get_remote_address)

router = APIRouter(prefix="/api/auth", tags=["auth"])

# Role hierarchy for scope checks (higher index = higher privilege)
_ROLE_RANK = {
    UserRole.READ_ONLY: 0,
    UserRole.TECH: 1,
    UserRole.SUPERVISOR: 2,
    UserRole.LAB_ADMIN: 3,
    UserRole.SUPER_ADMIN: 4,
}

_ROLE_LABEL = {
    UserRole.READ_ONLY: "Read Only",
    UserRole.TECH: "Tech",
    UserRole.SUPERVISOR: "Supervisor",
    UserRole.LAB_ADMIN: "Lab Admin",
    UserRole.SUPER_ADMIN: "Super Admin",
}

MIN_PASSWORD_LENGTH = 10


def _check_lab_keeps_an_admin(db: Session, lab_id: UUID, leaving_id: UUID) -> None:
    """Raise unless the lab has a usable lab admin besides ``leaving_id``.

    A seat (a person's row in a sister lab) only works while its home login
    is active, so a seat whose home row is deactivated doesn't count.
    """
    home = aliased(User)
    # Lock every active admin row in the lab, the leaving one included, so two
    # admins removing each other at the same moment wait for one another
    # instead of each seeing the other as the one who remains.
    admins = (
        db.query(User.id)
        .outerjoin(home, home.id == User.primary_user_id)
        .filter(
            User.lab_id == lab_id,
            User.role == UserRole.LAB_ADMIN,
            User.is_active.is_(True),
            or_(User.primary_user_id.is_(None), home.is_active.is_(True)),
        )
        .with_for_update(of=User)
        .all()
    )
    if not any(admin_id != leaving_id for (admin_id,) in admins):
        raise HTTPException(status_code=400, detail="A lab needs at least one active lab admin")


def _require_another_active_admin(db: Session, target: User, deactivating: bool) -> None:
    """Refuse to demote or deactivate a lab's last active lab admin.

    Lab admins may remove a fellow admin (staff turnover is routine), but a
    lab with no active admin could no longer manage users or billing.
    Deactivating a home login also switches off that person's seats, so each
    sister lab where they are an admin must keep another one too.
    """
    if not target.is_active or not target.lab_id:
        return
    if target.role == UserRole.LAB_ADMIN:
        _check_lab_keeps_an_admin(db, target.lab_id, target.id)
    if deactivating and target.primary_user_id is None:
        seats = db.query(User).filter(
            User.primary_user_id == target.id,
            User.role == UserRole.LAB_ADMIN,
            User.is_active.is_(True),
        ).all()
        for seat in seats:
            _check_lab_keeps_an_admin(db, seat.lab_id, seat.id)


def _validate_password(pw: str) -> None:
    """Enforce password policy. Raises HTTPException on failure."""
    errors = []
    if len(pw) < MIN_PASSWORD_LENGTH:
        errors.append(f"at least {MIN_PASSWORD_LENGTH} characters")
    if not any(c.isupper() for c in pw):
        errors.append("one uppercase letter")
    if not any(c.islower() for c in pw):
        errors.append("one lowercase letter")
    if not any(c.isdigit() for c in pw):
        errors.append("one digit")
    if errors:
        raise HTTPException(
            status_code=400,
            detail=f"Password must contain {', '.join(errors)}",
        )

_DEMO_BLOCKED = "This action is not available in demo mode."


def _check_demo(db: Session, lab_id) -> None:
    """Raise 403 if the lab is a demo lab."""
    if not lab_id:
        return
    lab = db.query(Lab).filter(Lab.id == lab_id).first()
    if lab and lab.is_demo:
        raise HTTPException(status_code=403, detail=_DEMO_BLOCKED)


def _set_auth_cookies(response: Response, token: str) -> None:
    """Set HttpOnly JWT cookie on the response.

    CSRF protection is handled by SameSite=lax rather than double-submit
    cookies (the cookie name __session dates from the old Firebase Hosting
    setup, which stripped every other cookie).
    """
    max_age = settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite=settings.COOKIE_SAMESITE,
        domain=settings.COOKIE_DOMAIN,
        max_age=max_age,
        path="/",
    )


def _clear_auth_cookies(response: Response) -> None:
    """Clear auth cookies."""
    response.delete_cookie(key=COOKIE_NAME, path="/", domain=settings.COOKIE_DOMAIN)


def _audit_account_event(
    db: Session, user: User, action: str, *, lab_id=None, entity_id=None, note: str | None = None
) -> None:
    """Audit a sign-in or password event in the lab it happened in.

    ``lab_id`` defaults to the person's own lab. A super admin outside any
    lab has no lab audit log to write to (``audit_log.lab_id`` must name a
    lab), so the event goes to the application log instead. The caller
    commits.
    """
    lab_id = lab_id or user.lab_id
    if lab_id is None:
        logger.info("Account event %s for platform admin %s", action, user.id)
        return
    log_audit(
        db,
        lab_id=lab_id,
        user_id=user.id,
        action=action,
        entity_type="user",
        entity_id=entity_id or user.id,
        note=note,
    )


@router.post("/login", response_model=TokenResponse)
@limiter.limit("5/minute")
def login(request: Request, response: Response, body: LoginRequest, db: Session = Depends(get_db)):
    """Sign in with email and password (5 tries a minute per IP).

    Five wrong passwords lock the account for 15 minutes, and every failure and lockout is
    audited. Unknown emails get the same answer as a wrong password, so the form can't be
    used to find accounts. A lab that has turned password sign-in off refuses it here, and
    an expired demo lab's user is deactivated instead of signed in.
    """
    user = lab_seat_service.find_login_user(db, body.email)
    if user and not user.is_active:
        user = None

    # Check lockout before password verification
    if user and user.locked_until:
        lock_time = user.locked_until
        if lock_time.tzinfo is None:
            lock_time = lock_time.replace(tzinfo=timezone.utc)
        remaining = (lock_time - datetime.now(timezone.utc)).total_seconds()
        if remaining > 0:
            minutes = max(1, int(remaining // 60) + 1)
            raise HTTPException(
                status_code=423,
                detail=f"Account locked. Try again in {minutes} minute{'s' if minutes != 1 else ''}.",
            )

    if not user or not verify_password(body.password, user.hashed_password):
        # Track failed attempts
        if user:
            user.failed_login_attempts = (user.failed_login_attempts or 0) + 1
            _audit_account_event(db, user, "user.login_failed", note=f"Failed attempt {user.failed_login_attempts}")
            if user.failed_login_attempts >= 5:
                user.locked_until = datetime.now(timezone.utc) + timedelta(minutes=15)
                _audit_account_event(db, user, "user.locked_out", note="Locked for 15 minutes after 5 failed attempts")
            db.commit()
        else:
            # No lab to file this under; the email itself is not logged.
            logger.warning("Failed sign-in for an email with no active account")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
        )

    # Reset on successful login
    if user.failed_login_attempts:
        user.failed_login_attempts = 0
        user.locked_until = None

    if user.lab_id:
        if not password_enabled(db, user.lab_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Password login is disabled for this lab. Please use SSO.",
            )
        lab = db.query(Lab).filter(Lab.id == user.lab_id).first()
        if lab and lab.is_demo and lab.demo_expires_at and lab.demo_expires_at < datetime.now(timezone.utc):
            lab.demo_status = "expired"
            user.is_active = False
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Your demo has expired. Request a new demo at labaid.io",
            )

    _audit_account_event(db, user, "user.login", note="Password sign-in")
    db.commit()

    token = create_access_token(
        {"sub": str(user.id), "lab_id": str(user.lab_id) if user.lab_id else None, "role": user.role.value}
    )
    _set_auth_cookies(response, token)
    # Still return token in body for backward compatibility (mobile clients, etc.)
    return TokenResponse(access_token=token)


@router.post("/forgot-password")
@limiter.limit("5/minute")
def forgot_password(request: Request, body: ForgotPasswordRequest, db: Session = Depends(get_db)):
    """Send a password-reset link if the email matches an active user."""
    user = lab_seat_service.find_login_user(db, body.email)

    if user and user.is_active:
        if user.lab_id:
            lab = db.query(Lab).filter(Lab.id == user.lab_id).first()
            if lab and lab.is_demo:
                return {"message": "If that email is registered, a password reset link has been sent."}
        invite_token = generate_invite_token()
        user.invite_token = invite_token
        user.invite_token_expires_at = datetime.now(timezone.utc) + timedelta(hours=24)

        _audit_account_event(db, user, "user.forgot_password_requested")

        db.commit()

        send_forgot_password_email(user.email, user.full_name, invite_token)

    return {"message": "If that email is registered, a password reset link has been sent."}


@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    """Sign out: end this session on the server and clear the cookie.

    Clearing the cookie alone would leave a copied token working until it
    expired, so the session id is recorded as revoked.
    """
    auth_header = request.headers.get("authorization", "")
    token = auth_header[7:] if auth_header.startswith("Bearer ") else request.cookies.get(COOKIE_NAME)
    payload = decode_access_token(token) if token else None
    if payload:
        revoke_session(db, payload)
        db.commit()
    _clear_auth_cookies(response)
    return {"detail": "Logged out"}


@router.get("/me", response_model=UserOut)
def get_me(current_user: User = Depends(get_current_user)):
    """The signed-in user, as the app loads it on start."""
    return current_user


@router.get("/my-labs", response_model=list[LabSeatOut])
def my_labs(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Labs the signed-in person can switch to. Empty for super admins."""
    return sso_service.lab_switcher_entries(db, current_user)


@router.post("/switch-lab", response_model=TokenResponse)
def switch_lab(
    body: SwitchLabRequest,
    response: Response,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Start a session in another lab where the person holds an active seat.

    The new session belongs to that lab's seat, so its role and every
    lab-scoped query follow from the seat. Labs that require SSO can't be
    entered this way: the lab switcher sends the person through that lab's
    identity provider instead (``/api/auth/sso/{type}/authorize?lab_id=``).
    """
    if getattr(current_user, "_is_impersonating", False) or current_user.role == UserRole.SUPER_ADMIN:
        raise HTTPException(status_code=400, detail="Super admins switch labs through support access")
    found = lab_seat_service.find_seat(db, current_user, body.lab_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Lab not found")
    seat, lab = found
    if not password_enabled(db, lab.id):
        raise HTTPException(
            status_code=403,
            detail=f"{lab.name} requires single sign-on.",
        )
    token = create_access_token({
        "sub": str(seat.id), "lab_id": str(lab.id), "role": seat.role.value, **same_session(current_user),
    })
    _set_auth_cookies(response, token)
    return TokenResponse(access_token=token)


@router.post("/setup", response_model=UserOut)
@limiter.limit("3/minute")
def initial_setup(request: Request, body: SetupRequest, response: Response, db: Session = Depends(get_db)):
    """One-time setup: create the platform super admin. Only works if no super admin exists."""
    existing = db.query(User).filter(User.role == UserRole.SUPER_ADMIN).first()
    if existing:
        raise HTTPException(status_code=400, detail="Setup already completed")

    _validate_password(body.password)

    user = User(
        lab_id=None,
        email=body.email.lower(),
        hashed_password=hash_password(body.password),
        full_name=body.full_name,
        role=UserRole.SUPER_ADMIN,
        must_change_password=False,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    # Auto-login after setup
    token = create_access_token(
        {"sub": str(user.id), "lab_id": None, "role": user.role.value}
    )
    _set_auth_cookies(response, token)

    return user


@router.post("/users", response_model=UserCreateResponse)
def create_user(
    body: UserCreate,
    lab_id: UUID | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_role(UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN)
    ),
):
    """Add a person to a lab (lab admins for their own lab, the super admin for any lab).

    Nobody can create a role above their own. If the email already has an account in a lab
    of the same organization, the person gets a seat in this lab instead of a second
    account. Otherwise they are emailed a 24-hour invite to set a password, except in
    SSO-only labs, where they just sign in through the lab's identity provider.
    """
    _check_demo(db, current_user.lab_id)

    # Scope check: can't create users above your own role level
    if _ROLE_RANK.get(body.role, 0) > _ROLE_RANK[current_user.role]:
        raise HTTPException(
            status_code=403,
            detail="Cannot create a user with a higher role than your own",
        )
    # Only super admin can create other super admins
    if body.role == UserRole.SUPER_ADMIN and current_user.role != UserRole.SUPER_ADMIN:
        raise HTTPException(status_code=403, detail="Only super admins can create super admins")

    if current_user.role == UserRole.SUPER_ADMIN:
        if not lab_id:
            raise HTTPException(status_code=400, detail="Super admin must specify lab_id")
        target_lab_id = lab_id
    else:
        target_lab_id = current_user.lab_id

    existing = lab_seat_service.find_login_user(db, body.email)
    if existing:
        # Someone from a sister lab joins with their existing login; anyone
        # else's email stays taken, as before organizations existed.
        if not (
            target_lab_id
            and existing.lab_id
            and lab_seat_service.labs_share_organization(db, existing.lab_id, target_lab_id)
        ):
            raise HTTPException(status_code=400, detail="Email already registered")
        seat = lab_seat_service.add_seat(db, home=existing, lab_id=target_lab_id, role=body.role, actor=current_user)
        db.commit()
        db.refresh(seat)
        return UserCreateResponse(
            id=seat.id,
            lab_id=seat.lab_id,
            email=seat.email,
            full_name=seat.full_name,
            role=seat.role,
            is_active=seat.is_active,
            must_change_password=False,
            primary_user_id=seat.primary_user_id,
            invite_sent=False,
            joined_existing_account=True,
        )

    sso_only = target_lab_id and not password_enabled(db, target_lab_id)

    if sso_only:
        user = User(
            lab_id=target_lab_id,
            email=body.email.lower(),
            hashed_password=hash_password(secrets.token_urlsafe(32)),
            full_name=body.full_name,
            role=body.role,
            must_change_password=False,
        )
    else:
        invite_token = generate_invite_token()
        user = User(
            lab_id=target_lab_id,
            email=body.email.lower(),
            hashed_password=hash_password(secrets.token_urlsafe(32)),
            full_name=body.full_name,
            role=body.role,
            must_change_password=True,
            invite_token=invite_token,
            invite_token_expires_at=datetime.now(timezone.utc) + timedelta(hours=24),
        )

    db.add(user)
    db.flush()

    log_audit(
        db,
        lab_id=target_lab_id,
        user_id=current_user.id,
        action="user.created",
        entity_type="user",
        entity_id=user.id,
        after_state=snapshot_user(user),
    )

    db.commit()
    db.refresh(user)

    success = False
    link = None
    if not sso_only:
        success, link = send_invite_email(user.email, user.full_name, invite_token)

    return UserCreateResponse(
        id=user.id,
        lab_id=user.lab_id,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        is_active=user.is_active,
        must_change_password=user.must_change_password,
        invite_sent=success,
        set_password_link=link if settings.EMAIL_BACKEND == "console" else None,
    )


@router.get("/users", response_model=list[UserOut])
def list_users(
    lab_id: UUID | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_role(UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR)
    ),
):
    """The users of the caller's lab (supervisors and admins). The super admin must name a lab."""
    if current_user.role == UserRole.SUPER_ADMIN:
        if not lab_id:
            raise HTTPException(status_code=400, detail="Super admin must specify lab_id")
        return db.query(User).filter(User.lab_id == lab_id).all()
    return db.query(User).filter(User.lab_id == current_user.lab_id).all()


@router.post("/users/{user_id}/reset-password", response_model=ResetPasswordResponse)
def reset_password(
    user_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_role(UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN)
    ),
):
    """Send a user a password reset link (lab admins and super admin), only for someone
    below the caller's role.

    The old password stops working at once and their sessions end. People with a seat from a
    sister lab are reset by their home lab, and SSO-only labs have no passwords to reset.
    The emailed link is never returned in the response.
    """
    _check_demo(db, current_user.lab_id)

    q = db.query(User).filter(User.id == user_id)
    if current_user.role != UserRole.SUPER_ADMIN:
        q = q.filter(User.lab_id == current_user.lab_id)
    target = q.first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")

    if target.primary_user_id is not None:
        raise HTTPException(
            status_code=400,
            detail="This person signs in through their home lab. Ask that lab's admin to reset their password.",
        )

    if not password_enabled(db, target.lab_id):
        raise HTTPException(status_code=403, detail="Password is disabled for this lab (SSO-only)")

    # A reset scrambles the current password, so a lab admin may not lock a
    # fellow admin out (same rule as changing their email in update_user).
    if _ROLE_RANK.get(target.role, 0) >= _ROLE_RANK[current_user.role]:
        raise HTTPException(
            status_code=403,
            detail="Cannot reset password of a user with your own or a higher role",
        )

    invite_token = generate_invite_token()
    target.hashed_password = hash_password(secrets.token_urlsafe(32))
    target.must_change_password = True
    # An admin reset is often a response to a compromised account, so it
    # signs the person out everywhere.
    target.sessions_revoked_at = datetime.now(timezone.utc)
    target.invite_token = invite_token
    target.invite_token_expires_at = datetime.now(timezone.utc) + timedelta(hours=24)

    log_audit(
        db,
        lab_id=target.lab_id or current_user.lab_id,
        user_id=current_user.id,
        action="user.password_reset",
        entity_type="user",
        entity_id=target.id,
        note=f"Password reset by {current_user.email}",
    )

    db.commit()

    success, link = send_reset_email(target.email, target.full_name, invite_token)

    return ResetPasswordResponse(
        email_sent=success,
        set_password_link=link if settings.EMAIL_BACKEND == "console" else None,
    )


@router.post("/accept-invite", response_model=TokenResponse)
@limiter.limit("5/minute")
def accept_invite(
    request: Request,
    response: Response,
    body: AcceptInviteRequest,
    db: Session = Depends(get_db),
):
    """Set a password from an invite or reset link (5 tries a minute per IP), then sign the
    person in. The token works once and for 24 hours, and older sessions end.
    """
    _validate_password(body.password)

    user = db.query(User).filter(
        User.invite_token == body.token,
        User.is_active.is_(True),
    ).first()
    if not user:
        raise HTTPException(status_code=400, detail="Invalid or expired invite link")
    # Demo magic links share the invite_token column. Setting a password with
    # one would give a login that skips the demo expiry and reset checks.
    _check_demo(db, user.lab_id)

    if user.lab_id and not password_enabled(db, user.lab_id):
        raise HTTPException(status_code=403, detail="Password is disabled for this lab. Please log in using SSO.")

    if user.invite_token_expires_at:
        expires = user.invite_token_expires_at
        now = datetime.now(timezone.utc)
        # Handle naive datetimes (e.g. from SQLite) by assuming UTC
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        if expires < now:
            raise HTTPException(status_code=400, detail="Invalid or expired invite link")

    user.hashed_password = hash_password(body.password)
    user.invite_token = None
    user.invite_token_expires_at = None
    user.must_change_password = False
    user.sessions_revoked_at = datetime.now(timezone.utc)

    _audit_account_event(db, user, "user.password_set_via_invite")

    db.commit()

    token = create_access_token(
        {"sub": str(user.id), "lab_id": str(user.lab_id) if user.lab_id else None, "role": user.role.value}
    )
    _set_auth_cookies(response, token)
    return TokenResponse(access_token=token)


@router.post("/signup", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit("3/minute")
def signup(
    request: Request,
    response: Response,
    body: SignupRequest,
    db: Session = Depends(get_db),
):
    """Create a new lab on a 7-day trial with the person as its lab admin, then sign them in
    (3 a minute per IP).

    Email and lab name must be unused. The lab gets its temporary storage box and password
    sign-in. The Stripe trial subscription and the welcome email are attempted after the lab
    is saved, and a failure in either doesn't undo sign-up.
    """
    _validate_password(body.password)

    full_name = body.full_name.strip()
    lab_name = body.lab_name.strip()
    if not full_name:
        raise HTTPException(status_code=400, detail="Full name is required")
    if not lab_name:
        raise HTTPException(status_code=400, detail="Lab name is required")

    if db.query(User).filter(func.lower(User.email) == body.email.lower()).first():
        raise HTTPException(status_code=409, detail="An account with this email already exists")

    if db.query(Lab).filter(func.lower(Lab.name) == lab_name.lower()).first():
        raise HTTPException(status_code=409, detail="A lab with this name already exists")

    lab = Lab(name=lab_name)
    lab.trial_ends_at = datetime.now(timezone.utc) + timedelta(days=7)
    db.add(lab)
    db.flush()

    create_temporary_storage(db, lab.id)

    db.add(LabAuthProvider(
        lab_id=lab.id,
        provider_type=AuthProviderType.PASSWORD,
        config={},
        is_enabled=True,
    ))

    user = User(
        lab_id=lab.id,
        email=body.email.lower(),
        hashed_password=hash_password(body.password),
        full_name=full_name,
        role=UserRole.LAB_ADMIN,
        must_change_password=False,
    )
    db.add(user)
    db.flush()

    log_audit(db, lab_id=lab.id, user_id=user.id, action="lab.created",
              entity_type="lab", entity_id=lab.id, after_state=snapshot_lab(lab))
    log_audit(db, lab_id=lab.id, user_id=user.id, action="user.created",
              entity_type="user", entity_id=user.id, after_state=snapshot_user(user),
              note="Self-service signup")

    db.commit()

    if settings.STRIPE_SECRET_KEY and settings.STRIPE_PRICE_ID:
        try:
            from app.services.stripe_service import create_trial_subscription
            lab.billing_email = body.email.lower()
            sub_id = create_trial_subscription(db, lab)
            if sub_id:
                db.commit()
        except Exception:
            logger.warning("Failed to create Stripe trial for lab %s", lab.id)

    try:
        from app.services.email import send_trial_welcome_email
        trial_end = lab.trial_ends_at.strftime("%B %d, %Y") if lab.trial_ends_at else "7 days from now"
        send_trial_welcome_email(body.email.lower(), full_name, trial_end)
    except Exception:
        logger.warning("Failed to send trial welcome email for lab %s", lab.id)

    token = create_access_token(
        {"sub": str(user.id), "lab_id": str(lab.id), "role": user.role.value}
    )
    _set_auth_cookies(response, token)
    return TokenResponse(access_token=token)


@router.patch("/users/{user_id}/role", response_model=UserOut)
def update_user_role(
    user_id: UUID,
    body: RoleUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_role(UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN)
    ),
):
    """Change a user's role (lab admins and super admin). Nobody can change their own role,
    touch someone above them, or assign a role above their own, and a lab always keeps at
    least one active lab admin. A lab admin who loses that role is emailed.
    """
    _check_demo(db, current_user.lab_id)

    q = db.query(User).filter(User.id == user_id)
    if current_user.role != UserRole.SUPER_ADMIN:
        q = q.filter(User.lab_id == current_user.lab_id)
    target = q.first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")

    # Can't change your own role
    if target.id == current_user.id:
        raise HTTPException(status_code=403, detail="Cannot change your own role")

    # A lab admin may change a fellow admin's role, but not a super admin's.
    if _ROLE_RANK.get(target.role, 0) > _ROLE_RANK[current_user.role]:
        raise HTTPException(status_code=403, detail="Cannot change the role of a user with a higher role")

    if body.role != UserRole.LAB_ADMIN:
        _require_another_active_admin(db, target, deactivating=False)

    # Can't assign a role above your own
    if _ROLE_RANK.get(body.role, 0) > _ROLE_RANK[current_user.role]:
        raise HTTPException(status_code=403, detail="Cannot assign a role higher than your own")

    # Only super admin can assign super admin
    if body.role == UserRole.SUPER_ADMIN and current_user.role != UserRole.SUPER_ADMIN:
        raise HTTPException(status_code=403, detail="Only super admins can assign super admin role")

    before = snapshot_user(target)
    target.role = body.role
    log_audit(
        db,
        lab_id=target.lab_id or current_user.lab_id,
        user_id=current_user.id,
        action="user.role_changed",
        entity_type="user",
        entity_id=target.id,
        before_state=before,
        after_state=snapshot_user(target),
        note=f"Role changed from {before['role']} to {body.role.value} by {current_user.email}",
    )
    db.commit()
    db.refresh(target)
    # An admin who loses admin rights hears about it from LabAid, not by
    # finding the Users page gone.
    if before["role"] == UserRole.LAB_ADMIN.value and body.role != UserRole.LAB_ADMIN:
        send_admin_access_changed_email(
            target.email, target.full_name, current_user.full_name, f"changed your role to {_ROLE_LABEL[body.role]}"
        )
    return target


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(
    user_id: UUID,
    body: UserUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_role(UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN)
    ),
):
    """Change a user's email or deactivate or reactivate them (lab admins and super admin).

    The same rank rules as role changes apply, and an admin can't change a peer admin's
    email. A lab always keeps an active lab admin. Email changes on a home account carry
    over to its sister-lab seats; a seat's email is managed in its home lab. A deactivated
    lab admin is emailed.
    """
    _check_demo(db, current_user.lab_id)

    q = db.query(User).filter(User.id == user_id)
    if current_user.role != UserRole.SUPER_ADMIN:
        q = q.filter(User.lab_id == current_user.lab_id)
    target = q.first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")

    if target.id == current_user.id:
        raise HTTPException(status_code=403, detail="Cannot modify your own account here")

    if _ROLE_RANK.get(target.role, 0) > _ROLE_RANK[current_user.role]:
        raise HTTPException(status_code=403, detail="Cannot modify a user with a higher role")
    # Deactivating a fellow admin is allowed; taking over their login by
    # changing its email is not.
    peer = _ROLE_RANK.get(target.role, 0) == _ROLE_RANK[current_user.role]
    if peer and body.email is not None and body.email.lower() != target.email:
        raise HTTPException(status_code=403, detail="Cannot change the email of a user with your own role")
    if body.is_active is False:
        _require_another_active_admin(db, target, deactivating=True)

    before = snapshot_user(target)
    changes: list[str] = []

    if body.email is not None:
        new_email = body.email.lower()
        if new_email != target.email:
            if target.primary_user_id is not None:
                raise HTTPException(
                    status_code=400,
                    detail="This person's email is managed in their home lab.",
                )
            existing = db.query(User).filter(
                func.lower(User.email) == new_email,
                User.id != target.id,
                User.primary_user_id.is_distinct_from(target.id),
            ).first()
            if existing:
                raise HTTPException(status_code=400, detail="Email already registered")
            target.email = new_email
            changes.append(f"email changed from {before['email']} to {new_email}")

    if body.is_active is not None and body.is_active != target.is_active:
        if body.is_active and target.primary_user_id is not None:
            lab_seat_service.check_seat_reactivation(db, target)
        target.is_active = body.is_active
        changes.append("deactivated" if not body.is_active else "reactivated")

    if not changes:
        return target

    log_audit(
        db,
        lab_id=target.lab_id or current_user.lab_id,
        user_id=current_user.id,
        action="user.updated",
        entity_type="user",
        entity_id=target.id,
        before_state=before,
        after_state=snapshot_user(target),
        note=f"{'; '.join(changes)} by {current_user.email}",
    )
    if target.primary_user_id is None:
        lab_seat_service.sync_seat_emails(db, target, current_user)
    db.commit()
    db.refresh(target)
    if target.role == UserRole.LAB_ADMIN and "deactivated" in changes:
        send_admin_access_changed_email(
            target.email, target.full_name, current_user.full_name, "deactivated your account"
        )
    return target


@router.post("/change-password")
def change_password(
    body: ChangePasswordRequest,
    response: Response,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Change the signed-in person's password and end their other sessions. The current
    password is needed unless they must replace a temporary one. A sister-lab seat changes
    the password of the home account it signs in with.
    """
    _check_demo(db, current_user.lab_id)

    # The password lives on the home row, even when signed in to another lab.
    login_user = current_user
    if current_user.primary_user_id is not None:
        login_user = db.get(User, current_user.primary_user_id)

    # Require current password unless this is a forced first-login change
    if not login_user.must_change_password:
        if not body.current_password:
            raise HTTPException(status_code=400, detail="Current password is required")
        if not verify_password(body.current_password, login_user.hashed_password):
            raise HTTPException(status_code=400, detail="Current password is incorrect")

    _validate_password(body.new_password)

    login_user.hashed_password = hash_password(body.new_password)
    login_user.must_change_password = False
    # Sign out every other session; the fresh token issued below keeps this one.
    login_user.sessions_revoked_at = datetime.now(timezone.utc)

    _audit_account_event(db, current_user, "user.password_changed", entity_id=login_user.id)

    db.commit()

    # Issue new cookie with fresh token
    token = create_access_token(
        {"sub": str(current_user.id), "lab_id": str(current_user.lab_id) if current_user.lab_id else None, "role": current_user.role.value}
    )
    _set_auth_cookies(response, token)

    return {"detail": "Password changed successfully"}


@router.post("/impersonate", response_model=ImpersonateResponse)
def impersonate_lab(
    body: ImpersonateRequest,
    response: Response,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.SUPER_ADMIN)),
):
    """Generate a support JWT scoped to a specific lab for troubleshooting."""
    lab = db.query(Lab).filter(Lab.id == body.lab_id).first()
    if not lab:
        raise HTTPException(status_code=404, detail="Lab not found")

    lab_settings = lab.settings or {}
    has_users = db.query(User).filter(User.lab_id == lab.id).count() > 0
    if has_users and not lab_settings.get("support_access_enabled"):
        raise HTTPException(
            status_code=403,
            detail="Support access is not enabled for this lab",
        )

    # Generate a JWT with the lab_id and impersonating flag
    token = create_access_token({
        "sub": str(current_user.id),
        "lab_id": str(lab.id),
        "role": UserRole.SUPER_ADMIN.value,
        "impersonating": True,
        **same_session(current_user),
    })

    _set_auth_cookies(response, token)

    log_audit(
        db,
        lab_id=lab.id,
        user_id=current_user.id,
        action="support.impersonate_start",
        entity_type="lab",
        entity_id=lab.id,
        is_support_action=True,
    )
    db.commit()

    return ImpersonateResponse(token=token, lab_id=lab.id, lab_name=lab.name)


@router.post("/end-impersonate")
def end_impersonate(
    response: Response,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.SUPER_ADMIN)),
):
    """End impersonation and return a clean super admin JWT."""
    # Log the end of impersonation if currently impersonating
    if getattr(current_user, "_is_impersonating", False) and current_user.lab_id:
        log_audit(
            db,
            lab_id=current_user.lab_id,
            user_id=current_user.id,
            action="support.impersonate_end",
            entity_type="lab",
            entity_id=current_user.lab_id,
            is_support_action=True,
        )
        db.commit()

    # Generate a clean super admin token (no lab_id, no impersonating)
    token = create_access_token({
        "sub": str(current_user.id),
        "lab_id": None,
        "role": UserRole.SUPER_ADMIN.value,
        **same_session(current_user),
    })

    _set_auth_cookies(response, token)

    return {"token": token}
