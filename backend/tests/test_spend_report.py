"""Spend report: totals by month, vendor and category, its exports, price carry-forward and the monthly email."""

import csv
import io
import json
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.core.config import settings
from app.models.models import (
    Antibody,
    AuditLog,
    Lab,
    ReagentOrder,
    ReagentOrderStatus,
    Supply,
    UserRole,
)
from app.routers import internal
from app.services import order_service
from app.services.spend_report_service import (
    SENT_MONTH_KEY,
    build_monthly_spend_emails,
    spend_lines,
    spend_summary,
)
from tests.test_orders import _headers, _make_user

PLACED = ReagentOrderStatus.ORDERED


@pytest.fixture()
def tech(db, lab):
    """A tech in the test lab, who may not see prices."""
    return _make_user(db, lab, UserRole.TECH, "tech@test.com")


@pytest.fixture()
def other_lab(db):
    """A second lab, whose orders and prices must never appear in this lab's spend."""
    other = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
    db.add(other)
    db.commit()
    return other


def _antibody(db, lab, target="CD3"):
    """Add a reagent from BioLegend to a lab."""
    ab = Antibody(id=uuid.uuid4(), lab_id=lab.id, target=target, fluorochrome="PE", vendor="BioLegend")
    db.add(ab)
    db.commit()
    return ab


def _supply(db, lab, category="Gloves", name="Nitrile gloves"):
    """Add a supply in a category to a lab."""
    supply = Supply(lab_id=lab.id, name=name, category=category, vendor="Fisher", unit_name="box")
    db.add(supply)
    db.commit()
    return supply


def _order(db, lab, user, *, status=PLACED, price="100.00", quantity=2, ordered=datetime(2026, 11, 10, 15, tzinfo=timezone.utc),
           vendor="BioLegend", **fields):
    """A placed order (or one in `status`) inserted directly, so tests control the dates."""
    if not fields.get("antibody_id") and not fields.get("supply_id"):
        fields.setdefault("item_name", "Free-text item")
    order = ReagentOrder(
        lab_id=lab.id, quantity=quantity, requested_by=user.id, status=status, vendor=vendor,
        unit_price=Decimal(price) if price is not None else None,
        ordered_at=ordered if status in (ReagentOrderStatus.ORDERED, ReagentOrderStatus.BACKORDERED,
                                         ReagentOrderStatus.RECEIVED, ReagentOrderStatus.CANCELLED) else None,
        created_at=ordered,
        **fields,
    )
    db.add(order)
    db.commit()
    return order


def _summary(db, lab, **kw):
    """Spend totals for one lab, built the way the report builds them."""
    return spend_summary(spend_lines(db, [lab.id], **kw))


