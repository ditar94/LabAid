"""End-to-end tests of the barcode scanning workflow.

These lock in how BD (GS1 DataMatrix) and Sysmex (QR) labels are read today,
how an unknown barcode is filled in from the community catalog, the Sysmex
catalog and the FDA's AccessGUDID database, and how a tech's request for a
reagent the lab has never had reaches a supervisor for approval.

The FDA lookups are mocked with records copied from AccessGUDID, so the
suite runs offline.
"""

import uuid
from datetime import date, timedelta
from unittest.mock import AsyncMock, patch

import pytest

from app.core.security import create_access_token, hash_password
from app.models.models import (
    Antibody,
    ReagentComponent,
    AuditLog,
    Lab,
    Lot,
    QCStatus,
    User,
    UserRole,
    VendorCatalog,
    Vial,
)
from app.services.barcode_parser import parse_sysmex_barcode
from app.services.gs1_parser import extract_fields, parse_gs1

GS = "\x1d"

# A Sysmex CyFlow QR code: catalog AX750746 (CD45 Pacific Orange), lot 908957,
# expiring 2026-08-26, ASR.
SYSMEX_QR = "AX750746908957260826ASR"

# BD CD45 (2D1) PerCP, catalog 340665, as listed in AccessGUDID.
BD_CD45_GTIN = "00382903406654"
BD_CD45_GUDID = {
    "brand_name": "N/A",
    "company_name": "Becton, Dickinson And Company",
    "catalog_number": "340665",
    "description": "BD® CD45 (2D1) PerCP",
}
# BD labels put the variable-length lot last, so no GS separator is needed.
BD_CD45_LABEL = f"01{BD_CD45_GTIN}17280630104123456"

# BD Multitest CD3/CD16+CD56/CD45/CD19, catalog 340500.
BD_MULTITEST_GTIN = "00382903405008"
BD_MULTITEST_GUDID = {
    "brand_name": "BD Multitest",
    "company_name": "Becton, Dickinson And Company",
    "catalog_number": "340500",
    "description": "Multitest CD3/CD16+CD56/CD45/CD19 IVD",
}
BD_MULTITEST_LABEL = f"01{BD_MULTITEST_GTIN}1727123110MT5501"


def _headers(user):
    """Bearer headers for a user, minted directly so tests skip the rate-limited login."""
    token = create_access_token({
        "sub": str(user.id),
        "lab_id": str(user.lab_id),
        "role": user.role.value,
    })
    return {"Authorization": f"Bearer {token}"}


def _make_user(db, lab, role):
    """Add an active user with the given role and a unique email to a lab."""
    user = User(
        id=uuid.uuid4(),
        lab_id=lab.id,
        email=f"{role.value}-{uuid.uuid4().hex[:6]}@test.com",
        hashed_password=hash_password("password123"),
        full_name=f"{role.value.title()} User",
        role=role,
        is_active=True,
        must_change_password=False,
    )
    db.add(user)
    db.commit()
    return user


@pytest.fixture()
def tech(db, lab):
    """A tech in the test lab: can scan and submit new-lot requests but not approve them."""
    return _make_user(db, lab, UserRole.TECH)


@pytest.fixture()
def supervisor(db, lab):
    """A supervisor in the test lab, who reviews and approves new-lot requests."""
    return _make_user(db, lab, UserRole.SUPERVISOR)


@pytest.fixture()
def read_only(db, lab):
    """A read-only user in the test lab, who may not scan or submit anything."""
    return _make_user(db, lab, UserRole.READ_ONLY)


@pytest.fixture()
def other_lab(db):
    """A second lab, for checking scans and requests never cross labs."""
    other = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
    db.add(other)
    db.commit()
    return other


@pytest.fixture()
def other_supervisor(db, other_lab):
    """A supervisor in the other lab."""
    return _make_user(db, other_lab, UserRole.SUPERVISOR)


@pytest.fixture()
def no_fda():
    """Make every AccessGUDID call return nothing, and fail if a test relies on the network."""
    with patch("app.routers.scan.lookup_gudid", new=AsyncMock(return_value=[])) as by_gtin, \
         patch("app.routers.scan.search_gudid_by_catalog", new=AsyncMock(return_value=[])) as by_catalog:
        yield by_gtin, by_catalog


def _add_lot(db, lab, barcode, lot_number="L1", target="CD4", fluoro="FITC",
             qc=QCStatus.APPROVED, expires=None):
    """Add a reagent and one lot with the given vendor barcode, so a scan of that barcode
    has something to find.
    """
    antibody = Antibody(id=uuid.uuid4(), lab_id=lab.id, target=target, fluorochrome=fluoro)
    db.add(antibody)
    lot = Lot(
        id=uuid.uuid4(), lab_id=lab.id, antibody_id=antibody.id, lot_number=lot_number,
        vendor_barcode=barcode, qc_status=qc,
        expiration_date=expires or date.today() + timedelta(days=365),
    )
    db.add(lot)
    db.commit()
    return lot


# ── Label parsing ─────────────────────────────────────────────────────────


