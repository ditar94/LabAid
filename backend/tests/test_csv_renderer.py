import csv
import io

from app.services.csv_renderer import render_admin_activity_csv, _render


def _rows(data: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(data.decode("utf-8"))))


def test_formula_cells_are_neutralized():
    out = _rows(_render(["a"], [["=HYPERLINK(\"http://x\")"], ["+1+1"], ["@SUM(A1)"], ["-2+3"], ["\tcmd"]]))
    assert [r[0] for r in out[1:]] == ["'=HYPERLINK(\"http://x\")", "'+1+1", "'@SUM(A1)", "'-2+3", "'\tcmd"]


def test_plain_text_and_numbers_unchanged():
    out = _rows(_render(["a"], [["CD45 FITC"], ["-5"], ["3.5"], ["2026-01-01"], [""]]))
    assert [r[0] for r in out[1:]] == ["CD45 FITC", "-5", "3.5", "2026-01-01", ""]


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
