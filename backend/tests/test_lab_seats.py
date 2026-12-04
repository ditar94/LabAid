"""People who work in several labs of one organization.

A person keeps one login (their home row) and holds an extra seat in each
sister lab. These tests pin down who can be added, how switching works, and
that a session only ever reaches the lab of its current seat.
"""

import json
import uuid

import pytest

from app.core.security import create_access_token, hash_password
from app.models.models import (
    Antibody,
    AuditLog,
    AuthProviderType,
    Lab,
    LabAuthProvider,
    Organization,
    User,
    UserRole,
)
from tests.test_tenant_isolation import CROSS_LAB_REQUESTS, _fill, other_lab  # noqa: F401


def _bearer(user):
    """Bearer headers for a user or seat, minted directly so tests skip the rate-limited login."""
    return {"Authorization": f"Bearer {create_access_token({'sub': str(user.id), 'lab_id': str(user.lab_id), 'role': user.role.value})}"}


@pytest.fixture()
def org(db, lab):
    """An organization holding the test lab and a sister lab with its own admin."""
    organization = Organization(id=uuid.uuid4(), name="Path Network")
    sister = Lab(id=uuid.uuid4(), name="Sister Lab", is_active=True, settings={"storage_enabled": True},
                 organization_id=organization.id)
    lab.organization_id = organization.id
    sister_admin = User(
        id=uuid.uuid4(), lab_id=sister.id, email="sister-admin@test.com",
        hashed_password=hash_password("password123"), full_name="Sister Admin",
        role=UserRole.LAB_ADMIN, is_active=True, must_change_password=False,
    )
    db.add_all([organization, sister, sister_admin])
    db.commit()
    return {"org": organization, "sister": sister, "sister_admin": sister_admin}


@pytest.fixture()
def seat(client, db, org, admin_user):
    """The test lab's admin, added to the sister lab as a tech."""
    res = client.post(
        "/api/auth/users",
        headers=_bearer(org["sister_admin"]),
        json={"email": admin_user.email, "full_name": "ignored", "role": "tech"},
    )
    assert res.status_code == 200, res.text
    return db.get(User, uuid.UUID(res.json()["id"]))


def _login(client, email, password):
    """Sign in through the API."""
    return client.post("/api/auth/login", json={"email": email, "password": password})


def _switch(client, headers, lab_id):
    """Switch the session to another lab through the API."""
    return client.post("/api/auth/switch-lab", headers=headers, json={"lab_id": str(lab_id)})


# ── Adding someone from a sister lab ─────────────────────────────────────────


def test_existing_person_from_sister_lab_gets_a_seat(client, db, org, admin_user, seat):
    assert seat.lab_id == org["sister"].id
    assert seat.primary_user_id == admin_user.id
    assert seat.role == UserRole.TECH
    assert seat.email == admin_user.email
    assert seat.full_name == admin_user.full_name
    audit = db.query(AuditLog).filter(AuditLog.action == "user.seat_added").one()
    assert audit.lab_id == org["sister"].id
    assert audit.user_id == org["sister_admin"].id
    assert audit.entity_id == seat.id


