"""CSV rendering for compliance reports.

Each ``render_*_csv`` function takes the row dicts built by ``report_service``
and returns UTF-8 CSV bytes with a header row.
"""

import csv
import io


# Spreadsheet apps run a cell as a formula when its first non-blank character
# is one of these, or when it starts with a tab or carriage return.
# The same rule is in frontend/src/pages/AuditPage.tsx (neutralizeFormula);
# keep the two in sync.
_FORMULA_CHARS = ("=", "+", "-", "@")
_CONTROL_PREFIXES = ("\t", "\r")


def safe_csv_cell(value):
    """Stop user text such as an antibody name from running as a spreadsheet formula.

    Prefixing a quote makes Excel and Sheets show the text as-is. Leading
    whitespace (including non-breaking spaces and newlines) is skipped
    before checking, since spreadsheets ignore it too. Numbers are left
    alone, so negative values still read as numbers. Non-strings pass
    through unchanged.
    """
    if not isinstance(value, str):
        return value
    if not (value.startswith(_CONTROL_PREFIXES) or value.lstrip().startswith(_FORMULA_CHARS)):
        return value
    try:
        float(value)
        return value
    except ValueError:
        return "'" + value


def prepend_report_header(
    csv_bytes: bytes, report_title: str, lab_name: str, pulled_by: str, generated_at: str,
) -> bytes:
    """Prepend the same lab / pulled-by / generated rows the PDF header shows."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Report", report_title])
    w.writerow(["Lab", safe_csv_cell(lab_name)])
    w.writerow(["Pulled By", safe_csv_cell(pulled_by)])
    w.writerow(["Generated", generated_at])
    w.writerow([])
    return buf.getvalue().encode("utf-8") + csv_bytes


def _render(headers: list[str], rows: list[list[str]]) -> bytes:
    """Write a header row and data rows as UTF-8 CSV, passing every cell through
    ``safe_csv_cell`` so user text can't run as a formula.
    """
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(headers)
    writer.writerows([safe_csv_cell(v) for v in row] for row in rows)
    return buf.getvalue().encode("utf-8")


def render_lot_activity_csv(data: list[dict], include_antibody: bool = False) -> bytes:
    """Lot activity report as CSV; adds an Antibody column when the report covers several antibodies."""
    headers = ["Lot #", "Expiration", "Received", "Received By", "QC Doc", "QC Status", "QC Note",
               "QC Approved", "QC Approved By", "First Opened", "Last Opened"]
    if include_antibody:
        headers.insert(0, "Antibody")
    return _render(
        headers,
        [([row["antibody"]] if include_antibody else []) + [
            row["lot_number"], row["expiration"], row["received"], row["received_by"],
            row["qc_doc"], row["qc_status"], row["qc_note"], row["qc_approved"], row["qc_approved_by"],
            row["first_opened"], row["last_opened"],
        ] for row in data],
    )


def render_usage_csv(data: list[dict], include_antibody: bool = False) -> bytes:
    """Usage by lot report as CSV, with each lot's and its antibody's average vials used per week."""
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
    """Usage by month report as CSV; adds an Antibody column when the report covers several antibodies."""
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
    """Admin activity report (access and settings changes) as CSV."""
    return _render(
        ["Timestamp", "Action", "Performed By", "Target", "Details"],
        [[
            row["timestamp"], row["action"], row["performed_by"],
            row["target"], row["details"],
        ] for row in data],
    )


def render_audit_trail_csv(data: list[dict]) -> bytes:
    """Audit trail report as CSV, with a column marking actions LabAid support made while
    signed in as the lab.
    """
    return _render(
        ["Timestamp", "User", "Action", "Entity Type", "Entity", "Note", "Support Action"],
        [[
            row["timestamp"], row["user"], row["action"],
            row["entity_type"], row["entity"], row["note"], row["support"],
        ] for row in data],
    )


def render_cocktail_lot_csv(data: list[dict]) -> bytes:
    """Cocktail lot report as CSV, one row per batch with its components listed in one cell."""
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


def render_on_hand_csv(data: list[dict], include_antibody: bool = False) -> bytes:
    """On-hand inventory: one row per lot with vials on hand, with QC status and storage location."""
    headers = ["Lot #", "Expiration", "Days to Expiry", "QC Status", "Status", "Sealed", "Opened", "Location"]
    if include_antibody:
        headers.insert(0, "Antibody")
    return _render(
        headers,
        [([row["antibody"]] if include_antibody else []) + [
            row["lot_number"], row["expiration"], row["days_to_expiry"], row["qc_status"], row["status"],
            row["sealed"], row["opened"], row["location"],
        ] for row in data],
    )


def render_purchasing_list_csv(data: list[dict]) -> bytes:
    """Purchasing list: one row per approved order, in the order given (grouped by vendor)."""
    return _render(
        ["Vendor", "Catalog #", "Item", "Quantity", "Unit Price", "Line Total", "Cost Center", "Requested By", "Notes"],
        [[row["vendor"], row["catalog_number"], row["item"], row["quantity"], row["unit_price"],
          row["line_total"], row["cost_center"], row["requested_by"], row["notes"]] for row in data],
    )


def render_orders_report_csv(data: list[dict]) -> bytes:
    """Orders report: every order with its status, people, dates, PO, lots received and cost."""
    return _render(
        ["Requested", "Item", "Vendor", "Catalog #", "Status", "Quantity", "Received", "Unit Price", "Line Total",
         "Cost Center", "Requested By", "Ordered", "Ordered By", "PO #", "Vendor Order #", "Expected",
         "Delivered", "Days to Deliver", "Lots", "Documents", "Notes"],
        [[row["requested"], row["item"], row["vendor"], row["catalog_number"], row["status"], row["quantity"],
          row["quantity_received"], row["unit_price"], row["line_total"], row["cost_center"], row["requested_by"],
          row["ordered"], row["ordered_by"], row["po_number"], row["vendor_order_number"], row["expected"],
          row["received"], row["lead_days"], row["lots"], row["documents"], row["notes"]] for row in data],
    )


def render_order_history_csv(data: list[dict]) -> bytes:
    """Order history: one row per order with pricing, PO number and days from order to delivery."""
    return _render(
        ["Requested", "Item", "Vendor", "Catalog #", "Quantity", "Received", "Unit Price", "Line Total",
         "Cost Center", "Status", "Requested By", "Ordered", "PO #", "Delivered", "Days to Deliver"],
        [[row["requested"], row["item"], row["vendor"], row["catalog_number"], row["quantity"],
          row["quantity_received"], row["unit_price"], row["line_total"], row["cost_center"], row["status"],
          row["requested_by"], row["ordered"], row["po_number"], row["received"], row["lead_days"]] for row in data],
    )


def render_spend_report_csv(summary: dict, lines: list[dict]) -> bytes:
    """Spend report: the total, then spend by month, vendor and category, then every order it counts.

    Each section starts with a title row and a header row, and a blank row
    separates sections, so the file reads top to bottom in a spreadsheet.
    """
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Total Spend", summary["total"]])
    w.writerow(["Orders Placed", summary["orders"]])
    w.writerow(["Orders Without a Price", summary["unpriced"]])
    for title, label, key in (
        ("By Month", "Month", "by_month"),
        ("By Vendor", "Vendor", "by_vendor"),
        ("By Category", "Category", "by_category"),
    ):
        w.writerow([])
        w.writerow([title])
        w.writerow([label, "Spend", "Orders", "Without a Price"])
        w.writerows([safe_csv_cell(g["name"]), g["total"], g["orders"], g["unpriced"]] for g in summary[key])
    w.writerow([])
    w.writerow(["Orders"])
    w.writerow(["Ordered", "Month", "Item", "Vendor", "Category", "Catalog #", "Quantity", "Unit Price", "Total",
                "PO #", "Cost Center"])
    w.writerows(
        [safe_csv_cell(v) for v in (
            r["ordered"], r["month"], r["item"], r["vendor"], r["category"], r["catalog_number"], r["quantity"],
            r["unit_price"], r["total"], r["po_number"], r["cost_center"],
        )]
        for r in lines
    )
    return buf.getvalue().encode("utf-8")
