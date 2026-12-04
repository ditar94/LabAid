"""Supply locations are one saved list per lab: case and spacing never split a place in two."""

import importlib.util
import pathlib
import uuid

from app.models.models import AuditLog, Lab, Supply
from tests.test_supplies import _create, _headers, _make_user, other_lab_headers  # noqa: F401
from tests.test_supply_import import HEADER, _upload


def _location(db, supply):
    """A supply's saved location, read fresh from the database."""
    db.expire_all()
    return db.get(Supply, uuid.UUID(supply["id"])).location


def test_new_supply_reuses_the_labs_spelling(client, db, auth_headers):
    _create(client, auth_headers, name="Gloves", location="Fridge 2")
    tips = _create(client, auth_headers, name="Tips", location="  fridge   2 ")
    assert tips["location"] == "Fridge 2"
    assert _location(db, tips) == "Fridge 2"


def test_new_location_is_tidied_and_blank_clears(client, auth_headers):
    assert _create(client, auth_headers, name="Tips", location=" Room  210 ")["location"] == "Room 210"
    assert _create(client, auth_headers, name="Tubes", location="   ")["location"] is None


def test_edit_snaps_to_existing_location_and_audits(client, db, auth_headers):
    _create(client, auth_headers, name="Gloves", location="Cold room")
    tips = _create(client, auth_headers, name="Tips", location="Shelf A")
    resp = client.patch(f"/api/supplies/{tips['id']}", json={"location": "COLD ROOM"}, headers=auth_headers)
    assert resp.status_code == 200
    assert resp.json()["location"] == "Cold room"
    assert db.query(AuditLog).filter(
        AuditLog.entity_id == uuid.UUID(tips["id"]), AuditLog.action == "supply.updated",
    ).count() == 1


def test_fixing_the_case_of_a_location_only_this_supply_uses(client, db, auth_headers):
    tips = _create(client, auth_headers, name="Tips", location="fridge 2")
    resp = client.patch(f"/api/supplies/{tips['id']}", json={"location": "Fridge 2"}, headers=auth_headers)
    assert resp.json()["location"] == "Fridge 2"


def test_other_labs_locations_are_not_matched(client, auth_headers, other_lab_headers):  # noqa: F811
    _create(client, other_lab_headers, name="Gloves", location="FRIDGE 2")
    assert _create(client, auth_headers, name="Tips", location="fridge 2")["location"] == "fridge 2"


def test_import_matches_saved_location_without_reporting_a_change(client, db, lab, auth_headers):
    gloves = _create(client, auth_headers, name="Nitrile gloves, M", location="Room 210")
    sheet = HEADER + '"Nitrile gloves, M",,room 210,,,,,,,,,,,\n"Pipette tips",,ROOM  210,,,,,,,,,,,\n'
    rows = _upload(client, auth_headers, sheet).json()["rows"]
    assert [(r["action"], r["changes"]) for r in rows] == [("unchanged", []), ("create", [])]
    assert _upload(client, auth_headers, sheet, apply=True).status_code == 200
    tips = db.query(Supply).filter(Supply.lab_id == lab.id, Supply.name == "Pipette tips").one()
    assert (tips.location, _location(db, gloves)) == ("Room 210", "Room 210")


def _migration():
    """Load the migration that merged duplicate locations, since alembic versions aren't
    importable by name.
    """
    path = next(pathlib.Path(__file__).parents[1].glob("alembic/versions/d4e6f8a0b2c3_*.py"))
    spec = importlib.util.spec_from_file_location("merge_locations", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_merges_duplicates_per_lab(db, lab, monkeypatch):
    other = Lab(id=uuid.uuid4(), name="Other", is_active=True, settings={})
    db.add(other)
    rows = {
        "a": (lab, "Fridge 2"), "b": (lab, "fridge 2"), "c": (lab, " Fridge  2"),
        "d": (lab, "Shelf B"), "e": (lab, "   "), "f": (other, "fridge 2"),
    }
    supplies = {k: Supply(lab_id=lab_.id, name=k, location=loc) for k, (lab_, loc) in rows.items()}
    db.add_all(supplies.values())
    db.flush()

    module = _migration()
    monkeypatch.setattr(module, "op", type("Op", (), {"get_bind": staticmethod(db.connection)}))
    module.upgrade()
    db.expire_all()

    got = {k: db.get(Supply, s.id).location for k, s in supplies.items()}
    assert got == {"a": "Fridge 2", "b": "Fridge 2", "c": "Fridge 2", "d": "Shelf B", "e": None, "f": "fridge 2"}


def test_new_location_spelled_two_ways_in_one_sheet_saves_once(client, db, lab, auth_headers):
    sheet = HEADER + "Gloves,,Room 210,,,,,,,,,,,\nTips,,ROOM  210,,,,,,,,,,,\n"
    assert _upload(client, auth_headers, sheet, apply=True).status_code == 200
    locations = {s.location for s in db.query(Supply).filter(Supply.lab_id == lab.id)}
    assert locations == {"Room 210"}