def test_add_response_says_no_invite_was_sent(client, org, admin_user):
    res = client.post(
        "/api/auth/users", headers=_bearer(org["sister_admin"]),
        json={"email": admin_user.email.upper(), "full_name": "x", "role": "supervisor"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["joined_existing_account"] is True
    assert body["invite_sent"] is False
    assert body["primary_user_id"] == str(admin_user.id)


def test_person_from_unrelated_lab_stays_taken(client, db, org, other_lab):  # noqa: F811 (shared fixture)
    res = client.post(
        "/api/auth/users", headers=_bearer(org["sister_admin"]),
        json={"email": "other@test.com", "full_name": "x", "role": "tech"},
    )
    assert res.status_code == 400
    assert res.json()["detail"] == "Email already registered"
    assert db.query(User).filter(User.primary_user_id.isnot(None)).count() == 0


def test_labs_without_organization_do_not_share_people(client, db, lab, admin_user):
    lone = Lab(id=uuid.uuid4(), name="Lone Lab", is_active=True, settings={})
    lone_admin = User(id=uuid.uuid4(), lab_id=lone.id, email="lone@test.com",
                      hashed_password=hash_password("x"), full_name="Lone", role=UserRole.LAB_ADMIN,
                      is_active=True, must_change_password=False)
    db.add_all([lone, lone_admin])
    db.commit()
    res = client.post("/api/auth/users", headers=_bearer(lone_admin),
                      json={"email": admin_user.email, "full_name": "x", "role": "tech"})
    assert res.status_code == 400
    assert res.json()["detail"] == "Email already registered"


def test_second_seat_in_same_lab_is_refused(client, org, admin_user, seat):
    res = client.post("/api/auth/users", headers=_bearer(org["sister_admin"]),
                      json={"email": admin_user.email, "full_name": "x", "role": "tech"})
    assert res.status_code == 400
    assert "already has an account" in res.json()["detail"]


def test_person_cannot_be_added_again_to_their_home_lab(client, db, org, lab, admin_user):
    other_admin = User(id=uuid.uuid4(), lab_id=lab.id, email="second-admin@test.com",
                       hashed_password=hash_password("x"), full_name="Second", role=UserRole.LAB_ADMIN,
                       is_active=True, must_change_password=False)
    db.add(other_admin)
    db.commit()
    res = client.post("/api/auth/users", headers=_bearer(other_admin),
                      json={"email": admin_user.email, "full_name": "x", "role": "tech"})
    assert res.status_code == 400


def test_tech_cannot_add_people(client, db, org, admin_user):
    tech = User(id=uuid.uuid4(), lab_id=org["sister"].id, email="tech@sister.com",
                hashed_password=hash_password("x"), full_name="Tech", role=UserRole.TECH,
                is_active=True, must_change_password=False)
    db.add(tech)
    db.commit()
    res = client.post("/api/auth/users", headers=_bearer(tech),
                      json={"email": admin_user.email, "full_name": "x", "role": "tech"})
    assert res.status_code == 403


def test_seat_role_cannot_exceed_adding_admins_role(client, db, org, admin_user):
    supervisor = User(id=uuid.uuid4(), lab_id=org["sister"].id, email="sup@sister.com",
                      hashed_password=hash_password("x"), full_name="Sup", role=UserRole.SUPERVISOR,
                      is_active=True, must_change_password=False)
    db.add(supervisor)
    db.commit()
    res = client.post("/api/auth/users", headers=_bearer(org["sister_admin"]),
                      json={"email": admin_user.email, "full_name": "x", "role": "super_admin"})
    assert res.status_code == 403


def test_seat_shows_in_sister_lab_user_list_only(client, org, admin_user, seat, auth_headers):
    sister_list = client.get("/api/auth/users", headers=_bearer(org["sister_admin"])).json()
    assert str(seat.id) in [u["id"] for u in sister_list]
    home_list = client.get("/api/auth/users", headers=auth_headers).json()
    assert str(seat.id) not in [u["id"] for u in home_list]


# ── Signing in and switching ─────────────────────────────────────────────────


def test_login_uses_home_row(client, admin_user, seat):
    res = _login(client, admin_user.email, "password123")
    assert res.status_code == 200
    me = client.get("/api/auth/me").json()
    assert me["id"] == str(admin_user.id)


def test_my_labs_lists_every_active_seat(client, org, lab, admin_user, seat, auth_headers):
    res = client.get("/api/auth/my-labs", headers=auth_headers)
    assert res.status_code == 200
    labs = {row["lab_name"]: row for row in res.json()}
    assert set(labs) == {"Test Lab", "Sister Lab"}
    assert labs["Test Lab"]["is_current"] is True
    assert labs["Test Lab"]["role"] == "lab_admin"
    assert labs["Sister Lab"]["is_current"] is False
    assert labs["Sister Lab"]["role"] == "tech"


def test_my_labs_for_single_lab_user(client, admin_user, auth_headers):
    res = client.get("/api/auth/my-labs", headers=auth_headers)
    assert [row["lab_name"] for row in res.json()] == ["Test Lab"]


def test_switch_starts_session_as_the_seat(client, org, admin_user, seat, auth_headers):
    res = _switch(client, auth_headers, org["sister"].id)
    assert res.status_code == 200, res.text
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {res.json()['access_token']}"}).json()
    assert me["id"] == str(seat.id)
    assert me["lab_id"] == str(org["sister"].id)
    assert me["role"] == "tech"


def test_switch_back_to_home_lab(client, org, lab, admin_user, seat):
    res = _switch(client, _bearer(seat), lab.id)
    assert res.status_code == 200
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {res.json()['access_token']}"}).json()
    assert me["id"] == str(admin_user.id)
    assert me["role"] == "lab_admin"


def test_switch_to_lab_without_a_seat_is_404(client, org, admin_user, auth_headers, other_lab):  # noqa: F811 (shared fixture)
    res = _switch(client, auth_headers, other_lab["lab"].id)
    assert res.status_code == 404
    res = _switch(client, auth_headers, org["sister"].id)  # no seat added yet
    assert res.status_code == 404


def test_switch_to_deactivated_seat_is_404(client, db, org, admin_user, seat, auth_headers):
    seat.is_active = False
    db.commit()
    assert _switch(client, auth_headers, org["sister"].id).status_code == 404
    assert "Sister Lab" not in client.get("/api/auth/my-labs", headers=auth_headers).text


def test_switch_to_suspended_lab_is_404(client, db, org, admin_user, seat, auth_headers):
    org["sister"].is_active = False
    db.commit()
    assert _switch(client, auth_headers, org["sister"].id).status_code == 404


def test_switch_into_sso_only_lab_is_refused(client, db, org, admin_user, seat, auth_headers):
    db.add(LabAuthProvider(lab_id=org["sister"].id, provider_type=AuthProviderType.PASSWORD,
                           is_enabled=False, config={}))
    db.commit()
    res = _switch(client, auth_headers, org["sister"].id)
    assert res.status_code == 403
    assert "single sign-on" in res.json()["detail"]


def test_super_admin_cannot_switch(client, super_token, org):
    res = _switch(client, {"Authorization": f"Bearer {super_token}"}, org["sister"].id)
    assert res.status_code == 400


def test_seat_stops_working_when_home_row_is_deactivated(client, db, admin_user, seat):
    headers = _bearer(seat)
    assert client.get("/api/auth/me", headers=headers).status_code == 200
    admin_user.is_active = False
    db.commit()
    assert client.get("/api/auth/me", headers=headers).status_code == 401


def test_seat_cannot_log_in_by_itself(client, db, admin_user, seat):
    # Even if the seat had a known password, login only looks at home rows.
    seat.hashed_password = hash_password("seat-password-1A")
    db.commit()
    assert _login(client, admin_user.email, "seat-password-1A").status_code == 401


def test_login_skips_seats_that_share_the_email(client, db, lab, admin_user, seat):
    # A stale seat still carries an address that now belongs to someone else's
    # login. Login must find that person, not the older seat.
    admin_user.email = "moved@test.com"
    newcomer = User(id=uuid.uuid4(), lab_id=lab.id, email="admin@test.com",
                    hashed_password=hash_password("Newcomer-Pass1"), full_name="Newcomer",
                    role=UserRole.TECH, is_active=True, must_change_password=False)
    db.add(newcomer)
    db.commit()
    assert _login(client, "admin@test.com", "Newcomer-Pass1").status_code == 200
    assert client.get("/api/auth/me").json()["id"] == str(newcomer.id)


# ── A switched session only reaches its current lab ──────────────────────────


@pytest.fixture()
def home_records(db, lab):
    """A reagent in the person's home lab, which their seat in a sister lab must not see."""
    antibody = Antibody(id=uuid.uuid4(), lab_id=lab.id, target="CD19", fluorochrome="APC")
    db.add(antibody)
    db.commit()
    return antibody


@pytest.mark.parametrize("method,path,body,detail", CROSS_LAB_REQUESTS)
def test_seat_cannot_reach_unrelated_lab(client, db, org, seat, other_lab, method, path, body, detail):  # noqa: F811 (shared fixture)
    # Lab admin in the sister lab, so only the lab boundary can refuse.
    org["sister"].settings = {"storage_enabled": True}
    seat.role = UserRole.LAB_ADMIN
    db.commit()
    ids = {k: v for k, v in other_lab.items() if k != "lab"}
    res = client.request(method, path.format(**ids), headers=_bearer(seat), json=_fill(body, ids))
    assert res.status_code == 404, res.text
    assert res.json()["detail"] == detail


def test_seat_session_does_not_see_home_lab_data(client, org, seat, home_records):
    res = client.get("/api/antibodies/", headers=_bearer(seat))
    assert res.status_code == 200
    assert str(home_records.id) not in res.text
    assert client.get(f"/api/antibodies/{home_records.id}", headers=_bearer(seat)).status_code == 404


def test_seat_role_applies_in_sister_lab(client, org, seat):
    # Lab admin at home, tech here: admin-only actions are refused.
    res = client.get("/api/auth/users", headers=_bearer(seat))
    assert res.status_code == 403


def test_forged_lab_claim_on_seat_token_is_ignored(client, seat, home_records):
    token = create_access_token({"sub": str(seat.id), "lab_id": str(home_records.lab_id), "role": "lab_admin"})
    res = client.get("/api/antibodies/", headers={"Authorization": f"Bearer {token}"})
    assert str(home_records.id) not in res.text


# ── Login details stay on the home row ───────────────────────────────────────


def test_sister_admin_cannot_reset_seat_password(client, db, org, admin_user, seat):
    before = admin_user.hashed_password
    res = client.post(f"/api/auth/users/{seat.id}/reset-password", headers=_bearer(org["sister_admin"]))
    assert res.status_code == 400
    db.refresh(admin_user)
    assert admin_user.hashed_password == before


def test_sister_admin_cannot_change_seat_email(client, db, org, seat):
    res = client.patch(f"/api/auth/users/{seat.id}", headers=_bearer(org["sister_admin"]),
                       json={"email": "hijack@test.com"})
    assert res.status_code == 400
    db.refresh(seat)
    assert seat.email == "admin@test.com"


def test_home_email_change_reaches_seats(client, db, lab, org, admin_user, seat):
    home_admin = User(id=uuid.uuid4(), lab_id=lab.id, email="boss@test.com", hashed_password=hash_password("x"),
                      full_name="Boss", role=UserRole.LAB_ADMIN, is_active=True, must_change_password=False)
    admin_user.role = UserRole.SUPERVISOR
    db.add(home_admin)
    db.commit()
    res = client.patch(f"/api/auth/users/{admin_user.id}", headers=_bearer(home_admin),
                       json={"email": "new-address@test.com"})
    assert res.status_code == 200, res.text
    db.refresh(seat)
    assert seat.email == "new-address@test.com"
    audit = db.query(AuditLog).filter(AuditLog.entity_id == seat.id, AuditLog.action == "user.updated").one()
    assert audit.lab_id == org["sister"].id
    assert json.loads(audit.before_state)["email"] == "admin@test.com"


def test_email_taken_by_someone_else_is_refused(client, db, lab, org, admin_user, seat):
    home_admin = User(id=uuid.uuid4(), lab_id=lab.id, email="boss@test.com", hashed_password=hash_password("x"),
                      full_name="Boss", role=UserRole.LAB_ADMIN, is_active=True, must_change_password=False)
    admin_user.role = UserRole.SUPERVISOR
    db.add(home_admin)
    db.commit()
    res = client.patch(f"/api/auth/users/{admin_user.id}", headers=_bearer(home_admin),
                       json={"email": "sister-admin@test.com"})
    assert res.status_code == 400


def test_password_change_from_seat_updates_home_login(client, admin_user, seat):
    res = client.post("/api/auth/change-password", headers=_bearer(seat),
                      json={"current_password": "password123", "new_password": "BrandNew-Pass1"})
    assert res.status_code == 200, res.text
    assert _login(client, admin_user.email, "BrandNew-Pass1").status_code == 200


def test_forgot_password_targets_home_row(client, db, admin_user, seat):
    res = client.post("/api/auth/forgot-password", json={"email": admin_user.email})
    assert res.status_code == 200
    db.refresh(admin_user)
    db.refresh(seat)
    assert admin_user.invite_token is not None
    assert seat.invite_token is None


# ── Organizations (super admin) ──────────────────────────────────────────────


def test_super_admin_groups_labs(client, db, lab, super_token):
    headers = {"Authorization": f"Bearer {super_token}"}
    res = client.post("/api/organizations/", headers=headers, json={"name": "Derm Network"})
    assert res.status_code == 201
    org_id = res.json()["id"]
    res = client.put(f"/api/organizations/labs/{lab.id}", headers=headers, json={"organization_id": org_id})
    assert res.status_code == 200
    assert res.json()["lab_ids"] == [str(lab.id)]
    db.refresh(lab)
    assert str(lab.organization_id) == org_id
    audit = db.query(AuditLog).filter(AuditLog.action == "lab.organization_changed").one()
    assert audit.lab_id == lab.id
    assert audit.is_support_action is True
    listed = client.get("/api/organizations/", headers=headers).json()
    assert listed[0]["name"] == "Derm Network"


def test_duplicate_organization_name_is_refused(client, super_token, org):
    res = client.post("/api/organizations/", headers={"Authorization": f"Bearer {super_token}"},
                      json={"name": "path network"})
    assert res.status_code == 400


def test_unknown_organization_is_404(client, lab, super_token):
    res = client.put(f"/api/organizations/labs/{lab.id}", headers={"Authorization": f"Bearer {super_token}"},
                     json={"organization_id": str(uuid.uuid4())})
    assert res.status_code == 404


@pytest.mark.parametrize("method,path,body", [
    ("GET", "/api/organizations/", None),
    ("POST", "/api/organizations/", {"name": "Mine"}),
    ("PUT", "/api/organizations/labs/{lab}", {"organization_id": None}),
])
def test_lab_admin_cannot_manage_organizations(client, db, lab, auth_headers, method, path, body):
    res = client.request(method, path.format(lab=lab.id), headers=auth_headers, json=body)
    assert res.status_code == 403
    assert db.query(Organization).count() == 0


def test_lab_with_shared_people_cannot_leave(client, db, lab, org, seat, super_token):
    headers = {"Authorization": f"Bearer {super_token}"}
    for lab_id in (lab.id, org["sister"].id):
        res = client.put(f"/api/organizations/labs/{lab_id}", headers=headers, json={"organization_id": None})
        assert res.status_code == 400
    seat.is_active = False
    db.commit()
    res = client.put(f"/api/organizations/labs/{org['sister'].id}", headers=headers, json={"organization_id": None})
    assert res.status_code == 200
    db.refresh(org["sister"])
    assert org["sister"].organization_id is None


def test_bootstrap_lists_labs_for_switcher(client, org, admin_user, seat, auth_headers):
    labs = client.get("/api/bootstrap", headers=auth_headers).json()["my_labs"]
    assert [(row["lab_name"], row["is_current"]) for row in labs] == [("Sister Lab", False), ("Test Lab", True)]


def test_bootstrap_lists_no_labs_for_super_admin(client, super_token):
    res = client.get("/api/bootstrap", headers={"Authorization": f"Bearer {super_token}"})
    assert res.json()["my_labs"] == []


# ── Review follow-ups ────────────────────────────────────────────────────────


def test_seat_in_lab_that_left_the_organization_cannot_be_entered(client, db, org, lab, seat, auth_headers):
    # Regrouping after a seat was made: the seat stays on record but is unusable.
    org["sister"].organization_id = None
    db.commit()
    assert _switch(client, auth_headers, org["sister"].id).status_code == 404
    assert "Sister Lab" not in client.get("/api/auth/my-labs", headers=auth_headers).text


def test_seat_cannot_be_reactivated_after_home_lab_leaves(client, db, org, lab, seat, super_token, auth_headers):
    sister_admin = _bearer(org["sister_admin"])
    assert client.patch(f"/api/auth/users/{seat.id}", headers=sister_admin, json={"is_active": False}).status_code == 200
    res = client.put(f"/api/organizations/labs/{lab.id}", headers={"Authorization": f"Bearer {super_token}"},
                     json={"organization_id": None})
    assert res.status_code == 200
    res = client.patch(f"/api/auth/users/{seat.id}", headers=sister_admin, json={"is_active": True})
    assert res.status_code == 400
    db.refresh(seat)
    assert seat.is_active is False
    assert _switch(client, auth_headers, org["sister"].id).status_code == 404


def test_seat_can_be_reactivated_inside_the_organization(client, db, org, seat):
    sister_admin = _bearer(org["sister_admin"])
    client.patch(f"/api/auth/users/{seat.id}", headers=sister_admin, json={"is_active": False})
    res = client.patch(f"/api/auth/users/{seat.id}", headers=sister_admin, json={"is_active": True})
    assert res.status_code == 200
    db.refresh(seat)
    assert seat.is_active is True


def test_switch_to_deleted_lab_is_404(client, db, org, seat, auth_headers):
    from datetime import datetime, timezone
    org["sister"].deleted_at = datetime.now(timezone.utc)
    db.commit()
    assert _switch(client, auth_headers, org["sister"].id).status_code == 404


def test_demo_lab_cannot_join_an_organization(client, db, org, super_token):
    demo = Lab(id=uuid.uuid4(), name="Demo Lab", is_active=True, is_demo=True, settings={})
    db.add(demo)
    db.commit()
    res = client.put(f"/api/organizations/labs/{demo.id}", headers={"Authorization": f"Bearer {super_token}"},
                     json={"organization_id": str(org["org"].id)})
    assert res.status_code == 404
    db.refresh(demo)
    assert demo.organization_id is None


def test_impersonating_super_admin_has_no_labs_to_switch(client, db, lab, super_admin, seat):
    lab.settings = {"support_access_enabled": True}
    db.commit()
    token = create_access_token({"sub": str(super_admin.id), "lab_id": str(lab.id),
                                 "role": "super_admin", "impersonating": True})
    res = client.get("/api/auth/my-labs", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 200
    assert res.json() == []


def test_case_only_email_fix_on_home_row_with_seats(client, db, lab, org, admin_user, seat):
    # Rows saved before emails were lowercased; seats copied the same spelling.
    admin_user.email = "Admin@Test.com"
    seat.email = "Admin@Test.com"
    home_admin = User(id=uuid.uuid4(), lab_id=lab.id, email="boss@test.com", hashed_password=hash_password("x"),
                      full_name="Boss", role=UserRole.LAB_ADMIN, is_active=True, must_change_password=False)
    admin_user.role = UserRole.SUPERVISOR
    db.add(home_admin)
    db.commit()
    res = client.patch(f"/api/auth/users/{admin_user.id}", headers=_bearer(home_admin), json={"email": "admin@test.com"})
    assert res.status_code == 200, res.text
    db.refresh(seat)
    assert seat.email == "admin@test.com"


def test_switching_labs_stays_in_the_same_session(client, org, admin_user, seat):
    """A switch keeps the session id and sign-in time, so the 12-hour cap
    still counts from sign-in and signing out ends the pre-switch token too."""
    from app.core.security import decode_access_token

    before = _login(client, admin_user.email, "password123").json()["access_token"]
    res = _switch(client, {"Authorization": f"Bearer {before}"}, org["sister"].id)
    assert res.status_code == 200, res.text
    after = res.json()["access_token"]
    old, new = decode_access_token(before), decode_access_token(after)
    assert new["sid"] == old["sid"]
    assert new["auth_time"] == old["auth_time"]

    client.post("/api/auth/logout", headers={"Authorization": f"Bearer {after}"})
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {before}"}).status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {after}"}).status_code == 401
