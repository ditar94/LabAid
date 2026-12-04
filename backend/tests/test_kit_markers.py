"""IVD kits list the antibodies they contain, and edits to that list are audited."""

import json
import uuid

from app.models.models import Antibody, AuditLog, Designation, Lab, ReagentComponent, UserRole
from tests.test_orders import _headers, _make_user

TBNK = [
    {"target": "CD3", "fluorochrome": "FITC", "clone": "SK7", "ordinal": 0},
    {"target": "CD16+CD56", "fluorochrome": "PE", "clone": None, "ordinal": 1},
    {"target": "CD45", "fluorochrome": "PerCP-Cy5.5", "clone": "2D1", "ordinal": 2},
]


def _kit_payload(**overrides):
    """A request body for the TBNK IVD kit with its markers, with any field overridden."""
    return {
        "designation": "ivd", "name": "Multitest 6-Color TBNK", "short_code": "TBNK",
        "target": None, "fluorochrome": None, "components": TBNK, **overrides,
    }


def _state(raw):
    """An audit row's before or after state, whether stored as JSON text or already decoded."""
    return json.loads(raw) if isinstance(raw, str) else raw


def test_create_kit_with_markers(client, db, lab, auth_headers):
    res = client.post("/api/antibodies/", headers=auth_headers, json=_kit_payload())

    assert res.status_code == 200
    body = res.json()
    assert body["designation"] == "ivd"
    assert [(c["target"], c["fluorochrome"]) for c in body["components"]] == [
        ("CD3", "FITC"), ("CD16+CD56", "PE"), ("CD45", "PerCP-Cy5.5"),
    ]


def test_editing_markers_replaces_them_and_audits_both_lists(client, db, lab, auth_headers):
    kit_id = client.post("/api/antibodies/", headers=auth_headers, json=_kit_payload()).json()["id"]
    new = [{"target": "CD3", "fluorochrome": "FITC", "clone": "SK7", "ordinal": 0},
           {"target": "CD19", "fluorochrome": "APC", "clone": None, "ordinal": 1}]

    res = client.patch(f"/api/antibodies/{kit_id}", headers=auth_headers, json={"components": new})

    assert res.status_code == 200
    stored = db.query(ReagentComponent).filter(ReagentComponent.antibody_id == uuid.UUID(kit_id)).order_by(ReagentComponent.ordinal)
    assert [c.target for c in stored] == ["CD3", "CD19"]
    entry = db.query(AuditLog).filter(AuditLog.action == "antibody.updated", AuditLog.entity_id == uuid.UUID(kit_id)).one()
    assert [c["target"] for c in _state(entry.before_state)["components"]] == ["CD3", "CD16+CD56", "CD45"]
    assert [c["target"] for c in _state(entry.after_state)["components"]] == ["CD3", "CD19"]


def test_another_labs_kit_markers_cannot_be_edited(client, db, lab):
    other = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
    db.add(other)
    db.flush()
    kit = Antibody(id=uuid.uuid4(), lab_id=other.id, designation=Designation.IVD, name="Their kit")
    db.add(kit)
    db.add(ReagentComponent(antibody_id=kit.id, target="CD3", fluorochrome="FITC", ordinal=0))
    db.commit()
    supervisor = _make_user(db, lab, UserRole.SUPERVISOR, "sup@test.com")

    res = client.patch(f"/api/antibodies/{kit.id}", headers=_headers(supervisor), json={"components": []})

    assert res.status_code == 404
    assert db.query(ReagentComponent).filter(ReagentComponent.antibody_id == kit.id).count() == 1


def test_tech_cannot_edit_kit_markers(client, db, lab, auth_headers):
    kit_id = client.post("/api/antibodies/", headers=auth_headers, json=_kit_payload()).json()["id"]
    tech = _make_user(db, lab, UserRole.TECH, "tech@test.com")

    res = client.patch(f"/api/antibodies/{kit_id}", headers=_headers(tech), json={"components": []})

    assert res.status_code == 403
    assert db.query(ReagentComponent).filter(ReagentComponent.antibody_id == uuid.UUID(kit_id)).count() == 3