class TestWhatCounts:
    """What counts as spend: placed orders only, price times quantity, unpriced orders
    counted separately, grouped by month in the viewer's time zone, vendor and category, for
    this lab only.
    """
    def test_only_placed_orders_are_spend(self, db, lab, admin_user):
        for status in ReagentOrderStatus:
            _order(db, lab, admin_user, status=status, price="10.00", quantity=1)
        s = _summary(db, lab)
        # ordered, backordered and received count; a cancelled order was placed but the money came back.
        assert (s["orders"], s["total"]) == (3, "30.00")

    def test_total_is_price_times_quantity_and_unpriced_is_counted(self, db, lab, admin_user):
        _order(db, lab, admin_user, price="125.50", quantity=3)
        _order(db, lab, admin_user, price=None)
        s = _summary(db, lab)
        assert s["total"] == "376.50"
        assert (s["orders"], s["unpriced"]) == (2, 1)

    def test_groups_by_month_vendor_and_category(self, db, lab, admin_user):
        ab = _antibody(db, lab)
        gloves = _supply(db, lab, "Gloves")
        loose = _supply(db, lab, None, name="Tips")
        _order(db, lab, admin_user, antibody_id=ab.id, price="300.00", quantity=1, ordered=datetime(2026, 10, 5, tzinfo=timezone.utc))
        _order(db, lab, admin_user, antibody_id=ab.id, price="300.00", quantity=1, vendor="biolegend")
        _order(db, lab, admin_user, supply_id=gloves.id, price="50.00", quantity=1, vendor="Fisher")
        _order(db, lab, admin_user, supply_id=loose.id, price="20.00", quantity=1, vendor="Fisher")
        _order(db, lab, admin_user, price="5.00", quantity=1, vendor=None)
        s = _summary(db, lab)
        assert [(g["name"], g["total"]) for g in s["by_month"]] == [("2026-10", "300.00"), ("2026-11", "375.00")]
        assert [(g["name"], g["total"], g["orders"]) for g in s["by_vendor"]] == [
            ("BioLegend", "600.00", 2), ("Fisher", "70.00", 2), ("No vendor", "5.00", 1),
        ]
        assert [(g["name"], g["total"]) for g in s["by_category"]] == [
            ("Reagents", "600.00"), ("Gloves", "50.00"), ("Supplies (no category)", "20.00"), ("Other items", "5.00"),
        ]

    def test_month_follows_the_viewers_time_zone(self, db, lab, admin_user):
        # 9 PM on Nov 30 in Boston is already Dec 1 in UTC.
        _order(db, lab, admin_user, ordered=datetime(2026, 12, 1, 2, tzinfo=timezone.utc))
        assert [r["month"] for r in spend_lines(db, [lab.id], tz="America/New_York")] == ["2026-11"]
        assert [r["month"] for r in spend_lines(db, [lab.id])] == ["2026-12"]
        november = spend_lines(db, [lab.id], date_from=date(2026, 11, 1), date_to=date(2026, 12, 1), tz="America/New_York")
        assert len(november) == 1
        assert spend_lines(db, [lab.id], date_from=date(2026, 11, 1), date_to=date(2026, 12, 1)) == []

    def test_other_labs_orders_are_left_out(self, db, lab, admin_user, other_lab):
        other_admin = _make_user(db, other_lab, UserRole.LAB_ADMIN, "other@test.com")
        _order(db, other_lab, other_admin, price="999.00")
        _order(db, lab, admin_user, price="1.00", quantity=1)
        assert _summary(db, lab)["total"] == "1.00"
        # An organization view passes several labs and gets both.
        assert spend_summary(spend_lines(db, [lab.id, other_lab.id]))["total"] == "1999.00"

    def test_another_labs_supply_does_not_name_the_line(self, db, lab, admin_user, other_lab):
        stray = _supply(db, other_lab, "Secret category", name="Secret item")
        stray_ab = _antibody(db, other_lab, target="Secret")
        _order(db, lab, admin_user, supply_id=stray.id, item_name=None)
        _order(db, lab, admin_user, antibody_id=stray_ab.id, item_name=None)
        assert not any("Secret" in line["item"] + line["category"] for line in spend_lines(db, [lab.id]))


