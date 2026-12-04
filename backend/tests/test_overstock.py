"""Overstock: a max stock level on reagents and supplies, flagged in the app and in the daily digest."""

import json
import uuid
from datetime import date

import pytest

from app.models.models import Antibody, AuditLog, Lab, Lot, QCStatus, Supply, SupplyBatch, UserRole, Vial, VialStatus
from app.services import order_service
from app.services.alert_digest_service import build_alert_digests
from tests.test_orders import _headers, _make_user

TODAY = date(2026, 12, 2)


@pytest.fixture()
def tech(db, lab):
    """A tech in the test lab, who can't change max stock and gets no alert email."""
    return _make_user(db, lab, UserRole.TECH, "tech@test.com")


@pytest.fixture()
def other_lab(db):
    """A second lab, whose items must never show in this lab's alerts or be changed by it."""
    other = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
    db.add(other)
    db.commit()
    return other


def _antibody(db, lab, *, sealed=0, max_stock=None, threshold=None, reorder_quantity=None, active=True):
    """Add a reagent with `sealed` sealed vials in one approved lot, and the given reorder
    level, max and order quantity.
    """
    ab = Antibody(
        id=uuid.uuid4(), lab_id=lab.id, target="CD3", fluorochrome="PE", is_active=active,
        low_stock_threshold=threshold, max_stock=max_stock, reorder_quantity=reorder_quantity,
    )
    lot = Lot(id=uuid.uuid4(), lab_id=lab.id, antibody_id=ab.id, lot_number="L-1", qc_status=QCStatus.APPROVED)
    db.add_all([ab, lot])
    db.flush()
    for _ in range(sealed):
        db.add(Vial(id=uuid.uuid4(), lab_id=lab.id, lot_id=lot.id, status=VialStatus.SEALED))
    db.commit()
    return ab


def _set_sealed(db, ab, count):
    """Mark vials opened (or add sealed ones) until the antibody has `count` sealed."""
    lot = db.query(Lot).filter(Lot.antibody_id == ab.id).first()
    sealed = db.query(Vial).filter(Vial.lot_id == lot.id, Vial.status == VialStatus.SEALED).all()
    for vial in sealed[count:]:
        vial.status = VialStatus.OPENED
    for _ in range(count - len(sealed)):
        db.add(Vial(id=uuid.uuid4(), lab_id=ab.lab_id, lot_id=lot.id, status=VialStatus.SEALED))
    db.commit()


def _supply(db, lab, *, stock=0, max_stock=None, threshold=None, reorder=None, pack="case", per_pack=10):
    """Add a supply with `stock` units on hand and the given reorder level, order quantity,
    max and pack size.
    """
    supply = Supply(
        lab_id=lab.id, name="12 x 75 mm FACS tubes", unit_name="bag", package_name=pack, units_per_package=per_pack,
        low_stock_threshold=threshold, reorder_quantity=reorder, max_stock=max_stock,
    )
    db.add(supply)
    db.flush()
    if stock:
        db.add(SupplyBatch(lab_id=lab.id, supply_id=supply.id, quantity=stock))
    db.commit()
    return supply


def _digest(db):
    """Build today's alert emails and save the overstock stamps they set."""
    emails = build_alert_digests(db, today=TODAY)
    db.commit()
    return emails


# ── Saving a max ───────────────────────────────────────────────────────────