class TestSysmexLabels:
    """Reading Sysmex labels: catalog number, lot, expiry and designation, tolerating
    scanner quirks and refusing codes that aren't Sysmex.
    """
    def test_reads_catalog_lot_expiry_and_designation(self):
        assert parse_sysmex_barcode(SYSMEX_QR) == {
            "format": "sysmex",
            "vendor": "Sysmex",
            "catalog_number": "AX750746",
            "lot_number": "908957",
            "expiration_date": "2026-08-26",
            "designation": "asr",
        }

    @pytest.mark.parametrize("designation,expected", [
        ("RUO", "ruo"), ("ASR", "asr"), ("IVD", "ivd"), ("CE", "ivd"),
    ])
    def test_designations(self, designation, expected):
        parsed = parse_sysmex_barcode(f"AX750746908957260826{designation}")
        assert parsed["designation"] == expected

    def test_scanner_whitespace_and_lowercase_are_tolerated(self):
        parsed = parse_sysmex_barcode("  ax750746908957260826asr\r\n")
        assert parsed["catalog_number"] == "AX750746"
        assert parsed["lot_number"] == "908957"

    @pytest.mark.parametrize("barcode", [
        "",
        "AX75074690895726082",          # cut off mid-scan
        "AX750746908957260826XYZ",      # unknown designation
        "A1750746908957260826ASR",      # catalog must start with two letters
        BD_CD45_LABEL,                  # a BD label is not a Sysmex label
    ])
    def test_rejects_partial_or_foreign_codes(self, barcode):
        assert parse_sysmex_barcode(barcode) is None

    def test_impossible_date_keeps_lot_and_drops_expiry(self):
        parsed = parse_sysmex_barcode("AX750746908957261332ASR")
        assert parsed["lot_number"] == "908957"
        assert parsed["expiration_date"] is None


class TestBdGs1Labels:
    """Reading BD GS1 labels: GTIN, expiry and lot, including phone camera output, missing
    separators and day 00 expiry dates.
    """
    def test_reads_gtin_expiry_and_lot(self):
        fields = extract_fields(parse_gs1(BD_CD45_LABEL))
        assert fields["gtin"] == BD_CD45_GTIN
        assert fields["expiration_date"] == date(2028, 6, 30)
        assert fields["lot_number"] == "4123456"

    def test_phone_camera_output_with_symbology_prefix(self):
        # Camera decoders may report the ]d2 DataMatrix prefix and a trailing newline.
        fields = extract_fields(parse_gs1(f"]d2{BD_CD45_LABEL}\n"))
        assert fields["gtin"] == BD_CD45_GTIN
        assert fields["lot_number"] == "4123456"

    @pytest.mark.parametrize("separator", [GS, "{GS}", "<GS>", "␝"])
    def test_lot_before_expiry_needs_a_separator(self, separator):
        label = f"01{BD_CD45_GTIN}104123456{separator}17280630"
        fields = extract_fields(parse_gs1(label))
        assert fields["lot_number"] == "4123456"
        assert fields["expiration_date"] == date(2028, 6, 30)

    def test_day_00_means_end_of_month(self):
        fields = extract_fields(parse_gs1(f"01{BD_CD45_GTIN}1728020010X"))
        assert fields["expiration_date"] == date(2028, 2, 29)

    @pytest.mark.parametrize("barcode", ["", "HELLO", "ABC-123", "   "])
    def test_non_gs1_text_is_not_parsed(self, barcode):
        assert parse_gs1(barcode) == {}


# ── Scanning a vial the lab already has ───────────────────────────────────


class TestScanKnownVial:
    """Scanning a barcode the lab already has: finding the lot, lab scoping, read-only
    refusal and QC warnings.
    """
    def test_finds_lot_by_scanned_barcode(self, client, db, lab, tech):
        lot = _add_lot(db, lab, BD_CD45_LABEL, lot_number="4123456")
        res = client.post("/api/scan/lookup", headers=_headers(tech), json={"barcode": BD_CD45_LABEL})
        assert res.status_code == 200, res.text
        assert res.json()["lot"]["id"] == str(lot.id)

    def test_typed_lot_number_finds_lot(self, client, db, lab, tech):
        lot = _add_lot(db, lab, SYSMEX_QR, lot_number="908957")
        res = client.post("/api/scan/lookup", headers=_headers(tech), json={"barcode": "908957"})
        assert res.status_code == 200, res.text
        assert res.json()["lot"]["id"] == str(lot.id)

    def test_unknown_barcode_is_404(self, client, db, lab, tech):
        res = client.post("/api/scan/lookup", headers=_headers(tech), json={"barcode": SYSMEX_QR})
        assert res.status_code == 404

    def test_another_labs_vial_is_not_found(self, client, db, lab, other_lab, tech):
        _add_lot(db, other_lab, SYSMEX_QR, lot_number="908957")
        res = client.post("/api/scan/lookup", headers=_headers(tech), json={"barcode": SYSMEX_QR})
        assert res.status_code == 404
        res = client.post("/api/scan/lookup", headers=_headers(tech), json={"barcode": "908957"})
        assert res.status_code == 404

    def test_read_only_users_cannot_scan(self, client, db, lab, read_only):
        _add_lot(db, lab, SYSMEX_QR)
        res = client.post("/api/scan/lookup", headers=_headers(read_only), json={"barcode": SYSMEX_QR})
        assert res.status_code == 403

    def test_failed_qc_lot_warns(self, client, db, lab, tech):
        _add_lot(db, lab, SYSMEX_QR, qc=QCStatus.FAILED)
        res = client.post("/api/scan/lookup", headers=_headers(tech), json={"barcode": SYSMEX_QR})
        assert "failed QC" in res.json()["qc_warning"]

    def test_pending_qc_lot_warns(self, client, db, lab, tech):
        _add_lot(db, lab, SYSMEX_QR, qc=QCStatus.PENDING)
        res = client.post("/api/scan/lookup", headers=_headers(tech), json={"barcode": SYSMEX_QR})
        assert "must be approved" in res.json()["qc_warning"]