class TestEndpoints:
    """The spend report endpoints: lab scoping, supervisors and admins only, safe CSV, and the PDF."""
    def test_preview_has_totals_and_rows(self, client, db, lab, admin_user, auth_headers):
        _order(db, lab, admin_user, price="10.00", quantity=4)
        res = client.get("/api/reports/spend/preview", headers=auth_headers)
        assert res.status_code == 200
        body = res.json()
        assert body["summary"]["total"] == "40.00"
        assert body["total"] == 1
        assert body["rows"][0]["total"] == "40.00"

    def test_preview_is_scoped_to_the_users_lab(self, client, db, lab, admin_user, other_lab):
        _order(db, lab, admin_user, price="10.00")
        other_headers = _headers(_make_user(db, other_lab, UserRole.LAB_ADMIN, "other@test.com"))
        assert client.get("/api/reports/spend/preview", headers=other_headers).json()["summary"]["orders"] == 0

    def test_supervisors_can_view(self, client, db, lab):
        user = _make_user(db, lab, UserRole.SUPERVISOR, "supervisor@test.com")
        assert client.get("/api/reports/spend/preview", headers=_headers(user)).status_code == 200

    def test_techs_and_read_only_cannot_see_prices(self, client, db, lab):
        for role in (UserRole.TECH, UserRole.READ_ONLY):
            user = _make_user(db, lab, role, f"{role.value}@test.com")
            for fmt in ("preview", "csv", "pdf"):
                assert client.get(f"/api/reports/spend/{fmt}", headers=_headers(user)).status_code == 403

    def test_needs_sign_in(self, client):
        assert client.get("/api/reports/spend/preview").status_code == 401

    def test_csv_has_sections_and_neutralizes_formulas(self, client, db, lab, admin_user, auth_headers):
        _order(db, lab, admin_user, vendor="=HYPERLINK(\"x\")", item_name="+SUM(A1)", price="10.00", quantity=1)
        res = client.get("/api/reports/spend/csv", params={"date_from": "2026-11-01", "date_to": "2026-12-01"}, headers=auth_headers)
        assert res.status_code == 200
        assert 'filename="Spend_Nov2026.csv"' in res.headers["content-disposition"]
        rows = list(csv.reader(io.StringIO(res.content.decode())))
        assert ["Total Spend", "10.00"] in rows
        assert ["By Vendor"] in rows and ["By Category"] in rows and ["Orders"] in rows
        cells = [c for row in rows for c in row]
        assert "'=HYPERLINK(\"x\")" in cells and "'+SUM(A1)" in cells
        assert not any(c.startswith(("=", "+")) for c in cells)

    def test_pdf(self, client, db, lab, admin_user, auth_headers):
        _order(db, lab, admin_user, vendor="Bio—Legend")
        _order(db, lab, admin_user, price=None)
        res = client.get("/api/reports/spend/pdf", headers=auth_headers)
        assert res.status_code == 200
        assert res.content.startswith(b"%PDF")
        assert 'filename="Spend.pdf"' in res.headers["content-disposition"]


