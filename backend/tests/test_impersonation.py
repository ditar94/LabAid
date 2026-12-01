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
