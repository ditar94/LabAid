"""Tests that CSV exports neutralize spreadsheet formulas in any text a user typed (formula
injection), and leave plain values alone.
"""

import csv
import io
import uuid

import pytest

from app.core.security import create_access_token, hash_password
from app.models.models import Lab, User, UserRole
from app.services.csv_renderer import _render, render_admin_activity_csv, safe_csv_cell


def _rows(data: bytes) -> list[list[str]]:
    """Parse CSV bytes into rows."""
    return list(csv.reader(io.StringIO(data.decode("utf-8"), newline="")))


@pytest.mark.parametrize("value", [
    '=HYPERLINK("http://x")', "+1+1", "@SUM(A1)", "-2+3", "\tcmd", "\rcmd",
    " =1+1", "\xa0=1+1", "\n=1+1", "  @x",
])
def test_formula_values_are_neutralized(value):
    assert safe_csv_cell(value) == "'" + value


@pytest.mark.parametrize("value", ["CD45 FITC", "-5", "3.5", " -5", "2026-01-01", "", "a=b"])
def test_plain_text_and_numbers_unchanged(value):
    assert safe_csv_cell(value) == value


@pytest.mark.parametrize("value", [None, 3, -2, 1.5, True])
def test_non_strings_pass_through(value):
    assert safe_csv_cell(value) is value


def test_embedded_carriage_return_stays_in_one_cell():
    out = _rows(_render(["a", "b"], [["ok\r=cmd|' /C calc'!A0", "x"]]))
    assert len(out) == 2
    assert out[1] == ["ok\r=cmd|' /C calc'!A0", "x"]


def test_report_renderer_neutralizes_user_text():
    out = _rows(render_admin_activity_csv([{
        "timestamp": "2026-12-01 10:00",
        "action": "user.created",
        "performed_by": "=cmd|' /C calc'!A0",
        "target": "Dana",
        "details": "",
    }]))
    assert out[1][2] == "'=cmd|' /C calc'!A0"
    assert out[1][0] == "2026-12-01 10:00"


def test_report_endpoint_neutralizes_lab_and_user_names(client, db):
    lab = Lab(id=uuid.uuid4(), name="=HYPERLINK(\"http://x\")", is_active=True, settings={})
    user = User(
        id=uuid.uuid4(), lab_id=lab.id, email="csv@test.com",
        hashed_password=hash_password("password123"), full_name="@SUM(A1)",
        role=UserRole.LAB_ADMIN, is_active=True, must_change_password=False,
    )
    db.add_all([lab, user])
    db.commit()
    token = create_access_token({"sub": str(user.id), "lab_id": str(lab.id), "role": user.role.value})

    res = client.get("/api/reports/lot-activity/csv", headers={"Authorization": f"Bearer {token}"})

    assert res.status_code == 200, res.text
    rows = _rows(res.content)
    assert rows[1] == ["Lab", "'=HYPERLINK(\"http://x\")"]
    assert rows[2] == ["Pulled By", "'@SUM(A1)"]
