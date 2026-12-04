"""The organization overview: one row per lab a manager runs, with that lab's numbers."""

import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import event

from app.core.security import create_access_token, hash_password
from app.models.models import (
    Antibody,
    Lab,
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


def _bearer(user):
    """Bearer headers for a user, minted directly so tests skip the rate-limited login."""
    return {"Authorization": f"Bearer {create_access_token({'sub': str(user.id), 'lab_id': str(user.lab_id), 'role': user.role.value})}"}


def _lab(db, name, org=None, **settings):
    """Add a lab, in an organization if given, with the given settings."""
    lab = Lab(id=uuid.uuid4(), name=name, is_active=True, settings=settings,
              organization_id=org.id if org else None)
    db.add(lab)
    return lab


def _seat(db, home, lab, role):
    """Give a person a seat in another lab with the given role, linked to their home account."""
    seat = User(id=uuid.uuid4(), lab_id=lab.id, primary_user_id=home.id, email=home.email,
                full_name=home.full_name, hashed_password=hash_password("x"), role=role,
                is_active=True, must_change_password=False)
    db.add(seat)
    return seat


def _stock(db, lab, requester):
    """One of each thing the overview counts, in ``lab``."""
    today = date.today()
    low = Antibody(id=uuid.uuid4(), lab_id=lab.id, target="CD3", fluorochrome="PE", low_stock_threshold=2)
    over = Antibody(id=uuid.uuid4(), lab_id=lab.id, target="CD4", fluorochrome="FITC", max_stock=0)
    over_lot = Lot(id=uuid.uuid4(), lab_id=lab.id, antibody_id=over.id, lot_number="O-1",
                   qc_status=QCStatus.APPROVED, expiration_date=today + timedelta(days=365))
    expiring = Lot(id=uuid.uuid4(), lab_id=lab.id, antibody_id=over.id, lot_number="E-1",
                   qc_status=QCStatus.PENDING, expiration_date=today + timedelta(days=5))
    supply = Supply(id=uuid.uuid4(), lab_id=lab.id, name="Tips", unit_name="box", low_stock_threshold=5)
    db.add_all([low, over, over_lot, expiring, supply,
                Vial(id=uuid.uuid4(), lab_id=lab.id, lot_id=over_lot.id, status=VialStatus.SEALED),
                Vial(id=uuid.uuid4(), lab_id=lab.id, lot_id=expiring.id, status=VialStatus.SEALED),
                SupplyBatch(id=uuid.uuid4(), lab_id=lab.id, supply_id=supply.id, quantity=1),
                ReagentOrder(id=uuid.uuid4(), lab_id=lab.id, antibody_id=low.id, quantity=2,
                             unit_price=Decimal("150.00"), status=ReagentOrderStatus.ORDERED,
                             requested_by=requester.id, ordered_at=datetime.now(timezone.utc)),
                ReagentOrder(id=uuid.uuid4(), lab_id=lab.id, antibody_id=low.id, quantity=1,
                             status=ReagentOrderStatus.REQUESTED, requested_by=requester.id)])


@pytest.fixture()
def network(db, lab, admin_user):
    """Home lab (admin), a sister lab (supervisor seat), a sister lab (tech seat), an unrelated lab."""
    org = Organization(id=uuid.uuid4(), name="Network")
    db.add(org)
    lab.organization_id = org.id
    sister = _lab(db, "Sister Lab", org)
    tech_lab = _lab(db, "Bench Lab", org)
    outside = _lab(db, "Outside Lab")
    outsider = User(id=uuid.uuid4(), lab_id=outside.id, email="out@test.com", hashed_password=hash_password("x"),
                    full_name="Out", role=UserRole.LAB_ADMIN, is_active=True, must_change_password=False)
    db.add(outsider)
    db.flush()
    sister_seat = _seat(db, admin_user, sister, UserRole.SUPERVISOR)
    tech_seat = _seat(db, admin_user, tech_lab, UserRole.TECH)
    db.flush()
    _stock(db, sister, admin_user)
    _stock(db, tech_lab, admin_user)
    _stock(db, outside, outsider)
    db.commit()
    return {"org": org, "sister": sister, "tech_lab": tech_lab, "outside": outside,
            "sister_seat": sister_seat, "tech_seat": tech_seat}


def _rows(client, headers):
    """The overview rows for the caller, keyed by lab name."""
    res = client.get("/api/organizations/overview", headers=headers)
    assert res.status_code == 200, res.text
    return {row["lab_name"]: row for row in res.json()}


def test_overview_lists_only_labs_the_person_manages(client, network, auth_headers):
    assert set(_rows(client, auth_headers)) == {"Test Lab", "Sister Lab"}


def test_overview_counts_each_lab(client, network, auth_headers):
    rows = _rows(client, auth_headers)
    sister = rows["Sister Lab"]
    assert sister["role"] == "supervisor"
    assert sister["is_current"] is False
    assert sister["low_stock_reagents"] == 1
    assert sister["low_stock_supplies"] == 1
    assert sister["overstocked"] == 1
    assert sister["expiring_lots"] == 1
    assert sister["pending_qc"] == 1
    assert sister["open_orders"] == 2
    assert sister["spend_this_month"] == "300.00"
    assert sister["unpriced_orders_this_month"] == 0
    home = rows["Test Lab"]
    assert home["is_current"] is True
    assert (home["low_stock_reagents"], home["open_orders"], home["spend_this_month"]) == (0, 0, "0.00")


def test_overview_is_the_same_from_any_seat(client, network):
    rows = _rows(client, _bearer(network["sister_seat"]))
    assert set(rows) == {"Test Lab", "Sister Lab"}
    assert rows["Sister Lab"]["is_current"] is True


def test_supplies_switched_off_are_not_counted(client, db, network, auth_headers):
    network["sister"].settings = {"supplies_enabled": False}
    db.commit()
    assert _rows(client, auth_headers)["Sister Lab"]["low_stock_supplies"] == 0


def test_deactivated_seat_drops_its_lab(client, db, network, auth_headers):
    network["sister_seat"].is_active = False
    db.commit()
    assert set(_rows(client, auth_headers)) == {"Test Lab"}


def test_lab_that_left_the_organization_drops_out(client, db, network, auth_headers):
    network["sister"].organization_id = None
    db.commit()
    assert set(_rows(client, auth_headers)) == {"Test Lab"}


def test_tech_sees_no_labs(client, db, lab):
    tech = User(id=uuid.uuid4(), lab_id=lab.id, email="tech@test.com", hashed_password=hash_password("x"),
                full_name="Tech", role=UserRole.TECH, is_active=True, must_change_password=False)
    db.add(tech)
    db.commit()
    assert _rows(client, _bearer(tech)) == {}


def test_super_admin_sees_no_labs(client, network, super_token):
    assert _rows(client, {"Authorization": f"Bearer {super_token}"}) == {}


def test_unknown_time_zone_falls_back_to_utc(client, network, auth_headers):
    res = client.get("/api/organizations/overview", params={"tz": "Not/AZone"}, headers=auth_headers)
    assert res.status_code == 200
    assert len(res.json()) == 2


def test_requires_sign_in(client, network):
    assert client.get("/api/organizations/overview").status_code == 401


def test_spend_counts_this_month_only(client, db, network, admin_user, auth_headers):
    last_month = date.today().replace(day=1) - timedelta(days=1)
    db.add(ReagentOrder(id=uuid.uuid4(), lab_id=network["sister"].id, item_name="Old order", quantity=1,
                        unit_price=Decimal("999.00"), status=ReagentOrderStatus.RECEIVED, requested_by=admin_user.id,
                        ordered_at=datetime.combine(last_month, datetime.min.time(), tzinfo=timezone.utc)))
    db.commit()
    assert _rows(client, auth_headers)["Sister Lab"]["spend_this_month"] == "300.00"


def _query_count(db, client, headers):
    """Database statements one overview request runs."""
    statements = []
    engine = db.get_bind()

    def _count(*_args):
        statements.append(1)

    event.listen(engine, "before_cursor_execute", _count)
    try:
        _rows(client, headers)
    finally:
        event.remove(engine, "before_cursor_execute", _count)
    return len(statements)


def test_query_count_does_not_grow_with_reagents_or_supplies(client, db, network, auth_headers):
    """A lab with many max-stock reagents and supplies costs no extra queries.

    Counting sealed vials (and loading supply batches) one item at a time made
    the overview run a query per reagent and per supply in every lab, which
    for a few sites with a few hundred items each meant hundreds of queries.
    """
    before = _query_count(db, client, auth_headers)
    sister = network["sister_seat"].lab_id
    today = date.today()
    for i in range(10):
        ab = Antibody(id=uuid.uuid4(), lab_id=sister, target=f"CD{100 + i}", fluorochrome="PE", max_stock=0)
        lot = Lot(id=uuid.uuid4(), lab_id=sister, antibody_id=ab.id, lot_number=f"N-{i}",
                  qc_status=QCStatus.APPROVED, expiration_date=today + timedelta(days=365))
        supply = Supply(id=uuid.uuid4(), lab_id=sister, name=f"Tube {i}", unit_name="bag", max_stock=0)
        db.add_all([ab, lot, supply,
                    Vial(id=uuid.uuid4(), lab_id=sister, lot_id=lot.id, status=VialStatus.SEALED),
                    SupplyBatch(id=uuid.uuid4(), lab_id=sister, supply_id=supply.id, quantity=1)])
    db.commit()
    after = _query_count(db, client, auth_headers)
    assert after == before
    assert _rows(client, auth_headers)["Sister Lab"]["overstocked"] == 21
