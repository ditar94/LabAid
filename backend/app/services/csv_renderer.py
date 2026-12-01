"""CSV rendering for compliance reports. Uses Python stdlib csv + io."""

import csv
import io


# Spreadsheet apps run a cell that starts with one of these as a formula.
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def safe_csv_cell(value):
    """Stop user text such as an antibody name from running as a spreadsheet formula.

    Prefixing a quote makes Excel and Sheets show the text as-is. Numbers are
    left alone, so negative values still read as numbers.
    """
    if not isinstance(value, str) or not value.startswith(_FORMULA_PREFIXES):
        return value
    try:
        float(value)
        return value
    except ValueError:
        return "'" + value


def _render(headers: list[str], rows: list[list[str]]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(headers)
    writer.writerows([safe_csv_cell(v) for v in row] for row in rows)
    return buf.getvalue().encode("utf-8")


def render_lot_activity_csv(data: list[dict], include_antibody: bool = False) -> bytes:
    headers = ["Lot #", "Expiration", "Received", "Received By", "QC Doc",
               "QC Approved", "QC Approved By", "First Opened", "Last Opened"]
    if include_antibody:
        headers.insert(0, "Antibody")
    return _render(
        headers,
        [([row["antibody"]] if include_antibody else []) + [
            row["lot_number"], row["expiration"], row["received"], row["received_by"],
            row["qc_doc"], row["qc_approved"], row["qc_approved_by"],
            row["first_opened"], row["last_opened"],
        ] for row in data],
    )


def render_usage_csv(data: list[dict], include_antibody: bool = False) -> bytes:
    headers = ["Lot #", "Expiration", "Received", "Vials Received",
               "Vials Consumed", "First Opened", "Last Opened",
               "Avg/Wk", "Ab Avg/Wk", "Status"]
    if include_antibody:
        headers.insert(0, "Antibody")
    return _render(
        headers,
        [([row["antibody"]] if include_antibody else []) + [
            row["lot_number"], row["expiration"], row["received"],
            str(row["vials_received"]), str(row["vials_consumed"]),
            row["first_opened"], row["last_opened"],
            row["avg_week"], row["ab_avg_week"], row["status"],
        ] for row in data],
    )


def render_usage_trend_csv(data: list[dict], include_antibody: bool = False) -> bytes:
    headers = ["Month", "Vials Opened", "Lots Active", "Weeks", "Avg/Wk"]
    if include_antibody:
        headers.insert(0, "Antibody")
    return _render(
        headers,
        [([row["antibody"]] if include_antibody else []) + [
            row["month_label"], str(row["vials_opened"]),
            str(row["lots_active"]), row["weeks"], row["avg_week"],
        ] for row in data],
    )


def render_admin_activity_csv(data: list[dict]) -> bytes:
    return _render(
        ["Timestamp", "Action", "Performed By", "Target", "Details"],
        [[
            row["timestamp"], row["action"], row["performed_by"],
            row["target"], row["details"],
        ] for row in data],
    )


def render_audit_trail_csv(data: list[dict]) -> bytes:
    return _render(
        ["Timestamp", "User", "Action", "Entity Type", "Entity", "Note", "Support Action"],
        [[
            row["timestamp"], row["user"], row["action"],
            row["entity_type"], row["entity"], row["note"], row["support"],
        ] for row in data],
    )


def render_cocktail_lot_csv(data: list[dict]) -> bytes:
    return _render(
        ["Recipe", "Lot #", "Prepared", "Expires", "QC Status",
         "QC Approved By", "Renewals", "Tests", "Status", "Created By", "Components"],
        [[
            row["recipe_name"], row["lot_number"], row["preparation_date"],
            row["expiration_date"], row["qc_status"], row["qc_approved_by"],
            str(row["renewal_count"]), str(row.get("test_count", "")),
            row["status"], row["created_by"],
            row["components"],
        ] for row in data],
    )