# ── Filling in an unknown barcode (enrich) ────────────────────────────────


class TestEnrichSysmex:
    """Filling in a new Sysmex reagent's details: from the Sysmex catalog, the community
    catalog first when it knows the product, and the FDA device database as a fallback.
    """
    def test_sysmex_catalog_fills_target_and_fluorochrome(self, client, tech, no_fda):
        res = client.post("/api/scan/enrich", headers=_headers(tech), json={"barcode": SYSMEX_QR})
        body = res.json()
        assert body["parsed"] is True
        assert body["format"] == "sysmex"
        assert body["vendor"] == "SYSMEX"
        assert body["catalog_number"] == "AX750746"
        assert body["lot_number"] == "908957"
        assert body["expiration_date"] == "2026-08-26"
        assert body["target"] == "CD45"
        assert body["fluorochrome"]
        assert body["from_shared_catalog"] is False
        # The static catalog answers first, so the FDA is never asked.
        no_fda[1].assert_not_awaited()

    def test_community_catalog_wins_over_sysmex_catalog(self, client, db, tech, no_fda):
        db.add(VendorCatalog(
            catalog_number="AX750746", vendor="SYSMEX", target="CD45",
            target_normalized="CD45", fluorochrome="PacO", fluorochrome_normalized="PACO",
            designation="asr", use_count=3, conflict_count=0,
        ))
        db.commit()
        body = client.post("/api/scan/enrich", headers=_headers(tech), json={"barcode": SYSMEX_QR}).json()
        assert body["from_shared_catalog"] is True
        assert body["fluorochrome"] == "PacO"
        assert body["catalog_use_count"] == 3

    def test_unlisted_sysmex_catalog_falls_back_to_fda_search(self, client, tech):
        device = {**BD_CD45_GUDID, "gtin": BD_CD45_GTIN, "catalog_number": "ZZ000001"}
        with patch("app.routers.scan.search_gudid_by_catalog", new=AsyncMock(return_value=[device])) as search:
            body = client.post(
                "/api/scan/enrich", headers=_headers(tech), json={"barcode": "ZZ000001908957260826RUO"},
            ).json()
        search.assert_awaited_once_with("ZZ000001")
        assert body["target"] == "CD45"
        assert body["gtin"] == BD_CD45_GTIN
        assert "FDA database" in body["warnings"][0]

    def test_unlisted_sysmex_with_no_fda_match_still_reads_label(self, client, tech, no_fda):
        body = client.post(
            "/api/scan/enrich", headers=_headers(tech), json={"barcode": "ZZ000001908957260826RUO"},
        ).json()
        assert body["parsed"] is True
        assert body["lot_number"] == "908957"
        assert body["target"] is None


class TestEnrichBd:
    """Filling in a new BD reagent's details from the FDA device database or the community
    catalog, and still reading lot and expiry when neither knows it.
    """
    def test_fda_record_fills_vendor_catalog_target_fluorochrome(self, client, tech):
        with patch("app.routers.scan.lookup_gudid", new=AsyncMock(return_value=[BD_CD45_GUDID])):
            body = client.post("/api/scan/enrich", headers=_headers(tech), json={"barcode": BD_CD45_LABEL}).json()
        assert body["format"] == "gs1"
        assert body["gtin"] == BD_CD45_GTIN
        assert body["lot_number"] == "4123456"
        assert body["expiration_date"] == "2028-06-30"
        assert body["vendor"] == "BD"
        assert body["catalog_number"] == "340665"
        assert body["target"] == "CD45"
        assert body["fluorochrome"] == "PERCP"

    def test_multitest_kit_is_suggested_as_ivd_with_product_name(self, client, tech):
        with patch("app.routers.scan.lookup_gudid", new=AsyncMock(return_value=[BD_MULTITEST_GUDID])):
            body = client.post("/api/scan/enrich", headers=_headers(tech), json={"barcode": BD_MULTITEST_LABEL}).json()
        assert body["suggested_designation"] == "IVD"
        assert body["product_name"] == "Multitest CD3/CD16+CD56/CD45/CD19 IVD"
        assert body["target"] is None

    def test_gtin_missing_from_fda_still_reads_lot_and_expiry(self, client, tech, no_fda):
        body = client.post("/api/scan/enrich", headers=_headers(tech), json={"barcode": BD_CD45_LABEL}).json()
        assert body["parsed"] is True
        assert body["lot_number"] == "4123456"
        assert body["vendor"] is None
        assert any("FDA database" in w for w in body["warnings"])

    def test_community_catalog_answers_before_fda(self, client, db, tech, no_fda):
        db.add(VendorCatalog(
            gtin=BD_CD45_GTIN, catalog_number="340665", vendor="BD", target="CD45",
            target_normalized="CD45", fluorochrome="PerCP", fluorochrome_normalized="PERCP",
            designation="ivd", use_count=2, conflict_count=0,
        ))
        db.commit()
        body = client.post("/api/scan/enrich", headers=_headers(tech), json={"barcode": BD_CD45_LABEL}).json()
        assert body["from_shared_catalog"] is True
        assert body["fluorochrome"] == "PerCP"
        no_fda[0].assert_not_awaited()


