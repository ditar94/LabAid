"""One person, two sister labs: nothing from one lab shows up or changes in the other.

A person who works in two labs of an organization holds a session for one
lab at a time. Every request must act on that lab only, even though the same
person could open the other lab by switching. These tests give the person
lab admin rights in both labs, so the lab boundary is the only thing that
can refuse, and give each lab records marked with its own name so any leak
shows up in a list, export, report, scan, audit view or alert email.
"""

import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.core.security import create_access_token
from app.models.models import (
    Antibody,
    AuditLog,
    Lot,
    Organization,
    QCStatus,
    ReagentOrder,
    ReagentOrderStatus,
    Supply,
    SupplyBatch,
    User,
    UserRole,
    Vial,
    VialStatus,
)
from app.services.alert_digest_service import build_alert_digests
from app.services.audit import log_audit
from tests.test_tenant_isolation import CROSS_LAB_REQUESTS, _fill, other_lab  # noqa: F401

HOME = "HOMEONLY"
SISTER = "SISTERONLY"


def _bearer(user):
    """Bearer headers for a user, minted directly so tests skip the rate-limited login."""
    return {"Authorization": f"Bearer {create_access_token({'sub': str(user.id), 'lab_id': str(user.lab_id), 'role': user.role.value})}"}


def _records(db, lab_id, user_id, marker):
    """One of each kind of record in a lab, every one carrying ``marker``."""
    today = date.today()
    antibody = Antibody(id=uuid.uuid4(), lab_id=lab_id, target=marker, fluorochrome="PE",
                        vendor=f"{marker} Vendor", low_stock_threshold=5)
    lot = Lot(id=uuid.uuid4(), lab_id=lab_id, antibody_id=antibody.id, lot_number=f"{marker}-LOT",
              vendor_barcode=f"{marker}-BARCODE", qc_status=QCStatus.PENDING,
              expiration_date=today + timedelta(days=5))
    supply = Supply(id=uuid.uuid4(), lab_id=lab_id, name=f"{marker} tips", unit_name="box", low_stock_threshold=5)
    order = ReagentOrder(id=uuid.uuid4(), lab_id=lab_id, item_name=f"{marker} order", vendor=f"{marker} Vendor",
                         quantity=1, unit_price=Decimal("10.00"), status=ReagentOrderStatus.ORDERED,
                         requested_by=user_id, ordered_at=datetime.now(timezone.utc))
    db.add_all([antibody, lot, supply, order,
                Vial(id=uuid.uuid4(), lab_id=lab_id, lot_id=lot.id, status=VialStatus.SEALED),
                SupplyBatch(id=uuid.uuid4(), lab_id=lab_id, supply_id=supply.id, quantity=1)])
    db.flush()
    log_audit(db, lab_id=lab_id, user_id=user_id, action="antibody.created", entity_type="antibody",
              entity_id=antibody.id, after_state={"target": marker}, note=f"{marker} note")
    return {"antibody": antibody.id, "lot": lot.id, "supply": supply.id, "order": order.id}


@pytest.fixture()
def labs(db, lab, admin_user, other_lab):  # noqa: F811 (shared fixture)
    """The test lab and a sister lab in one organization; the test lab's admin is admin in both."""
    org = Organization(id=uuid.uuid4(), name="Path Network")
    db.add(org)
    sister = other_lab["lab"]
    lab.organization_id = sister.organization_id = org.id
    lab.settings = {"storage_enabled": True}
    seat = User(id=uuid.uuid4(), lab_id=sister.id, primary_user_id=admin_user.id, email=admin_user.email,
                full_name=admin_user.full_name, hashed_password=admin_user.hashed_password,
                role=UserRole.LAB_ADMIN, is_active=True, must_change_password=False)
    db.add(seat)
    db.flush()
    home_ids = _records(db, lab.id, admin_user.id, HOME)
    sister_ids = _records(db, sister.id, seat.id, SISTER)
    db.commit()
    return {"home": lab, "sister": sister, "home_user": admin_user, "seat": seat,
            "home_ids": home_ids, "sister_ids": sister_ids, "sister_records": other_lab}