class TestSavingMaxStock:
    """Saving a max stock level: audited, refused below the reorder point, and never by a tech or another lab.
    """
    def test_antibody_max_is_saved_and_audited(self, client, db, lab, auth_headers):
        ab = _antibody(db, lab, threshold=2)
        res = client.patch(f"/api/antibodies/{ab.id}", json={"max_stock": 10}, headers=auth_headers)
        assert res.status_code == 200, res.text
        assert res.json()["max_stock"] == 10
        audit = db.query(AuditLog).filter(AuditLog.action == "antibody.updated", AuditLog.entity_id == ab.id).one()
        assert json.loads(audit.before_state)["max_stock"] is None
        assert json.loads(audit.after_state)["max_stock"] == 10

    def test_antibody_create_takes_a_max(self, client, auth_headers):
        res = client.post(
            "/api/antibodies/",
            json={"target": "CD4", "fluorochrome": "FITC", "low_stock_threshold": 2, "max_stock": 8},
            headers=auth_headers,
        )
        assert res.status_code == 200, res.text
        assert res.json()["max_stock"] == 8

    def test_antibody_max_below_reorder_point_is_refused(self, client, db, lab, auth_headers):
        res = client.post(
            "/api/antibodies/",
            json={"target": "CD4", "fluorochrome": "FITC", "low_stock_threshold": 5, "max_stock": 4},
            headers=auth_headers,
        )
        assert res.status_code == 422
        # On edit, the saved reorder point counts when only the max is sent.
        ab = _antibody(db, lab, threshold=5)
        res = client.patch(f"/api/antibodies/{ab.id}", json={"max_stock": 4}, headers=auth_headers)
        assert res.status_code == 422
        assert "can't be below the reorder level" in res.json()["detail"]
        # Raising the reorder point over a saved max is refused too.
        ab.max_stock = 6
        db.commit()
        res = client.patch(f"/api/antibodies/{ab.id}", json={"low_stock_threshold": 7}, headers=auth_headers)
        assert res.status_code == 422

    def test_tech_cannot_change_an_antibody_max(self, client, db, lab, tech):
        ab = _antibody(db, lab)
        res = client.patch(f"/api/antibodies/{ab.id}", json={"max_stock": 10}, headers=_headers(tech))
        assert res.status_code == 403

    def test_other_lab_cannot_change_an_antibody_max(self, client, db, lab, other_lab):
        ab = _antibody(db, lab)
        other_admin = _make_user(db, other_lab, UserRole.LAB_ADMIN, "other@test.com")
        res = client.patch(f"/api/antibodies/{ab.id}", json={"max_stock": 10}, headers=_headers(other_admin))
        assert res.status_code == 404
        db.refresh(ab)
        assert ab.max_stock is None

    def test_supply_max_below_reorder_level_is_refused(self, client, db, lab, auth_headers):
        body = {"name": "Gloves", "unit_name": "box", "low_stock_threshold": 6, "max_stock": 5}
        assert client.post("/api/supplies/", json=body, headers=auth_headers).status_code == 422
        supply = _supply(db, lab, threshold=6)
        res = client.patch(f"/api/supplies/{supply.id}", json={"max_stock": 5}, headers=auth_headers)
        assert res.status_code == 422
        res = client.patch(f"/api/supplies/{supply.id}", json={"max_stock": 6}, headers=auth_headers)
        assert res.status_code == 200, res.text

    def test_supply_max_change_is_audited(self, client, db, lab, auth_headers):
        supply = _supply(db, lab)
        client.patch(f"/api/supplies/{supply.id}", json={"max_stock": 30}, headers=auth_headers)
        audit = db.query(AuditLog).filter(AuditLog.action == "supply.updated", AuditLog.entity_id == supply.id).one()
        assert json.loads(audit.after_state)["max_stock"] == 30


# ── Flag in the app ────────────────────────────────────────────────────────


class TestSupplyFlag:
    """A supply is flagged overstocked only when stock is above its max."""
    def test_over_max_is_flagged(self, client, db, lab, auth_headers):
        supply = _supply(db, lab, stock=31, max_stock=24)
        res = client.get(f"/api/supplies/{supply.id}", headers=auth_headers)
        assert res.json()["is_over"] is True

    def test_at_max_is_not_flagged(self, client, db, lab, auth_headers):
        supply = _supply(db, lab, stock=24, max_stock=24)
        assert client.get(f"/api/supplies/{supply.id}", headers=auth_headers).json()["is_over"] is False

    def test_no_max_is_never_flagged(self, client, db, lab, auth_headers):
        supply = _supply(db, lab, stock=500)
        assert client.get(f"/api/supplies/{supply.id}", headers=auth_headers).json()["is_over"] is False