class TestEnrichEdgeCases:
    """Unreadable barcodes fall back to manual entry; read-only users can't look anything up."""
    @pytest.mark.parametrize("barcode", ["HELLO-123", "AX75074690895"])
    def test_unreadable_or_partial_barcode_asks_for_manual_entry(self, client, tech, barcode, no_fda):
        body = client.post("/api/scan/enrich", headers=_headers(tech), json={"barcode": barcode}).json()
        assert body["parsed"] is False

    def test_read_only_users_cannot_enrich(self, client, read_only, no_fda):
        res = client.post("/api/scan/enrich", headers=_headers(read_only), json={"barcode": SYSMEX_QR})
        assert res.status_code == 403


# ── A tech scans a reagent the lab has never had ──────────────────────────


def _submit_request(client, tech, barcode=BD_CD45_LABEL, storage_unit_id=None):
    """Submit a new-lot request as a tech for a scanned barcode the lab doesn't have yet."""
    res = client.post("/api/lot-requests/", headers=_headers(tech), json={
        "barcode": barcode,
        "lot_number": "4123456",
        "expiration_date": "2028-06-30",
        "quantity": 3,
        "storage_unit_id": storage_unit_id,
        "enrichment_data": {"gtin": BD_CD45_GTIN, "vendor": "BD", "catalog_number": "340665"},
        "proposed_antibody": {
            "designation": "ruo", "target": "CD45", "fluorochrome": "PerCP",
            "clone": "2D1", "vendor": "BD", "catalog_number": "340665",
        },
    })
    assert res.status_code == 200, res.text
    return res.json()["id"]


class TestNewReagentRequest:
    """A tech's request to add a lot the lab doesn't have: who can see, approve or reject
    it, and what approval creates.
    """
    def test_supervisor_approval_creates_reagent_lot_and_vials(self, client, db, lab, tech, supervisor):
        request_id = _submit_request(client, tech)
        res = client.patch(f"/api/lot-requests/{request_id}/approve", headers=_headers(supervisor))
        assert res.status_code == 200, res.text
        assert res.json()["status"] == "approved"

        antibody = db.query(Antibody).filter(Antibody.lab_id == lab.id).one()
        assert (antibody.target, antibody.fluorochrome, antibody.catalog_number) == ("CD45", "PerCP", "340665")
        lot = db.query(Lot).filter(Lot.antibody_id == antibody.id).one()
        assert lot.vendor_barcode == BD_CD45_LABEL
        assert lot.lot_number == "4123456"
        assert db.query(Vial).filter(Vial.lot_id == lot.id).count() == 3

        # The new lot is found the next time anyone scans it.
        scan = client.post("/api/scan/lookup", headers=_headers(tech), json={"barcode": BD_CD45_LABEL})
        assert scan.json()["lot"]["id"] == str(lot.id)

        actions = {a.action for a in db.query(AuditLog).filter(AuditLog.lab_id == lab.id)}
        assert {"lot_request.submitted", "antibody.created", "lot.created", "lot_request.approved"} <= actions

    def test_tech_sees_only_own_requests_and_cannot_approve(self, client, db, lab, tech, supervisor):
        request_id = _submit_request(client, tech)
        other_tech = _make_user(db, lab, UserRole.TECH)
        assert client.get("/api/lot-requests/", headers=_headers(other_tech)).json() == []
        assert client.patch(f"/api/lot-requests/{request_id}/approve", headers=_headers(tech)).status_code == 403
        assert client.patch(f"/api/lot-requests/{request_id}/approve", headers=_headers(other_tech)).status_code == 403
        assert db.query(Antibody).count() == 0

    def test_read_only_cannot_submit(self, client, read_only):
        res = client.post("/api/lot-requests/", headers=_headers(read_only), json={
            "barcode": SYSMEX_QR, "quantity": 1, "expiration_date": "2026-08-26",
            "proposed_antibody": {"designation": "ruo", "target": "CD45", "fluorochrome": "PE"},
        })
        assert res.status_code == 403

    def test_another_labs_supervisor_cannot_see_or_approve(self, client, db, tech, other_supervisor):
        request_id = _submit_request(client, tech)
        assert client.get("/api/lot-requests/", headers=_headers(other_supervisor)).json() == []
        res = client.patch(f"/api/lot-requests/{request_id}/approve", headers=_headers(other_supervisor))
        assert res.status_code == 404
        assert db.query(Antibody).count() == 0

    def test_request_cannot_be_approved_twice(self, client, db, tech, supervisor):
        request_id = _submit_request(client, tech)
        assert client.patch(f"/api/lot-requests/{request_id}/approve", headers=_headers(supervisor)).status_code == 200
        assert client.patch(f"/api/lot-requests/{request_id}/approve", headers=_headers(supervisor)).status_code == 400
        assert db.query(Lot).count() == 1

    def test_rejection_needs_a_reason_and_creates_nothing(self, client, db, lab, tech, supervisor):
        request_id = _submit_request(client, tech)
        url = f"/api/lot-requests/{request_id}/reject"
        assert client.patch(url, headers=_headers(supervisor), json={"rejection_note": "  "}).status_code == 400
        res = client.patch(url, headers=_headers(supervisor), json={"rejection_note": "Wrong clone"})
        assert res.json()["status"] == "rejected"
        assert db.query(Antibody).count() == 0
        assert db.query(AuditLog).filter(AuditLog.action == "lot_request.rejected").count() == 1

    def test_supervisor_can_correct_the_lot_number_before_approving(self, client, db, tech, supervisor):
        request_id = _submit_request(client, tech)
        res = client.patch(
            f"/api/lot-requests/{request_id}/approve", headers=_headers(supervisor),
            json={"lot_number": "4123457", "quantity": 5},
        )
        assert res.status_code == 200, res.text
        lot = db.query(Lot).one()
        assert lot.lot_number == "4123457"
        assert db.query(Vial).filter(Vial.lot_id == lot.id).count() == 5

    def test_expiry_is_required_unless_none_printed(self, client, tech):
        body = {
            "barcode": SYSMEX_QR, "quantity": 1,
            "proposed_antibody": {"designation": "ruo", "target": "CD45", "fluorochrome": "PE"},
        }
        assert client.post("/api/lot-requests/", headers=_headers(tech), json=body).status_code in (400, 422)
        body["no_expiration_date"] = True
        assert client.post("/api/lot-requests/", headers=_headers(tech), json=body).status_code == 200