class TestPriceCarriesForward:
    """A new order takes the price last paid for the same item in the same lab, unless one
    is typed; only approvers set prices.
    """
    def test_new_order_reuses_the_last_price_paid(self, client, db, lab, admin_user, auth_headers):
        ab = _antibody(db, lab)
        _order(db, lab, admin_user, antibody_id=ab.id, price="250.00", ordered=datetime(2026, 9, 1, tzinfo=timezone.utc))
        _order(db, lab, admin_user, antibody_id=ab.id, price="275.00", ordered=datetime(2026, 10, 1, tzinfo=timezone.utc))
        _order(db, lab, admin_user, antibody_id=ab.id, price="1.00", status=ReagentOrderStatus.REJECTED,
               ordered=datetime(2026, 11, 1, tzinfo=timezone.utc))
        res = client.post("/api/orders/", json={"antibody_id": str(ab.id), "quantity": 1}, headers=auth_headers)
        assert res.json()["unit_price"] == "275.00"

    def test_a_typed_price_wins(self, client, db, lab, admin_user, auth_headers):
        ab = _antibody(db, lab)
        _order(db, lab, admin_user, antibody_id=ab.id, price="250.00")
        res = client.post("/api/orders/", json={"antibody_id": str(ab.id), "quantity": 1, "unit_price": "260"}, headers=auth_headers)
        assert res.json()["unit_price"] == "260.00"

    def test_another_labs_price_is_not_used(self, db, lab, admin_user, other_lab):
        ab = _antibody(db, lab)
        other_admin = _make_user(db, other_lab, UserRole.LAB_ADMIN, "other@test.com")
        _order(db, other_lab, other_admin, antibody_id=ab.id, price="999.00")
        assert order_service.last_unit_price(db, lab.id, antibody_id=ab.id) is None

    def test_supply_orders_reuse_the_supplys_price(self, client, db, lab, admin_user, auth_headers):
        gloves = _supply(db, lab)
        _order(db, lab, admin_user, supply_id=gloves.id, price="48.00")
        res = client.post("/api/orders/", json={"supply_id": str(gloves.id), "quantity": 1}, headers=auth_headers)
        assert res.json()["unit_price"] == "48.00"

    def test_low_stock_requests_get_the_last_price(self, db, lab, admin_user):
        ab = _antibody(db, lab)
        ab.low_stock_threshold = 2
        db.commit()
        _order(db, lab, admin_user, antibody_id=ab.id, price="310.00", status=ReagentOrderStatus.RECEIVED)
        order_service.flag_low_stock(db, admin_user, {ab.id})
        flagged = db.query(ReagentOrder).filter(ReagentOrder.antibody_id == ab.id, ReagentOrder.status != ReagentOrderStatus.RECEIVED).one()
        assert flagged.unit_price == Decimal("310.00")

    def test_low_supply_requests_get_the_last_price(self, db, lab, admin_user):
        gloves = _supply(db, lab)
        gloves.low_stock_threshold = 5
        db.commit()
        _order(db, lab, admin_user, supply_id=gloves.id, price="48.00", status=ReagentOrderStatus.RECEIVED)
        order_service.flag_low_supplies(db, admin_user, {gloves.id})
        flagged = db.query(ReagentOrder).filter(ReagentOrder.supply_id == gloves.id, ReagentOrder.status != ReagentOrderStatus.RECEIVED).one()
        assert flagged.unit_price == Decimal("48.00")

    def test_price_can_be_confirmed_when_marking_ordered(self, client, db, lab, admin_user, auth_headers):
        order = _order(db, lab, admin_user, status=ReagentOrderStatus.APPROVED, price=None)
        res = client.post(f"/api/orders/{order.id}/order", json={"po_number": "PO-1", "unit_price": "42.50"}, headers=auth_headers)
        assert res.status_code == 200, res.text
        assert res.json()["unit_price"] == "42.50"
        row = db.query(AuditLog).filter(AuditLog.entity_id == order.id, AuditLog.action == "reagent_order.ordered").one()
        assert json.loads(row.before_state)["unit_price"] is None
        assert json.loads(row.after_state)["unit_price"] == "42.50"

    def test_marking_ordered_without_a_price_keeps_the_existing_one(self, client, db, lab, admin_user, auth_headers):
        order = _order(db, lab, admin_user, status=ReagentOrderStatus.APPROVED, price="30.00")
        res = client.post(f"/api/orders/{order.id}/order", json={}, headers=auth_headers)
        assert res.json()["unit_price"] == "30.00"

    def test_a_tech_cannot_set_the_price_by_placing(self, client, db, lab, admin_user, tech):
        order = _order(db, lab, admin_user, status=ReagentOrderStatus.APPROVED, price="30.00")
        res = client.post(f"/api/orders/{order.id}/order", json={"unit_price": "1"}, headers=_headers(tech))
        assert res.status_code == 403
        db.refresh(order)
        assert order.unit_price == Decimal("30.00")


DECEMBER = date(2026, 12, 1)


