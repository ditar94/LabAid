"""Tests that PDF reports accept lab names, user names and titles outside Latin-1 (accents,
CJK, curly quotes) instead of failing.
"""

from app.services.pdf_renderer import LabAidPDF, render_admin_activity_pdf


def test_header_accepts_non_latin1_lab_and_user_names():
    pdf = render_admin_activity_pdf([], "Labor Müller — 東京", pulled_by="Zoë “Z”")
    assert pdf.startswith(b"%PDF")


def test_header_accepts_non_latin1_title_and_subtitle():
    pdf = LabAidPDF("Usage — CD45", "Lab", subtitle="Antibody: CD45 — FITC")
    pdf.add_page()
    assert bytes(pdf.output()).startswith(b"%PDF")
