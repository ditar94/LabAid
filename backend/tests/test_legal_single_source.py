"""The Terms of Use and Privacy Policy must exist in exactly one place each.

The homepage and pricing page once carried their own shortened, hand-pasted copies
that drifted from the full text shown in the app and agreed to at sign-up (Dec 2026).
These tests fail if legal wording, or a hard-coded effective date, shows up in any
other file, and if a public page stops linking to the shared /terms and /privacy pages.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TERMS_SOURCE = ROOT / "frontend/src/components/TermsContent.tsx"
PRIVACY_SOURCE = ROOT / "frontend/src/components/PrivacyContent.tsx"
DATES_SOURCE = ROOT / "frontend/src/utils/legal.ts"

# Section headings and clauses that only the real legal text would contain.
TERMS_FINGERPRINTS = [
    "Acceptance of Terms",
    "Strict PHI Prohibition",
    "indemnify, defend, and hold",
    "Limitation of Liability",
    "Governing Law and Jurisdiction",
]
PRIVACY_FINGERPRINTS = [
    "Information We Collect",
    "Information We Do NOT Collect",
    "HIPAA Disclaimer",
    "Children's Privacy",
    "doesn't follow you",
]

SKIP_DIRS = {".git", "node_modules", "dist", "uploads", ".venv", "venv", "__pycache__", "test-results"}
TEXT_SUFFIXES = {".html", ".tsx", ".ts", ".js", ".jsx", ".py", ".md", ".txt", ".json", ".css"}


def _repo_text_files():
    """Yield every text file in the repository that could hold customer-facing copy."""
    for path in ROOT.rglob("*"):
        if path.suffix not in TEXT_SUFFIXES or not path.is_file():
            continue
        if SKIP_DIRS.intersection(path.relative_to(ROOT).parts):
            continue
        yield path


def _files_containing(phrase, allowed):
    """List repo files other than `allowed` and this test that contain `phrase`."""
    me = Path(__file__).resolve()
    return [
        str(path.relative_to(ROOT))
        for path in _repo_text_files()
        if path.resolve() not in {allowed.resolve(), me}
        and phrase in path.read_text(encoding="utf-8", errors="ignore")
    ]


@pytest.mark.parametrize("phrase", TERMS_FINGERPRINTS)
def test_terms_wording_lives_only_in_terms_content(phrase):
    """A Terms clause anywhere but TermsContent.tsx is a second copy that will drift."""
    assert phrase in TERMS_SOURCE.read_text(), f"fingerprint {phrase!r} no longer in TermsContent.tsx"
    assert _files_containing(phrase, TERMS_SOURCE) == []


@pytest.mark.parametrize("phrase", PRIVACY_FINGERPRINTS)
def test_privacy_wording_lives_only_in_privacy_content(phrase):
    """A Privacy Policy clause anywhere but PrivacyContent.tsx is a second copy that will drift."""
    assert phrase in PRIVACY_SOURCE.read_text(), f"fingerprint {phrase!r} no longer in PrivacyContent.tsx"
    assert _files_containing(phrase, PRIVACY_SOURCE) == []


def test_effective_dates_are_not_hard_coded_outside_legal_ts():
    """Pages and dialogs must read the effective dates from utils/legal.ts, not type them."""
    pattern = re.compile(r"Effective Date:\s*[A-Z][a-z]+ \d")
    offenders = [
        str(path.relative_to(ROOT))
        for path in _repo_text_files()
        if path.resolve() != Path(__file__).resolve()
        and pattern.search(path.read_text(encoding="utf-8", errors="ignore"))
    ]
    assert offenders == []
    assert "TERMS_EFFECTIVE_DATE" in DATES_SOURCE.read_text()
    assert "PRIVACY_EFFECTIVE_DATE" in DATES_SOURCE.read_text()


@pytest.mark.parametrize("page", ["index.html", "pricing.html", "about.html"])
def test_public_pages_link_to_the_shared_legal_pages(page):
    """Marketing pages link to /terms and /privacy, the same pages the app shows."""
    html = (ROOT / "frontend" / page).read_text()
    assert 'href="/terms"' in html
    assert 'href="/privacy"' in html