# ── Community learning ────────────────────────────────────────────────────


class TestCommunityCatalog:
    """Registering a lot teaches other labs what the barcode is, and a lab that disagrees is
    counted as a conflict.
    """
    def test_registering_a_bd_lot_teaches_other_labs(self, client, db, lab, admin_user, other_supervisor, no_fda):
        antibody = Antibody(id=uuid.uuid4(), lab_id=lab.id, target="CD45", fluorochrome="PerCP",
                            vendor="BD", catalog_number="340665")
        db.add(antibody)
        db.commit()
        res = client.post("/api/lots/", headers=_headers(admin_user), json={
            "antibody_id": str(antibody.id), "lot_number": "4123456", "vendor_barcode": BD_CD45_LABEL,
            "expiration_date": "2028-06-30", "barcode_format": "gs1", "barcode_gtin": BD_CD45_GTIN,
            "barcode_vendor": "BD", "barcode_catalog_number": "340665",
        })
        assert res.status_code == 200, res.text

        body = client.post(
            "/api/scan/enrich", headers=_headers(other_supervisor), json={"barcode": BD_CD45_LABEL},
        ).json()
        assert body["from_shared_catalog"] is True
        assert (body["target"], body["catalog_number"], body["vendor"]) == ("CD45", "340665", "BD")
        no_fda[0].assert_not_awaited()

    def test_registering_a_sysmex_lot_teaches_other_labs(self, client, db, lab, admin_user, other_supervisor, no_fda):
        antibody = Antibody(id=uuid.uuid4(), lab_id=lab.id, target="CD45", fluorochrome="PacO")
        db.add(antibody)
        db.commit()
        client.post("/api/lots/", headers=_headers(admin_user), json={
            "antibody_id": str(antibody.id), "lot_number": "908957", "vendor_barcode": SYSMEX_QR,
            "expiration_date": "2026-08-26", "barcode_format": "sysmex",
            "barcode_vendor": "SYSMEX", "barcode_catalog_number": "AX750746",
        })
        body = client.post("/api/scan/enrich", headers=_headers(other_supervisor), json={"barcode": SYSMEX_QR}).json()
        assert body["from_shared_catalog"] is True
        assert body["fluorochrome"] == "PACO"

    def test_a_disagreeing_lab_is_counted_as_a_conflict(self, client, db, lab, other_lab, admin_user, no_fda):
        db.add(VendorCatalog(
            gtin=BD_CD45_GTIN, catalog_number="340665", vendor="BD", target="CD45",
            target_normalized="CD45", fluorochrome="PerCP", fluorochrome_normalized="PERCP",
            use_count=1, conflict_count=0,
        ))
        antibody = Antibody(id=uuid.uuid4(), lab_id=lab.id, target="CD45", fluorochrome="FITC")
        db.add(antibody)
        db.commit()
        client.post("/api/lots/", headers=_headers(admin_user), json={
            "antibody_id": str(antibody.id), "lot_number": "X", "vendor_barcode": BD_CD45_LABEL,
            "expiration_date": "2028-06-30", "barcode_format": "gs1", "barcode_gtin": BD_CD45_GTIN,
        })
        entry = db.query(VendorCatalog).one()
        assert (entry.use_count, entry.conflict_count) == (1, 1)


# ── Fixes found by these tests ────────────────────────────────────────────


