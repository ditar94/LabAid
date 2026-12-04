"""Impersonation tokens only switch labs for users who are still super admins."""

import uuid

import pytest

from app.core.security import create_access_token
from app.models.models import Antibody, Lab


@pytest.fixture()
def other_lab_antibody(db):
    """An antibody that belongs to a second lab."""
    other = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
    antibody = Antibody(id=uuid.uuid4(), lab_id=other.id, target="CD45", fluorochrome="FITC")
    db.add_all([other, antibody])
    db.commit()
    return antibody


def _impersonation_headers(user, lab_id):
    """Bearer headers for the super admin supporting (impersonating) the given lab."""
    token = create_access_token({
        "sub": str(user.id),
        "lab_id": str(lab_id),
        "role": user.role.value,
        "impersonating": True,
    })
    return {"Authorization": f"Bearer {token}"}


def test_impersonation_flag_ignored_for_non_super_admin(client, admin_user, other_lab_antibody):
    headers = _impersonation_headers(admin_user, other_lab_antibody.lab_id)
    res = client.get(f"/api/antibodies/{other_lab_antibody.id}", headers=headers)
    assert res.status_code == 404, res.text


def test_super_admin_impersonation_scopes_to_target_lab(client, super_admin, other_lab_antibody):
    headers = _impersonation_headers(super_admin, other_lab_antibody.lab_id)
    res = client.get("/api/antibodies/", headers=headers)
    assert res.status_code == 200, res.text
    assert str(other_lab_antibody.id) in res.text


def _update_audit(db, antibody_id):
    """The audit row for a reagent update, read fresh from the database."""
    from app.models.models import AuditLog
    db.expire_all()
    return db.query(AuditLog).filter(
        AuditLog.entity_id == antibody_id, AuditLog.action == "antibody.updated",
    ).one()


def test_support_change_is_marked_even_when_caller_omits_flag(client, db, super_admin, other_lab_antibody):
    """The antibody update route doesn't pass is_support_action; log_audit marks it anyway."""
    headers = _impersonation_headers(super_admin, other_lab_antibody.lab_id)
    res = client.patch(f"/api/antibodies/{other_lab_antibody.id}", headers=headers, json={"clone": "HI30"})
    assert res.status_code == 200, res.text
    assert _update_audit(db, other_lab_antibody.id).is_support_action is True


def test_lab_users_own_change_is_not_support(client, db, lab, auth_headers):
    antibody = Antibody(id=uuid.uuid4(), lab_id=lab.id, target="CD3", fluorochrome="PE")
    db.add(antibody)
    db.commit()
    res = client.patch(f"/api/antibodies/{antibody.id}", headers=auth_headers, json={"clone": "SK7"})
    assert res.status_code == 200, res.text
    assert _update_audit(db, antibody.id).is_support_action is False


def test_super_admin_in_own_lab_is_not_support(db, lab, super_admin):
    from app.services.audit import log_audit
    super_admin.lab_id = lab.id
    db.commit()
    entry = log_audit(
        db, lab_id=lab.id, user_id=super_admin.id, action="lab.updated",
        entity_type="lab", entity_id=lab.id,
    )
    assert entry.is_support_action is False


def test_only_super_admins_are_marked(db, admin_user):
    """A lab user's entry is never support activity, whichever lab it names."""
    from app.services.audit import log_audit
    other_lab_id = uuid.uuid4()
    entry = log_audit(
        db, lab_id=other_lab_id, user_id=admin_user.id, action="lab.updated",
        entity_type="lab", entity_id=other_lab_id,
    )
    assert entry.is_support_action is False
