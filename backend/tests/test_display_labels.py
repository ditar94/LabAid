"""Display names for antibodies, IVD kits, orders and supplies in the audit log, count sheet and reports."""

import uuid
from types import SimpleNamespace

from app.models.models import Antibody, AuditLog, Lot, QCStatus, ReagentOrder, Supply, Vial, VialStatus
from app.services.audit import batch_resolve_audit_logs
from app.services.labels import antibody_label
from tests.test_orders import _headers


def _kit(db, lab):
    """An IVD kit: a product name and no target or fluorochrome."""
    kit = Antibody(id=uuid.uuid4(), lab_id=lab.id, name="Multitest 6-Color TBNK", designation="ivd")
    db.add(kit)
    db.commit()
    return kit


def _log(db, lab, user, entity_type, entity_id):
    """Add an audit row about one record, so its display label can be checked."""
    row = AuditLog(id=uuid.uuid4(), lab_id=lab.id, user_id=user.id, action="test", entity_type=entity_type, entity_id=entity_id)
    db.add(row)
    db.commit()
    return row


class TestAntibodyLabel:
    """How a reagent is named: an IVD kit's product name first, else target and fluorochrome."""
    def test_kit_name_wins(self):
        assert antibody_label(SimpleNamespace(name="Multitest", target=None, fluorochrome=None)) == "Multitest"

    def test_target_and_fluorochrome(self):
        assert antibody_label(SimpleNamespace(name=None, target="CD3", fluorochrome="PE")) == "CD3-PE"

    def test_nothing_to_show(self):
        assert antibody_label(SimpleNamespace(name=None, target=None, fluorochrome=None)) == "Unnamed"
        assert antibody_label(None) is None


class TestAuditLabels:
    """The audit log names kit lots and vials by the kit's name, and names orders and supplies."""
    def test_kit_lot_and_vial_use_the_kit_name(self, db, lab, admin_user):
        kit = _kit(db, lab)
        lot = Lot(id=uuid.uuid4(), lab_id=lab.id, antibody_id=kit.id, lot_number="530289", qc_status=QCStatus.APPROVED)
        vial = Vial(id=uuid.uuid4(), lab_id=lab.id, lot_id=lot.id, status=VialStatus.SEALED)
        db.add_all([lot, vial])
        db.commit()
        logs = [_log(db, lab, admin_user, "antibody", kit.id), _log(db, lab, admin_user, "lot", lot.id),
                _log(db, lab, admin_user, "vial", vial.id)]

        labels, _ = batch_resolve_audit_logs(db, logs)

        assert labels[kit.id] == "Multitest 6-Color TBNK"
        assert labels[lot.id] == "Multitest 6-Color TBNK — Lot 530289"
        assert labels[vial.id] == "Multitest 6-Color TBNK (Lot 530289)"

    def test_orders_and_supplies_are_named(self, db, lab, admin_user):
        kit = _kit(db, lab)
        gloves = Supply(id=uuid.uuid4(), lab_id=lab.id, name="Nitrile gloves, L")
        db.add(gloves)
        orders = [
            ReagentOrder(id=uuid.uuid4(), lab_id=lab.id, antibody_id=kit.id, quantity=1, requested_by=admin_user.id),
            ReagentOrder(id=uuid.uuid4(), lab_id=lab.id, supply_id=gloves.id, quantity=1, requested_by=admin_user.id),
            ReagentOrder(id=uuid.uuid4(), lab_id=lab.id, item_name="New CD19 clone", quantity=1, requested_by=admin_user.id),
        ]
        db.add_all(orders)
        db.commit()
        logs = [_log(db, lab, admin_user, "reagent_order", o.id) for o in orders]
        logs.append(_log(db, lab, admin_user, "supply", gloves.id))

        labels, lineage = batch_resolve_audit_logs(db, logs)

        assert [labels[o.id] for o in orders] == [
            "Order: Multitest 6-Color TBNK", "Order: Nitrile gloves, L", "Order: New CD19 clone",
        ]
        assert labels[gloves.id] == "Nitrile gloves, L"
        assert lineage[orders[0].id]["antibody_id"] == kit.id


class TestCountSheet:
    """Kit rows on the count sheet show the kit's name."""
    def test_kit_rows_show_the_kit_name(self, client, db, lab, admin_user):
        kit = _kit(db, lab)
        lot = Lot(id=uuid.uuid4(), lab_id=lab.id, antibody_id=kit.id, lot_number="K-1", qc_status=QCStatus.APPROVED)
        db.add_all([lot, Vial(id=uuid.uuid4(), lab_id=lab.id, lot_id=lot.id, status=VialStatus.SEALED)])
        db.commit()

        rows = client.get("/api/stock-count/sheet", headers=_headers(admin_user)).json()

        assert [r["antibody"] for r in rows] == ["Multitest 6-Color TBNK"]


class TestGlobalSearchLots:
    """The super admin's search names an IVD kit's lot by the kit, not a blank."""
    def test_kit_lot_carries_kit_name(self, client, db, lab, super_token):
        kit = _kit(db, lab)
        db.add(Lot(id=uuid.uuid4(), lab_id=lab.id, antibody_id=kit.id, lot_number="KITLOT-77"))
        db.commit()
        r = client.get("/api/search/global", params={"q": "KITLOT-77"}, headers={"Authorization": f"Bearer {super_token}"})
        assert r.status_code == 200
        [lot] = r.json()["lots"]
        assert lot["antibody_name"] == "Multitest 6-Color TBNK"
        assert lot["antibody_target"] is None