class TestSameVialDifferentScanner:
    """A vial must be found whether it was scanned by phone camera or USB scanner."""

    CAMERA = f"01{BD_CD45_GTIN}104123456{GS}17280630"   # camera keeps the GS separator
    USB = f"01{BD_CD45_GTIN}10412345617280630"          # keyboard scanner drops it

    def test_usb_scan_finds_lot_registered_by_camera(self, client, db, lab, tech):
        lot = _add_lot(db, lab, self.CAMERA, lot_number="4123456")
        res = client.post("/api/scan/lookup", headers=_headers(tech), json={"barcode": self.USB})
        assert res.status_code == 200, res.text
        assert res.json()["lot"]["id"] == str(lot.id)

    def test_camera_scan_finds_lot_registered_by_usb(self, client, db, lab, tech):
        lot = _add_lot(db, lab, self.USB, lot_number="4123456")
        res = client.post("/api/scan/lookup", headers=_headers(tech), json={"barcode": f"]d2{self.CAMERA}"})
        assert res.json()["lot"]["id"] == str(lot.id)

    def test_vial_with_its_own_serial_number_finds_the_lot(self, client, db, lab, tech):
        lot = _add_lot(db, lab, f"{BD_CD45_LABEL}{GS}21VIAL0001", lot_number="4123456")
        second_vial = f"{BD_CD45_LABEL}{GS}21VIAL0002"
        res = client.post("/api/scan/lookup", headers=_headers(tech), json={"barcode": second_vial})
        assert res.json()["lot"]["id"] == str(lot.id)

    def test_new_lot_of_same_product_is_not_matched(self, client, db, lab, tech):
        _add_lot(db, lab, BD_CD45_LABEL, lot_number="4123456")
        new_lot = f"01{BD_CD45_GTIN}17290630109999999"
        assert client.post("/api/scan/lookup", headers=_headers(tech), json={"barcode": new_lot}).status_code == 404

    def test_same_lot_number_of_another_product_is_not_matched(self, client, db, lab, tech):
        _add_lot(db, lab, BD_CD45_LABEL, lot_number="4123456")
        other_product = f"01{BD_MULTITEST_GTIN}172806301041234567"
        res = client.post("/api/scan/lookup", headers=_headers(tech), json={"barcode": other_product})
        assert res.status_code == 404

    def test_another_labs_lot_is_not_matched(self, client, db, lab, other_lab, tech):
        _add_lot(db, other_lab, self.CAMERA, lot_number="4123456")
        assert client.post("/api/scan/lookup", headers=_headers(tech), json={"barcode": self.USB}).status_code == 404


class TestNoDuplicateRequests:
    """One pending request per barcode per lab, and approval is refused once the barcode is
    already in that lab's inventory.
    """
    def test_second_request_for_same_barcode_is_refused_while_pending(self, client, db, lab, tech):
        _submit_request(client, tech)
        other_tech = _make_user(db, lab, UserRole.TECH)
        res = client.post("/api/lot-requests/", headers=_headers(other_tech), json={
            "barcode": BD_CD45_LABEL, "quantity": 1, "expiration_date": "2028-06-30",
            "proposed_antibody": {"designation": "ruo", "target": "CD45", "fluorochrome": "PerCP"},
        })
        assert res.status_code == 409

    def test_another_labs_pending_request_does_not_block(self, client, db, tech, other_lab):
        _submit_request(client, _make_user(db, other_lab, UserRole.TECH))
        _submit_request(client, tech)

    def test_rejected_request_can_be_resubmitted(self, client, tech, supervisor):
        request_id = _submit_request(client, tech)
        client.patch(f"/api/lot-requests/{request_id}/reject", headers=_headers(supervisor),
                     json={"rejection_note": "Enter clone"})
        _submit_request(client, tech)

    def test_approval_refused_when_barcode_already_in_inventory(self, client, db, lab, tech, supervisor):
        request_id = _submit_request(client, tech)
        _add_lot(db, lab, BD_CD45_LABEL, lot_number="4123456")
        res = client.patch(f"/api/lot-requests/{request_id}/approve", headers=_headers(supervisor))
        assert res.status_code == 409
        assert db.query(Antibody).filter(Antibody.lab_id == lab.id).count() == 1

    def test_another_labs_lot_does_not_block_approval(self, client, db, other_lab, tech, supervisor):
        request_id = _submit_request(client, tech)
        _add_lot(db, other_lab, BD_CD45_LABEL, lot_number="4123456")
        assert client.patch(f"/api/lot-requests/{request_id}/approve", headers=_headers(supervisor)).status_code == 200