class TestMonthlyEmail:
    """Last month's spend emailed once to admins, skipping labs that turned it off, demo
    labs, ended trials and empty months, and only when the cron calls in its window.
    """
    def test_admins_get_last_months_spend_once(self, db, lab, admin_user, tech):
        _make_user(db, lab, UserRole.SUPERVISOR, "sup@test.com")
        _order(db, lab, admin_user, price="100.00", quantity=3)
        _order(db, lab, admin_user, price="80.00", quantity=1, ordered=datetime(2026, 10, 3, tzinfo=timezone.utc))
        [email] = build_monthly_spend_emails(db, DECEMBER)
        assert email.to == "admin@test.com"
        assert email.subject == "LabAid: Test Lab spend for November 2026"
        assert "$300.00" in email.html and "$80.00" in email.html
        db.commit()
        assert (db.get(Lab, lab.id).settings or {})[SENT_MONTH_KEY] == "2026-11"
        assert build_monthly_spend_emails(db, DECEMBER) == []

    def test_skips_labs_that_turned_it_off(self, db, lab, admin_user):
        lab.settings = {"monthly_spend_email": False}
        db.commit()
        _order(db, lab, admin_user)
        assert build_monthly_spend_emails(db, DECEMBER) == []

    def test_skips_demo_labs_and_months_with_no_orders(self, db, lab, admin_user):
        assert build_monthly_spend_emails(db, DECEMBER) == []
        _order(db, lab, admin_user)
        lab.is_demo = True
        db.commit()
        assert build_monthly_spend_emails(db, DECEMBER) == []

    def test_skips_labs_whose_trial_ended(self, db, lab, admin_user):
        lab.billing_status = "trial"
        lab.trial_ends_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
        db.commit()
        _order(db, lab, admin_user)
        assert build_monthly_spend_emails(db, DECEMBER) == []

    def test_mentions_orders_without_a_price(self, db, lab, admin_user):
        _order(db, lab, admin_user, price=None)
        [email] = build_monthly_spend_emails(db, DECEMBER)
        assert "1 order has no price, so the total leaves it out" in email.html
        assert "No price" in email.html

    def test_escapes_lab_and_vendor_names(self, db, lab, admin_user):
        lab.name = "Lab <b>"
        db.commit()
        _order(db, lab, admin_user, vendor="<script>")
        [email] = build_monthly_spend_emails(db, DECEMBER)
        assert "<script>" not in email.html and "&lt;script&gt;" in email.html
        assert "Lab &lt;b&gt;" in email.html
        assert email.subject == "LabAid: Lab <b> spend for November 2026"

    def test_endpoint_requires_cron_secret(self, client, monkeypatch):
        monkeypatch.setattr(settings, "INTERNAL_CRON_SECRET", "s3cret")
        assert client.post("/api/internal/monthly-spend-email").status_code == 401

    def test_endpoint_sends_only_in_the_window(self, client, db, lab, admin_user, monkeypatch):
        monkeypatch.setattr(settings, "INTERNAL_CRON_SECRET", "s3cret")
        sent = []
        monkeypatch.setattr("app.routers.internal.send_order_emails", lambda emails: sent.extend(emails))
        now = datetime.now(timezone.utc)
        last_month = now.replace(day=1, hour=12) - timedelta(days=1)
        _order(db, lab, admin_user, ordered=last_month)
        headers = {"Authorization": "Bearer s3cret"}

        monkeypatch.setattr(internal, "ALERT_DIGEST_HOUR_UTC", (now.hour + 1) % 24)
        assert client.post("/api/internal/monthly-spend-email", headers=headers).json()["emails"] == 0

        monkeypatch.setattr(internal, "ALERT_DIGEST_HOUR_UTC", now.hour)
        monkeypatch.setattr(internal, "SPEND_EMAIL_LAST_DAY", now.day - 1)
        assert client.post("/api/internal/monthly-spend-email", headers=headers).json()["emails"] == 0

        monkeypatch.setattr(internal, "SPEND_EMAIL_LAST_DAY", 31)
        res = client.post("/api/internal/monthly-spend-email", headers=headers)
        assert res.status_code == 200
        assert res.json() == {"emails": 1}
        assert [e.to for e in sent] == ["admin@test.com"]
        assert client.post("/api/internal/monthly-spend-email", headers=headers).json() == {"emails": 0}

    def test_setting_can_be_turned_off(self, client, lab, auth_headers):
        res = client.patch(f"/api/labs/{lab.id}/settings", json={"monthly_spend_email": False}, headers=auth_headers)
        assert res.status_code == 200
        assert client.get("/api/labs/my-settings", headers=auth_headers).json()["monthly_spend_email"] is False