# ── Reaching a record of the other lab by id ─────────────────────────────────


@pytest.mark.parametrize("method,path,body,detail", CROSS_LAB_REQUESTS)
def test_home_session_cannot_reach_sister_records(client, labs, method, path, body, detail):
    # The person is lab admin in the sister lab too, but this session is for the home lab.
    ids = {k: v for k, v in labs["sister_records"].items() if k != "lab"}
    res = client.request(method, path.format(**ids), headers=_bearer(labs["home_user"]), json=_fill(body, ids))
    assert res.status_code == 404, res.text
    assert res.json()["detail"] == detail


# Requests on supplies and orders, which CROSS_LAB_REQUESTS doesn't cover.
SUPPLY_AND_ORDER_REQUESTS = [
    ("GET", "/api/supplies/{supply}", None),
    ("GET", "/api/supplies/{supply}/movements", None),
    ("PATCH", "/api/supplies/{supply}", {"name": "Hijacked"}),
    ("POST", "/api/supplies/{supply}/archive", None),
    ("PATCH", "/api/orders/{order}", {"item_name": "Hijacked"}),
    ("POST", "/api/orders/{order}/cancel", {"cancel_note": "Hijacked"}),
    ("PATCH", "/api/antibodies/{antibody}", {"target": "Hijacked"}),
    ("PATCH", "/api/lots/{lot}/qc", {"qc_status": "approved"}),
]


@pytest.mark.parametrize("direction", ["home_to_sister", "sister_to_home"])
@pytest.mark.parametrize("method,path,body", SUPPLY_AND_ORDER_REQUESTS)
def test_sister_labs_cannot_reach_each_others_records(client, db, labs, direction, method, path, body):
    user, ids = ((labs["home_user"], labs["sister_ids"]) if direction == "home_to_sister"
                 else (labs["seat"], labs["home_ids"]))
    res = client.request(method, path.format(**ids), headers=_bearer(user), json=_fill(body, ids))
    assert res.status_code == 404, f"{method} {path}: {res.status_code} {res.text}"
    db.expire_all()
    assert db.get(Supply, ids["supply"]).is_active
    assert "Hijacked" not in db.get(Supply, ids["supply"]).name
    assert db.get(ReagentOrder, ids["order"]).status == ReagentOrderStatus.ORDERED
    assert db.get(Antibody, ids["antibody"]).target in (HOME, SISTER)
    assert db.get(Lot, ids["lot"]).qc_status == QCStatus.PENDING


# ── Lists, exports, reports and the audit log ────────────────────────────────


LIST_PAGES = [
    "/api/antibodies/",
    "/api/antibodies/low-stock",
    "/api/antibodies/search?q=ONLY",
    "/api/lots/",
    "/api/vials/",
    "/api/supplies/",
    "/api/supplies/export.csv",
    "/api/orders/",
    "/api/orders/history.csv",
    "/api/orders/purchasing-list.csv",
    "/api/audit/",
    "/api/reports/on-hand/preview",
    "/api/reports/on-hand/csv",
    "/api/reports/orders/preview",
    "/api/reports/orders/csv",
    "/api/reports/spend/preview",
    "/api/reports/spend/csv",
    "/api/reports/audit-trail/preview",
    "/api/reports/audit-trail/csv",
    "/api/bootstrap",
]


@pytest.mark.parametrize("path", LIST_PAGES)
def test_lists_show_only_the_current_lab(client, labs, path):
    for user, own, other in ((labs["home_user"], HOME, SISTER), (labs["seat"], SISTER, HOME)):
        res = client.get(path, headers=_bearer(user))
        assert res.status_code == 200, f"{path}: {res.status_code} {res.text}"
        assert other not in res.text, f"{path} from the {own} lab shows {other} records"