class TestApprovalTeachesCommunityCatalog:
    """Approving a request adds its barcode to the community catalog; rejecting it adds nothing."""
    def test_approved_bd_request_teaches_other_labs(self, client, db, tech, supervisor, other_supervisor, no_fda):
        request_id = _submit_request(client, tech)
        client.patch(f"/api/lot-requests/{request_id}/approve", headers=_headers(supervisor))

        entry = db.query(VendorCatalog).one()
        assert (entry.gtin, entry.catalog_number, entry.target, entry.use_count) == (BD_CD45_GTIN, "340665", "CD45", 1)
        body = client.post(
            "/api/scan/enrich", headers=_headers(other_supervisor), json={"barcode": BD_CD45_LABEL},
        ).json()
        assert body["from_shared_catalog"] is True
        no_fda[0].assert_not_awaited()

    def test_approved_sysmex_request_teaches_other_labs(self, client, db, tech, supervisor):
        request_id = _submit_request(client, tech, barcode=SYSMEX_QR)
        client.patch(f"/api/lot-requests/{request_id}/approve", headers=_headers(supervisor))
        entry = db.query(VendorCatalog).one()
        assert (entry.gtin, entry.catalog_number) == (None, "AX750746")

    def test_catalog_number_held_by_another_entry_does_not_block_approval(self, client, db, tech, supervisor):
        db.add(VendorCatalog(catalog_number="340665", vendor="BD", use_count=1, conflict_count=0))
        db.commit()
        request_id = _submit_request(client, tech)
        assert client.patch(f"/api/lot-requests/{request_id}/approve", headers=_headers(supervisor)).status_code == 200
        assert db.query(VendorCatalog).filter(VendorCatalog.gtin == BD_CD45_GTIN).one().catalog_number is None

    def test_rejected_request_teaches_nothing(self, client, db, tech, supervisor):
        request_id = _submit_request(client, tech)
        client.patch(f"/api/lot-requests/{request_id}/reject", headers=_headers(supervisor),
                     json={"rejection_note": "Not ours"})
        assert db.query(VendorCatalog).count() == 0


class TestReviewKeepsTechDetails:
    """Details the tech entered survive a supervisor's edits during review."""
    def test_kit_markers_and_reorder_quantity_survive_supervisor_edits(self, client, db, tech, supervisor):
        res = client.post("/api/lot-requests/", headers=_headers(tech), json={
            "barcode": BD_MULTITEST_LABEL, "quantity": 2, "expiration_date": "2027-12-31",
            "proposed_antibody": {
                "designation": "ivd", "name": "Multitest CD3/CD16+CD56/CD45/CD19", "short_code": "MT4",
                "vendor": "BD", "catalog_number": "340500", "reorder_quantity": 4,
                "components": [
                    {"target": "CD3", "fluorochrome": "FITC", "ordinal": 0},
                    {"target": "CD16+CD56", "fluorochrome": "PE", "ordinal": 1},
                ],
            },
        })
        request_id = res.json()["id"]
        # The review form sends only the fields it shows.
        res = client.patch(f"/api/lot-requests/{request_id}/approve", headers=_headers(supervisor), json={
            "proposed_antibody": {"designation": "ivd", "name": "BD Multitest 4-color", "short_code": "MT4"},
        })
        assert res.status_code == 200, res.text
        antibody = db.query(Antibody).one()
        assert antibody.name == "BD Multitest 4-color"
        assert antibody.reorder_quantity == 4
        markers = db.query(ReagentComponent).filter(ReagentComponent.antibody_id == antibody.id).all()
        assert sorted(m.target for m in markers) == ["CD16+CD56", "CD3"]


class TestUsbScannerDropsSeparator:
    """A USB scanner can drop the GS after a lot printed before its expiry."""

    def test_expiry_is_split_back_out_of_the_lot(self):
        fields = extract_fields(parse_gs1(f"01{BD_CD45_GTIN}10412345617280630"))
        assert fields["lot_number"] == "4123456"
        assert fields["expiration_date"] == date(2028, 6, 30)

    def test_label_with_its_own_expiry_is_left_alone(self):
        # BD prints the expiry first, so a lot ending in "17" + digits is a real lot.
        fields = extract_fields(parse_gs1(f"01{BD_CD45_GTIN}172806301041217280101"))
        assert fields["lot_number"] == "41217280101"
        assert fields["expiration_date"] == date(2028, 6, 30)

    def test_label_with_separator_is_left_alone(self):
        fields = extract_fields(parse_gs1(f"01{BD_CD45_GTIN}10LOT17991231{GS}21SER"))
        assert fields["lot_number"] == "LOT17991231"
        assert fields["expiration_date"] is None

    @pytest.mark.parametrize("lot", ["ABC17991399", "AB17", "1726"])
    def test_tail_that_is_not_a_date_stays_in_the_lot(self, lot):
        fields = extract_fields(parse_gs1(f"01{BD_CD45_GTIN}10{lot}"))
        assert fields["lot_number"] == lot
        assert fields["expiration_date"] is None

    def test_enrich_reads_lot_and_expiry_from_usb_scan(self, client, tech, no_fda):
        body = client.post(
            "/api/scan/enrich", headers=_headers(tech), json={"barcode": f"01{BD_CD45_GTIN}10412345617280630"},
        ).json()
        assert (body["lot_number"], body["expiration_date"]) == ("4123456", "2028-06-30")


class TestApprovalSeesOtherScannerFormats:
    """A lot scanned with a USB scanner and the same lot scanned with a phone camera are
    recognised as one lot.
    """
    def test_request_from_camera_is_refused_when_usb_lot_exists(self, client, db, lab, tech, supervisor):
        camera = f"01{BD_CD45_GTIN}104123456{GS}17280630"
        request_id = _submit_request(client, tech, barcode=camera)
        _add_lot(db, lab, f"01{BD_CD45_GTIN}10412345617280630", lot_number="4123456")
        res = client.patch(f"/api/lot-requests/{request_id}/approve", headers=_headers(supervisor))
        assert res.status_code == 409
        assert "4123456" in res.json()["detail"]

    def test_other_labs_usb_lot_does_not_block(self, client, db, other_lab, tech, supervisor):
        camera = f"01{BD_CD45_GTIN}104123456{GS}17280630"
        request_id = _submit_request(client, tech, barcode=camera)
        _add_lot(db, other_lab, f"01{BD_CD45_GTIN}10412345617280630", lot_number="4123456")
        assert client.patch(f"/api/lot-requests/{request_id}/approve", headers=_headers(supervisor)).status_code == 200


