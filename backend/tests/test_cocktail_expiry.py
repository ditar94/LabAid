"""A cocktail can't outlast its ingredients.

Preparing a cocktail refuses failed or expired source lots and caps the
expiry at the earliest source lot expiry. Renewal is refused once a source
lot has expired, and its new expiry is capped the same way.
"""

import uuid
from datetime import date, timedelta

import pytest

from app.models.models import (
    Antibody,
    Lab,
    AuditLog,
    CocktailLot,
    CocktailLotSource,
    CocktailRecipe,
    CocktailRecipeComponent,
    Lot,
    QCStatus,
)

TODAY = date.today()


@pytest.fixture()
def headers(admin_token):
    """The lab admin's auth headers."""
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.fixture()
def recipe(db, lab):
    """A 30-day recipe with two antibody components."""
    recipe = CocktailRecipe(id=uuid.uuid4(), lab_id=lab.id, name="T-cell panel", shelf_life_days=30)
    db.add(recipe)
    for i, target in enumerate(["CD3", "CD4"]):
        ab = Antibody(id=uuid.uuid4(), lab_id=lab.id, target=target, fluorochrome="FITC")
        db.add_all([ab, CocktailRecipeComponent(id=uuid.uuid4(), recipe_id=recipe.id, antibody_id=ab.id, ordinal=i)])
    db.commit()
    return recipe


def _source_lots(db, lab, recipe, expirations, qc=QCStatus.APPROVED):
    """One lot per component, expiring on the given dates."""
    lots = []
    for comp, exp in zip(sorted(recipe.components, key=lambda c: c.ordinal), expirations):
        lot = Lot(
            id=uuid.uuid4(), lab_id=lab.id, antibody_id=comp.antibody_id,
            lot_number=f"S-{uuid.uuid4().hex[:6]}", expiration_date=exp, qc_status=qc,
        )
        db.add(lot)
        lots.append((comp, lot))
    db.commit()
    return lots


def _prepare(client, headers, recipe, lots, expiration_date=None):
    """Prepare a cocktail lot from `lots` (component and source lot pairs) through the API,
    with an optional typed expiry.
    """
    body = {
        "recipe_id": str(recipe.id),
        "lot_number": f"CK-{uuid.uuid4().hex[:6]}",
        "preparation_date": TODAY.isoformat(),
        "sources": [{"component_id": str(c.id), "source_lot_id": str(lot.id)} for c, lot in lots],
    }
    if expiration_date:
        body["expiration_date"] = expiration_date.isoformat()
    return client.post("/api/cocktails/lots", headers=headers, json=body)


class TestPreparing:
    """A cocktail's expiry can't be later than its earliest-expiring source lot, and expired
    or failed source lots are refused.
    """
    def test_expiry_capped_at_earliest_source(self, client, db, lab, recipe, headers):
        lots = _source_lots(db, lab, recipe, [TODAY + timedelta(days=200), TODAY + timedelta(days=10)])

        res = _prepare(client, headers, recipe, lots)

        assert res.status_code == 200, res.text
        assert res.json()["expiration_date"] == (TODAY + timedelta(days=10)).isoformat()

    def test_shelf_life_used_when_sources_last_longer(self, client, db, lab, recipe, headers):
        lots = _source_lots(db, lab, recipe, [TODAY + timedelta(days=200), None])

        res = _prepare(client, headers, recipe, lots)

        assert res.json()["expiration_date"] == (TODAY + timedelta(days=30)).isoformat()

    def test_explicit_expiry_after_source_refused(self, client, db, lab, recipe, headers):
        lots = _source_lots(db, lab, recipe, [TODAY + timedelta(days=10), TODAY + timedelta(days=200)])

        res = _prepare(client, headers, recipe, lots, expiration_date=TODAY + timedelta(days=20))

        assert res.status_code == 400
        assert "can't expire after source lot" in res.json()["detail"]
        assert db.query(CocktailLot).count() == 0
        assert db.query(AuditLog).filter(AuditLog.action == "cocktail_lot.created").count() == 0

    def test_explicit_expiry_on_or_before_source_allowed(self, client, db, lab, recipe, headers):
        lots = _source_lots(db, lab, recipe, [TODAY + timedelta(days=10), TODAY + timedelta(days=200)])

        res = _prepare(client, headers, recipe, lots, expiration_date=TODAY + timedelta(days=10))

        assert res.status_code == 200, res.text

    def test_expired_source_refused(self, client, db, lab, recipe, headers):
        lots = _source_lots(db, lab, recipe, [TODAY - timedelta(days=1), TODAY + timedelta(days=200)])

        res = _prepare(client, headers, recipe, lots)

        assert res.status_code == 400
        assert "expired" in res.json()["detail"]
        assert db.query(CocktailLot).count() == 0

    def test_failed_source_refused(self, client, db, lab, recipe, headers):
        lots = _source_lots(db, lab, recipe, [None, None], qc=QCStatus.FAILED)

        res = _prepare(client, headers, recipe, lots)

        assert res.status_code == 400
        assert "failed QC" in res.json()["detail"]
        assert db.query(CocktailLot).count() == 0


