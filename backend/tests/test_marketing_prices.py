"""Prices and Enterprise features on the static marketing pages must match the app.

index.html and pricing.html are plain HTML, so they can't import
frontend/src/utils/pricing.ts and carry typed-out copies of each price. These
tests fail when a price changes in one place but not the other, the same
drift that let the homepage's legal text fall behind the app's (Dec 2026).
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PRICING_TS = ROOT / "frontend/src/utils/pricing.ts"
MARKETING_PAGES = ["index.html", "pricing.html", "about.html"]


def _app_prices():
    """Read the dollar constants from pricing.ts, keyed by name."""
    source = PRICING_TS.read_text()
    return {name: float(value) for name, value in re.findall(r"export const (\w+) = ([\d.]+);", source)}


def _allowed_amounts():
    """Every dollar figure a marketing page may show: the list prices, yearly prices
    per month, and the yearly saving, all derived from pricing.ts."""
    prices = _app_prices()
    allowed = {v for k, v in prices.items() if k != "MAX_SITES"}
    allowed |= {v / 12 for k, v in prices.items() if k.endswith("_YEARLY")}
    allowed.add(prices["STANDARD_MONTHLY"] * 12 - prices["STANDARD_YEARLY"])
    return allowed


def _amounts_on(page):
    """Dollar amounts on a marketing page: visible "$2,400" text and JSON-LD "price" values."""
    html = (ROOT / "frontend" / page).read_text()
    visible = [m.replace(",", "") for m in re.findall(r"\$(\d[\d,]*(?:\.\d+)?)", html)]
    structured = re.findall(r'"price":\s*"([\d.]+)"', html)
    return {float(a) for a in visible + structured}


def test_marketing_pages_show_only_current_app_prices():
    """A price on a marketing page that pricing.ts doesn't produce is a stale copy."""
    allowed = _allowed_amounts()
    stale = {page: sorted(_amounts_on(page) - allowed) for page in MARKETING_PAGES}
    assert stale == {page: [] for page in MARKETING_PAGES}


def test_pricing_page_lists_every_plan_price():
    """The pricing page shows each plan's list price from pricing.ts."""
    prices = _app_prices()
    shown = _amounts_on("pricing.html")
    for name in ("STANDARD_YEARLY", "STANDARD_MONTHLY", "ENTERPRISE_YEARLY"):
        assert prices[name] in shown, f"pricing.html doesn't show {name}"


def test_pricing_page_lists_every_enterprise_feature():
    """The pricing page's Enterprise card shows the same features as checkout and billing."""
    block = PRICING_TS.read_text().split("ENTERPRISE_FEATURES = [", 1)[1].split("];", 1)[0]
    features = re.findall(r'"([^"]+)"', block)
    html = " ".join((ROOT / "frontend/pricing.html").read_text().split())
    assert features, "ENTERPRISE_FEATURES not found in pricing.ts"
    assert [f for f in features if f not in html] == []
