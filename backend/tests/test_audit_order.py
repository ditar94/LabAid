"""The audit log lists rows in a stable order, even when they share a timestamp."""

import uuid

import pytest
from datetime import datetime, timezone

from app.models.models import AuditLog


@pytest.mark.parametrize("insert_order", ["ascending", "descending"])
def test_rows_with_one_timestamp_page_in_a_stable_order(client, db, lab, admin_user, auth_headers, insert_order):
    """Rows written in one transaction share created_at; paging must neither
    repeat nor skip them, so ties are broken by id (newest id first)."""
    stamp = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    # Inserted in both id orders: without the tiebreak the database returns
    # ties in insertion or index order, so one of the two cases fails.
    ids = sorted(uuid.uuid4() for _ in range(5))
    for row_id in (ids if insert_order == "ascending" else reversed(ids)):
        db.add(AuditLog(id=row_id, lab_id=lab.id, user_id=admin_user.id, action="vial.opened",
                        entity_type="vial", entity_id=uuid.uuid4(), created_at=stamp))
    db.commit()

    listed = []
    for offset in (0, 2, 4):
        res = client.get("/api/audit/", params={"limit": 2, "offset": offset, "action": "vial.opened"},
                         headers=auth_headers)
        assert res.status_code == 200
        listed += [row["id"] for row in res.json()]

    assert listed == [str(i) for i in reversed(ids)]