# ── Low-stock requests fill up to the max ─────────────────────────────────


class TestOrderUpToMax:
    """Suggested order quantities: the item's order quantity when set, otherwise enough to
    reach max, in whole packs for supplies.
    """
    def test_antibody_without_order_quantity_orders_up_to_max(self, db, lab):
        ab = _antibody(db, lab, threshold=3, max_stock=10)
        assert order_service.antibody_reorder_quantity(ab, 2) == 8

    def test_antibody_order_quantity_wins_over_max(self, db, lab):
        ab = _antibody(db, lab, threshold=3, max_stock=10, reorder_quantity=4)
        assert order_service.antibody_reorder_quantity(ab, 2) == 4

    def test_antibody_without_max_orders_the_reorder_point(self, db, lab):
        ab = _antibody(db, lab, threshold=3)
        assert order_service.antibody_reorder_quantity(ab, 2) == 3

    def test_flagged_antibody_request_fills_to_max(self, db, lab, tech):
        ab = _antibody(db, lab, sealed=2, threshold=3, max_stock=10)
        order_service.flag_low_stock(db, tech, [ab.id])
        [order] = db.query(order_service.ReagentOrder).filter_by(antibody_id=ab.id).all()
        assert order.quantity == 8

    def test_supply_orders_whole_packs_that_fit_under_max(self, db, lab):
        supply = _supply(db, lab, threshold=6, max_stock=40, per_pack=10)
        assert order_service.supply_reorder_quantity(supply, 5) == 3  # 35 boxes short: 3 cases, not 4
        assert order_service.supply_reorder_quantity(supply, 35) == 1  # never less than one pack

    def test_supply_without_max_covers_the_reorder_level(self, db, lab):
        supply = _supply(db, lab, threshold=15, per_pack=10)
        assert order_service.supply_reorder_quantity(supply, 5) == 2


# ── Daily digest ───────────────────────────────────────────────────────────