class TestRenewing:
    """Renewing a cocktail lot follows the same limits: capped at the earliest source
    expiry, refused once a source has expired or failed QC.
    """
    def _cocktail(self, db, lab, admin_user, recipe, lots):
        """A cocktail lot prepared 30 days ago from `lots`, expiring today."""
        cocktail = CocktailLot(
            id=uuid.uuid4(), lab_id=lab.id, recipe_id=recipe.id, lot_number="CK-1",
            preparation_date=TODAY - timedelta(days=30), expiration_date=TODAY, created_by=admin_user.id,
        )
        db.add(cocktail)
        db.add_all(
            CocktailLotSource(id=uuid.uuid4(), cocktail_lot_id=cocktail.id, component_id=c.id, source_lot_id=lot.id)
            for c, lot in lots
        )
        db.commit()
        return cocktail

    def _renew(self, client, headers, cocktail):
        """Renew a cocktail lot through the API."""
        return client.post(f"/api/cocktails/lots/{cocktail.id}/renew", headers=headers)

    def test_renewal_capped_at_earliest_source(self, client, db, lab, admin_user, recipe, headers):
        lots = _source_lots(db, lab, recipe, [TODAY + timedelta(days=5), TODAY + timedelta(days=200)])
        cocktail = self._cocktail(db, lab, admin_user, recipe, lots)

        res = self._renew(client, headers, cocktail)

        assert res.status_code == 200, res.text
        assert res.json()["expiration_date"] == (TODAY + timedelta(days=5)).isoformat()

    def test_renewal_refused_after_source_expired(self, client, db, lab, admin_user, recipe, headers):
        lots = _source_lots(db, lab, recipe, [TODAY - timedelta(days=1), TODAY + timedelta(days=200)])
        cocktail = self._cocktail(db, lab, admin_user, recipe, lots)

        res = self._renew(client, headers, cocktail)

        assert res.status_code == 409
        db.expire_all()
        renewed = db.get(CocktailLot, cocktail.id)
        assert renewed.renewal_count == 0
        assert renewed.expiration_date == TODAY
        assert db.query(AuditLog).filter(AuditLog.action == "cocktail_lot.renewed").count() == 0

    def test_renewal_refused_after_source_failed_qc(self, client, db, lab, admin_user, recipe, headers):
        lots = _source_lots(db, lab, recipe, [None, None])
        lots[0][1].qc_status = QCStatus.FAILED
        cocktail = self._cocktail(db, lab, admin_user, recipe, lots)

        res = self._renew(client, headers, cocktail)

        assert res.status_code == 409
        assert "failed QC" in res.json()["detail"]

    def test_other_labs_source_lot_ignored(self, client, db, lab, admin_user, recipe, headers):
        lots = _source_lots(db, lab, recipe, [TODAY + timedelta(days=200), None])
        other = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
        foreign = Lot(
            id=uuid.uuid4(), lab_id=other.id, antibody_id=lots[1][0].antibody_id,
            lot_number="FOREIGN", expiration_date=TODAY - timedelta(days=1),
        )
        db.add_all([other, foreign])
        db.commit()
        cocktail = self._cocktail(db, lab, admin_user, recipe, [lots[0], (lots[1][0], foreign)])

        res = self._renew(client, headers, cocktail)

        assert res.status_code == 200, res.text
        assert res.json()["expiration_date"] == (TODAY + timedelta(days=30)).isoformat()
