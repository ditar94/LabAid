"""Tests for the super admin demo lead list: search, status filter, test leads, sorting and paging."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.models.models import DemoLead

BASE = datetime(2026, 11, 1, tzinfo=timezone.utc)


def _lead(db, email, status="completed", source=None, days=0, logins=0, last_login_days=None):
    """Add a demo lead with the given status, source, sign-up day and login history."""
    lead = DemoLead(
        id=uuid.uuid4(), email=email, status=status, source=source,
        created_at=BASE + timedelta(days=days), login_count=logins,
        last_login_at=BASE + timedelta(days=last_login_days) if last_login_days is not None else None,
    )
    db.add(lead)
    return lead


@pytest.fixture()
def headers(super_token):
    """The super admin's auth headers."""
    return {"Authorization": f"Bearer {super_token}"}


@pytest.fixture()
def leads(db):
    """A spread of leads with different statuses, sources, sign-up days and logins, for
    filtering and sorting.
    """
    _lead(db, "ana@bigpharma.com", "waitlisted", source="homepage", days=1, logins=0)
    _lead(db, "ben@university.edu", "completed", source="pricing", days=2, logins=5, last_login_days=3)
    _lead(db, "cara@university.edu", "completed", source="homepage", days=3, logins=2, last_login_days=9)
    _lead(db, "dan@biotech.io", "rerequested", source="linkedin", days=4, logins=1, last_login_days=5)
    _lead(db, "smoke+1@labaid.io", "completed", source="smoke_test", days=5)
    _lead(db, "qa@labaid.io", "completed", source="qa_check", days=6)
    db.commit()


def _get(client, headers, **params):
    """List demo leads through the API with the given filters and return the body."""
    res = client.get("/api/demo/leads", params=params, headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


def _emails(body):
    """The emails in a page of leads, in the order returned."""
    return [lead["email"] for lead in body["items"]]


def test_hides_test_leads_by_default_and_counts_them(client, headers, leads):
    body = _get(client, headers)

    assert _emails(body) == [
        "dan@biotech.io", "cara@university.edu", "ben@university.edu", "ana@bigpharma.com",
    ]
    assert body["total"] == 4
    assert body["test_count"] == 2
    assert body["status_counts"] == {"waitlisted": 1, "completed": 2, "rerequested": 1}


def test_include_tests_shows_them(client, headers, leads):
    body = _get(client, headers, include_tests=True)

    assert body["total"] == 6
    assert body["status_counts"]["completed"] == 4


def test_search_matches_email_and_source(client, headers, leads):
    assert _emails(_get(client, headers, q="UNIVERSITY")) == ["cara@university.edu", "ben@university.edu"]
    assert _emails(_get(client, headers, q="linkedin")) == ["dan@biotech.io"]


def test_search_treats_wildcards_literally(client, headers, leads):
    assert _get(client, headers, q="%")["total"] == 0
    assert _get(client, headers, q="_")["total"] == 0


def test_status_filter_keeps_every_chip_count(client, headers, leads):
    body = _get(client, headers, status="completed")

    assert _emails(body) == ["cara@university.edu", "ben@university.edu"]
    assert body["total"] == 2
    assert body["status_counts"] == {"waitlisted": 1, "completed": 2, "rerequested": 1}


def test_sort_by_logins_and_last_login(client, headers, leads):
    assert _emails(_get(client, headers, sort="login_count", direction="desc"))[:3] == [
        "ben@university.edu", "cara@university.edu", "dan@biotech.io",
    ]
    # Leads who never logged in go last in both directions.
    assert _emails(_get(client, headers, sort="last_login_at", direction="asc")) == [
        "ben@university.edu", "dan@biotech.io", "cara@university.edu", "ana@bigpharma.com",
    ]
    assert _emails(_get(client, headers, sort="email", direction="asc"))[0] == "ana@bigpharma.com"


def test_pages_do_not_overlap_and_older_leads_stay_reachable(client, headers, db):
    """The old endpoint stopped at 200 leads; every lead must be reachable now."""
    for i in range(230):
        _lead(db, f"lead{i:03d}@lab.org", days=i)
    db.commit()

    first = _get(client, headers, limit=200, offset=0)
    rest = _get(client, headers, limit=200, offset=200)

    assert first["total"] == 230
    assert len(first["items"]) == 200 and len(rest["items"]) == 30
    assert set(_emails(first)).isdisjoint(_emails(rest))
    assert _emails(rest)[-1] == "lead000@lab.org"


@pytest.mark.parametrize("params", [
    {"sort": "hashed_password"},
    {"direction": "sideways"},
    {"limit": 0},
    {"limit": 500},
    {"offset": -1},
])
def test_rejects_bad_params(client, headers, params):
    assert client.get("/api/demo/leads", params=params, headers=headers).status_code == 422


def test_lab_admin_cannot_list_leads(client, auth_headers, leads):
    assert client.get("/api/demo/leads", headers=auth_headers).status_code == 403


def test_conversion_funnel_leaves_out_test_leads(client, headers, db):
    """Release-check leads would drag the demo conversion rates down."""
    _lead(db, "real@university.edu", source="homepage")
    _lead(db, "nosource@university.edu", source=None)
    _lead(db, "smoke+2@labaid.io", source="smoke_test")
    _lead(db, "qa2@labaid.io", source="qa_check")
    db.commit()
    res = client.get("/api/admin/conversion-funnel", headers=headers)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["total_demos"] == 2
    assert sorted(row["email"] for row in body["rows"]) == ["nosource@university.edu", "real@university.edu"]