class TestDigest:
    """Overstocked items in the daily alert email: listed once until they come back down or
    the max changes, scoped to the lab, and only for approvers.
    """
    def test_overstocked_antibody_emailed_once(self, db, lab, admin_user, tech):
        ab = _antibody(db, lab, sealed=12, max_stock=10)
        [email] = _digest(db)
        assert email.to == admin_user.email
        assert email.subject == "LabAid: 1 item overstocked"
        assert "Overstocked" in email.html
        assert "CD3-PE: 12 sealed vials on hand, max 10" in email.html
        assert ab.overstock_alert_sent_at is not None
        assert _digest(db) == []

    def test_at_max_is_not_listed(self, db, lab, admin_user):
        _antibody(db, lab, sealed=10, max_stock=10)
        assert _digest(db) == []

    def test_reported_again_after_coming_back_down_and_going_over(self, db, lab, admin_user):
        ab = _antibody(db, lab, sealed=12, max_stock=10)
        _digest(db)
        _set_sealed(db, ab, 9)
        assert _digest(db) == []
        assert ab.overstock_alert_sent_at is None
        _set_sealed(db, ab, 11)
        assert len(_digest(db)) == 1

    def test_changing_the_max_reports_the_item_again(self, client, db, lab, admin_user, auth_headers):
        ab = _antibody(db, lab, sealed=12, max_stock=10)
        _digest(db)
        res = client.patch(f"/api/antibodies/{ab.id}", json={"max_stock": 8}, headers=auth_headers)
        assert res.status_code == 200, res.text
        db.refresh(ab)
        assert ab.overstock_alert_sent_at is None
        [email] = _digest(db)
        assert "max 8" in email.html

    def test_saving_the_same_max_keeps_the_stamp(self, client, db, lab, admin_user, auth_headers):
        ab = _antibody(db, lab, sealed=12, max_stock=10)
        _digest(db)
        client.patch(f"/api/antibodies/{ab.id}", json={"max_stock": 10, "clone": "UCHT1"}, headers=auth_headers)
        assert _digest(db) == []

    def test_archived_antibody_not_listed(self, db, lab, admin_user):
        _antibody(db, lab, sealed=12, max_stock=10, active=False)
        assert _digest(db) == []

    def test_overstocked_supply_listed(self, db, lab, admin_user):
        supply = _supply(db, lab, stock=31, max_stock=24)
        [email] = _digest(db)
        assert "12 x 75 mm FACS tubes: 31 bags on hand, max 24" in email.html
        assert supply.overstock_alert_sent_at is not None

    def test_supply_max_change_reports_it_again(self, client, db, lab, admin_user, auth_headers):
        supply = _supply(db, lab, stock=31, max_stock=24)
        _digest(db)
        client.patch(f"/api/supplies/{supply.id}", json={"max_stock": 20}, headers=auth_headers)
        assert len(_digest(db)) == 1

    def test_supplies_switched_off_are_not_listed(self, db, lab, admin_user):
        lab.settings = {"supplies_enabled": False}
        db.commit()
        _supply(db, lab, stock=31, max_stock=24)
        assert _digest(db) == []

    def test_overstock_shares_the_email_with_other_alerts(self, db, lab, admin_user):
        _antibody(db, lab, sealed=12, max_stock=10)
        _supply(db, lab, stock=31, max_stock=24)
        lot = Lot(id=uuid.uuid4(), lab_id=lab.id, antibody_id=_antibody(db, lab).id, lot_number="P-1",
                  qc_status=QCStatus.PENDING)
        db.add(lot)
        db.commit()
        [email] = _digest(db)
        assert email.subject == "LabAid: 1 lot waiting for QC, 2 items overstocked"

    def test_other_labs_items_stay_out_of_this_labs_email(self, db, lab, admin_user, other_lab):
        _antibody(db, other_lab, sealed=12, max_stock=10)
        _supply(db, other_lab, stock=31, max_stock=24)
        _antibody(db, lab, sealed=3, max_stock=2)
        [email] = _digest(db)
        assert email.to == admin_user.email
        assert email.subject == "LabAid: 1 item overstocked"
        assert "FACS tubes" not in email.html

    def test_tech_gets_no_digest(self, db, lab, tech):
        _antibody(db, lab, sealed=12, max_stock=10)
        assert _digest(db) == []


# ── Spreadsheet import ─────────────────────────────────────────────────────


def _upload(client, headers, text, apply=False):
    """Upload a supply spreadsheet, as a preview unless `apply` is set."""
    return client.post(
        "/api/supplies/import", params={"apply": apply},
        files={"file": ("supplies.csv", text.encode(), "text/csv")}, headers=headers,
    )


class TestImport:
    """The max stock column in the supply spreadsheet import and export."""
    def test_max_stock_column_round_trips(self, client, db, lab, auth_headers):
        res = _upload(client, auth_headers, "Name,Counted by the,Reorder at,Max stock\nGloves,box,6,20\n", apply=True)
        assert res.status_code == 200, res.text
        supply = db.query(Supply).filter(Supply.lab_id == lab.id, Supply.name == "Gloves").one()
        assert supply.max_stock == 20
        sheet = client.get("/api/supplies/export.csv", headers=auth_headers).text
        assert "Max stock" in sheet.splitlines()[0]

    def test_max_below_reorder_is_a_row_error(self, client, db, lab, auth_headers):
        _supply(db, lab, threshold=10)
        sheet = "Name,Reorder at,Max stock\nNew item,6,5\n12 x 75 mm FACS tubes,,8\n"
        rows = _upload(client, auth_headers, sheet).json()["rows"]
        assert all("can't be below the reorder level" in " ".join(r["errors"]) for r in rows)