# ── Other IVD suppliers listed in AccessGUDID ─────────────────────────────

from app.services.product_name_parser import parse_hyphenated_product  # noqa: E402


def _gudid(company, catalog, brand, description):
    """A minimal FDA device record, as the AccessGUDID lookup returns it."""
    return {"brand_name": brand, "company_name": company, "catalog_number": catalog, "description": description}


class TestOtherIvdSuppliers:
    """Splitting product names from other IVD suppliers (Beckman, Miltenyi, Agilent Dako,
    BioLegend) into target and fluorochrome.
    """
    @pytest.mark.parametrize("name,target,dye", [
        ("CD45 -Krome Orange", "CD45", "KROME ORANGE"),
        ("CD20-PC5.5", "CD20", "PC5.5"),
        ("CD123-APC -Alexa Fluor 700", "CD123", "APC-ALEXA FLUOR 700"),
        ("CD335(NKp46)-PE", "CD335", "PE"),
        ("Anti-HLA-DR -Krome Orange", "HLA-DR", "KROME ORANGE"),
        ("Anti-TCR Cß1 (TRBC1)-SNv428", "TCR Cß1 (TRBC1)", "SNV428"),
        ("CD4-VioBlue", "CD4", "VIOBLUE"),
        ("Anti-TCRa/b-PE (Clone BW242/412)", "TCRa/b", "PE"),
    ])
    def test_hyphenated_names(self, name, target, dye):
        parsed = parse_hyphenated_product(name)
        assert (parsed.target, parsed.fluorochrome) == (target, dye)

    @pytest.mark.parametrize("name", ["CD19 Freeze-dried", "Beckmancoulter", "", None])
    def test_names_without_a_dye_are_not_split(self, name):
        assert parse_hyphenated_product(name).fluorochrome is None

    def _enrich(self, client, tech, gtin, device):
        """Look up a GS1 barcode with the FDA lookup mocked to return `device`."""
        with patch("app.routers.scan.lookup_gudid", new=AsyncMock(return_value=[device])):
            return client.post(
                "/api/scan/enrich", headers=_headers(tech), json={"barcode": f"01{gtin}17280630101234"},
            ).json()

    def test_beckman_reagent_is_filled_in(self, client, tech):
        body = self._enrich(client, tech, "15099590209070", _gudid(
            "IMMUNOTECH", "A96416", "Beckmancoulter", "CD45 -Krome Orange"))
        assert (body["vendor"], body["catalog_number"]) == ("BECKMAN COULTER", "A96416")
        assert (body["target"], body["fluorochrome"]) == ("CD45", "KROME ORANGE")

    def test_beckman_tandem_keeps_both_dyes(self, client, tech):
        body = self._enrich(client, tech, "15099590000000", _gudid(
            "IMMUNOTECH", "B24028", "Beckmancoulter", "CD123-APC -Alexa Fluor 700"))
        assert body["fluorochrome"] == "APC-ALEXA FLUOR 700"

    def test_miltenyi_reagent_is_filled_in(self, client, tech):
        body = self._enrich(client, tech, "04049934134524", _gudid(
            "Miltenyi Biotec B.V. & Co. KG", "170-081-007", "CD4-VioBlue",
            "The antibody VIT4 is a monoclonal murine IgG2a antibody"))
        assert body["vendor"] == "MILTENYI"
        assert (body["target"], body["fluorochrome"]) == ("CD4", "VIOBLUE")

    def test_agilent_dako_reagent_is_filled_in(self, client, tech):
        body = self._enrich(client, tech, "05700572515845", _gudid(
            "AGILENT TECHNOLOGIES SINGAPORE PTE LTD", "F0861", "Mono Mo A-Hu CD45/FITC",
            "Monoclonal Mouse Anti-Human CD45/FITC Clone T29/33"))
        assert body["vendor"] == "AGILENT"
        assert (body["target"], body["fluorochrome"]) == ("CD45", "FITC")

    def test_biolegend_clinical_reagent_is_filled_in(self, client, tech):
        body = self._enrich(client, tech, "00810034701589", _gudid(
            "BIOLEGEND, INC.", "982316", "FITC anti-human CD45",
            "URL: https://www.biolegend.com/en-us/products/fitc-anti-human-cd45-19889"))
        assert body["vendor"] == "BIOLEGEND"
        assert (body["target"], body["fluorochrome"]) == ("CD45", "FITC")

    def test_bd_names_are_not_run_through_the_hyphen_parser(self, client, tech):
        # The same text gives a different answer from each parser, so this
        # shows BD keeps the general parser's result.
        body = self._enrich(client, tech, BD_CD45_GTIN, {**BD_CD45_GUDID, "description": "CD38-APC -Alexa Fluor 700"})
        assert (body["vendor"], body["fluorochrome"]) == ("BD", "ALEXA FLUOR 700")
