"""Search, filter, sort and page the demo lead list for the super admin.

Leads are not lab-scoped: they are prospects who asked for a demo, and only a
super admin may list them. The list grows with every demo request, so the
filtering happens in SQL and the screen fetches one page at a time.
"""

from dataclasses import dataclass

from sqlalchemy import func, or_
from sqlalchemy.orm import Query, Session

from app.models.models import DemoLead

# Requests made by our own release checks rather than prospects. The staging
# smoke suite uses "smoke_test" on every release and manual checks use
# "qa_check", so they would otherwise bury the real leads.
SMOKE_TEST_SOURCE = "smoke_test"
TEST_LEAD_SOURCES = (SMOKE_TEST_SOURCE, "qa_check")

LEAD_SORT_COLUMNS = {
    "created_at": DemoLead.created_at,
    "last_login_at": DemoLead.last_login_at,
    "login_count": DemoLead.login_count,
    "email": func.lower(DemoLead.email),
}


@dataclass
class LeadPage:
    """One page of leads plus the totals the filter chips need."""

    items: list[DemoLead]
    total: int
    status_counts: dict[str, int]
    test_count: int


def _escape_like(term: str) -> str:
    """Escape LIKE wildcards in a search term, so searching for "a_b" or "50%" matches those
    characters literally.
    """
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _is_test_lead():
    """SQL condition for leads created by release checks (smoke tests), which are hidden
    from lead lists and funnel numbers by default.
    """
    return DemoLead.source.in_(TEST_LEAD_SOURCES)


def is_real_lead():
    """SQL condition for leads from prospects, not release checks.

    A lead without a source is real; ``NOT IN`` alone would drop it, since
    comparing NULL yields NULL.
    """
    return or_(DemoLead.source.is_(None), ~_is_test_lead())


def _search(query: Query, q: str | None) -> Query:
    """Filter leads whose email or source contains the search text, ignoring case."""
    term = (q or "").strip()
    if not term:
        return query
    pattern = f"%{_escape_like(term)}%"
    return query.filter(
        or_(
            DemoLead.email.ilike(pattern, escape="\\"),
            DemoLead.source.ilike(pattern, escape="\\"),
        )
    )


def list_leads(
    db: Session,
    *,
    q: str | None = None,
    status: str | None = None,
    include_tests: bool = False,
    sort: str = "created_at",
    direction: str = "desc",
    limit: int = 50,
    offset: int = 0,
) -> LeadPage:
    """Return one page of leads matching the search, status and test filter.

    Status counts ignore the status filter so every chip keeps its number
    while one is selected. ``test_count`` counts the test leads the search
    matches, so the screen can say how many are hidden.
    """
    searched = _search(db.query(DemoLead), q)

    test_count = searched.filter(_is_test_lead()).count()
    visible = searched if include_tests else searched.filter(is_real_lead())

    status_counts = dict(
        visible.with_entities(DemoLead.status, func.count(DemoLead.id))
        .group_by(DemoLead.status)
        .all()
    )

    filtered = visible.filter(DemoLead.status == status) if status else visible
    total = filtered.count()

    column = LEAD_SORT_COLUMNS[sort]
    ordered = column.asc() if direction == "asc" else column.desc()
    # Ties (same login count, never logged in) fall back to newest first so
    # paging is stable.
    items = (
        filtered.order_by(ordered.nulls_last(), DemoLead.created_at.desc(), DemoLead.id)
        .offset(offset)
        .limit(limit)
        .all()
    )
    return LeadPage(items=items, total=total, status_counts=status_counts, test_count=test_count)
