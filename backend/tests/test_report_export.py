"""Tests for the combined report PDF: QC documents (PDFs and images) must be appended after
the report with their QC stamp, not silently dropped. pypdf 7 refused the old way of stamping
a page before adding it to the writer, which dropped every attached document.
"""

import io

from PIL import Image
from pypdf import PdfReader, PdfWriter

from app.services.report_export_service import build_combined_pdf


def _blank_pdf(pages: int) -> bytes:
    """A PDF with the given number of empty letter-size pages."""
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(612, 792)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _png() -> bytes:
    """A small RGBA PNG, the mode Pillow must convert before saving as PDF."""
    buf = io.BytesIO()
    Image.new("RGBA", (200, 100), (255, 0, 0, 255)).save(buf, "PNG")
    return buf.getvalue()


def test_qc_pdf_and_image_are_appended_with_stamp_on_first_page():
    meta = {"uploaded_at": "2026-12-01", "lot_number": "LOT-STAMP-1", "period": "Dec 2026"}
    out = build_combined_pdf(
        _blank_pdf(2),
        [
            ("qc.pdf", _blank_pdf(2), "application/pdf", meta),
            ("qc.png", _png(), "image/png", meta),
        ],
    )
    pages = PdfReader(io.BytesIO(out)).pages
    # 2 report pages + 2 QC PDF pages + 1 image page.
    assert len(pages) == 5
    stamped = ["LOT-STAMP-1" in (p.extract_text() or "") for p in pages]
    # Only the first page of each QC document carries the stamp.
    assert stamped == [False, False, True, False, True]