def test_lists_do_show_the_current_labs_own_records(client, labs):
    # Guards the test above against passing only because the pages are empty.
    for path in ("/api/antibodies/", "/api/supplies/", "/api/orders/", "/api/audit/", "/api/reports/spend/preview"):
        assert SISTER in client.get(path, headers=_bearer(labs["seat"])).text, path
        assert HOME in client.get(path, headers=_bearer(labs["home_user"])).text, path


# ── Scanning ─────────────────────────────────────────────────────────────────


def test_scanning_the_other_labs_barcode_finds_nothing(client, labs):
    res = client.post("/api/scan/lookup", headers=_bearer(labs["seat"]), json={"barcode": f"{HOME}-BARCODE"},
                      params={"lab_id": str(labs["home"].id)})
    assert HOME not in res.text
    own = client.post("/api/scan/lookup", headers=_bearer(labs["seat"]), json={"barcode": f"{SISTER}-BARCODE"})
    assert own.status_code == 200, own.text
    assert own.json()["lot"]["id"] == str(labs["sister_ids"]["lot"])


# ── New records land in the session's lab ────────────────────────────────────


def test_new_records_land_in_the_current_lab(client, db, labs):
    res = client.post("/api/antibodies/", headers=_bearer(labs["seat"]),
                      json={"target": "CD7", "fluorochrome": "BV421", "lab_id": str(labs["home"].id)})
    assert res.status_code == 200, res.text
    created = db.get(Antibody, uuid.UUID(res.json()["id"]))
    assert created.lab_id == labs["sister"].id
    entry = db.query(AuditLog).filter(AuditLog.entity_id == created.id).one()
    assert (entry.lab_id, entry.user_id) == (labs["sister"].id, labs["seat"].id)


# ── Switching labs mid-session ───────────────────────────────────────────────


def test_switching_gives_a_session_for_the_new_lab_only(client, labs):
    res = client.post("/api/auth/switch-lab", headers=_bearer(labs["home_user"]),
                      json={"lab_id": str(labs["sister"].id)})
    assert res.status_code == 200, res.text
    switched = {"Authorization": f"Bearer {res.json()['access_token']}"}
    page = client.get("/api/antibodies/", headers=switched).text
    assert SISTER in page and HOME not in page
    # The session from before the switch still covers only the home lab.
    page = client.get("/api/antibodies/", headers=_bearer(labs["home_user"])).text
    assert HOME in page and SISTER not in page


# ── Alert emails ─────────────────────────────────────────────────────────────


def test_alert_emails_are_one_per_lab_with_only_that_labs_lots(db, labs):
    emails = [e for e in build_alert_digests(db) if e.to == labs["home_user"].email]
    assert len(emails) == 2
    bodies = sorted((e.html for e in emails), key=lambda html: HOME in html)
    sister_body, home_body = bodies
    assert SISTER in sister_body and HOME not in sister_body
    assert HOME in home_body and SISTER not in home_body


# ── A different role in each lab ─────────────────────────────────────────────


def test_role_follows_the_lab_not_the_person(client, db, labs):
    labs["seat"].role = UserRole.TECH
    db.commit()
    ids = labs["sister_ids"]
    # Tech in the sister lab: QC approval and the user list are refused there.
    assert client.patch(f"/api/lots/{ids['lot']}/qc", headers=_bearer(labs["seat"]),
                        json={"qc_status": "approved"}).status_code == 403
    assert client.get("/api/auth/users", headers=_bearer(labs["seat"])).status_code == 403
    # Still lab admin at home.
    home_lot = labs["home_ids"]["lot"]
    assert client.patch(f"/api/lots/{home_lot}/qc", headers=_bearer(labs["home_user"]),
                        json={"qc_status": "approved"}).status_code == 200
    assert client.get("/api/auth/users", headers=_bearer(labs["home_user"])).status_code == 200
