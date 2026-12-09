"""Every endpoint's role policy, pinned in one table.

ROLE_POLICY lists every API route and the roles it lets in. The tests check
three things against it:

* the roles each route declares with ``require_role`` match the table, so
  loosening or tightening a rule fails here until the table (and so the
  reviewer) agrees;
* every role outside a route's policy really gets 403 from a live request,
  so a guard that is declared but not wired in still fails;
* no route is missing from the table, so a new endpoint can't ship without
  someone deciding who may call it.

``SIGNED_IN`` routes accept any signed-in user and do their own checks in
the handler (lab scoping, inline super admin checks); those are covered by
test_user_admin_roles.py, test_tenant_isolation.py and the feature tests.
"""

import uuid

import pytest
from fastapi.routing import APIRoute

from app.core.security import create_access_token, hash_password
from app.main import app
from app.middleware.auth import get_current_user
from app.models.models import User, UserRole

SUPER = UserRole.SUPER_ADMIN
ADMIN = UserRole.LAB_ADMIN
SUPERVISOR = UserRole.SUPERVISOR
TECH = UserRole.TECH
READ_ONLY = UserRole.READ_ONLY

PUBLIC = "public"
SIGNED_IN = "signed_in"
SUPER_ADMIN_ONLY = frozenset({SUPER})
LAB_ADMIN_ONLY = frozenset({ADMIN})
ADMINS = frozenset({SUPER, ADMIN})
SUPERVISORS = ADMINS | {SUPERVISOR}
# Everyone who handles stock at the bench: receive, open, count, request.
STAFF = SUPERVISORS | {TECH}
# Read-only users may read and export reports and count sheets.
EVERY_ROLE = STAFF | {READ_ONLY}

ROLE_POLICY = {
    # auth
    ("POST", "/api/auth/login"): PUBLIC,
    ("POST", "/api/auth/forgot-password"): PUBLIC,
    ("POST", "/api/auth/logout"): PUBLIC,
    ("GET", "/api/auth/me"): SIGNED_IN,
    ("POST", "/api/auth/setup"): PUBLIC,
    ("POST", "/api/auth/users"): ADMINS,
    ("GET", "/api/auth/users"): SUPERVISORS,
    ("POST", "/api/auth/users/{user_id}/reset-password"): ADMINS,
    ("POST", "/api/auth/accept-invite"): PUBLIC,
    ("POST", "/api/auth/signup"): PUBLIC,
    ("PATCH", "/api/auth/users/{user_id}/role"): ADMINS,
    ("PATCH", "/api/auth/users/{user_id}"): ADMINS,
    ("POST", "/api/auth/change-password"): SIGNED_IN,
    ("POST", "/api/auth/impersonate"): SUPER_ADMIN_ONLY,
    ("POST", "/api/auth/end-impersonate"): SUPER_ADMIN_ONLY,
    ("GET", "/api/auth/my-labs"): SIGNED_IN,
    ("POST", "/api/auth/switch-lab"): SIGNED_IN,
    # auth_providers
    ("GET", "/api/auth/providers/{lab_id}"): ADMINS,
    ("POST", "/api/auth/providers/"): ADMINS,
    ("PATCH", "/api/auth/providers/{provider_id}"): ADMINS,
    ("POST", "/api/auth/discover"): PUBLIC,
    # bootstrap
    ("GET", "/api/bootstrap"): SIGNED_IN,
    # labs
    ("POST", "/api/labs/"): SIGNED_IN,
    ("GET", "/api/labs/"): SIGNED_IN,
    ("GET", "/api/labs/my-settings"): SIGNED_IN,
    ("GET", "/api/labs/data-export"): ADMINS,
    ("PATCH", "/api/labs/{lab_id}/settings"): ADMINS,
    ("PATCH", "/api/labs/{lab_id}/name"): ADMINS,
    ("PATCH", "/api/labs/{lab_id}/suspend"): SUPER_ADMIN_ONLY,
    ("PATCH", "/api/labs/{lab_id}/billing"): SUPER_ADMIN_ONLY,
    ("PATCH", "/api/labs/{lab_id}/trial"): SUPER_ADMIN_ONLY,
    ("GET", "/api/organizations/"): SUPER_ADMIN_ONLY,
    ("POST", "/api/organizations/"): SUPER_ADMIN_ONLY,
    ("PUT", "/api/organizations/labs/{lab_id}"): SUPER_ADMIN_ONLY,
    ("GET", "/api/organizations/overview"): SIGNED_IN,
    ("POST", "/api/organizations/sites"): LAB_ADMIN_ONLY,
    ("POST", "/api/labs/billing/checkout"): ADMINS,
    ("POST", "/api/labs/billing/portal"): ADMINS,
    ("GET", "/api/labs/billing/status"): SIGNED_IN,
    ("GET", "/api/labs/billing/customer-info"): ADMINS,
    ("POST", "/api/labs/{lab_id}/stripe-customer"): SUPER_ADMIN_ONLY,
    ("POST", "/api/labs/billing/invoice"): ADMINS,
    ("PATCH", "/api/labs/billing/payment-method"): ADMINS,
    ("POST", "/api/labs/billing/switch-to-annual"): ADMINS,
    ("POST", "/api/labs/billing/upgrade/preview"): ADMINS,
    ("POST", "/api/labs/billing/upgrade/confirm"): ADMINS,
    ("POST", "/api/labs/{lab_id}/upgrade"): SUPER_ADMIN_ONLY,
    ("POST", "/api/labs/{lab_id}/admin-subscribe"): SUPER_ADMIN_ONLY,
    ("POST", "/api/labs/{lab_id}/clear-invoice-block"): SUPER_ADMIN_ONLY,
    ("GET", "/api/labs/{lab_id}/billing-support"): SUPER_ADMIN_ONLY,
    ("POST", "/api/labs/{lab_id}/billing-support/mark-paid"): SUPER_ADMIN_ONLY,
    ("POST", "/api/labs/{lab_id}/billing-support/move-renewal"): SUPER_ADMIN_ONLY,
    ("POST", "/api/labs/{lab_id}/billing-support/resume"): SUPER_ADMIN_ONLY,
    ("POST", "/api/labs/{lab_id}/billing-support/cancel"): SUPER_ADMIN_ONLY,
    ("POST", "/api/labs/{lab_id}/billing-support/credit"): SUPER_ADMIN_ONLY,
    ("POST", "/api/labs/{lab_id}/billing-support/refund"): SUPER_ADMIN_ONLY,
    ("POST", "/api/labs/{lab_id}/request-deletion"): SUPER_ADMIN_ONLY,
    ("POST", "/api/labs/confirm-deletion"): LAB_ADMIN_ONLY,
    ("DELETE", "/api/labs/{lab_id}"): SUPER_ADMIN_ONLY,
    # antibodies
    ("GET", "/api/antibodies/"): SIGNED_IN,
    ("POST", "/api/antibodies/"): SUPERVISORS,
    ("GET", "/api/antibodies/search"): SIGNED_IN,
    ("PATCH", "/api/antibodies/{antibody_id}"): SUPERVISORS,
    ("GET", "/api/antibodies/low-stock"): SIGNED_IN,
    ("PATCH", "/api/antibodies/{antibody_id}/archive"): SUPERVISORS,
    ("GET", "/api/antibodies/vendor/suggest"): SIGNED_IN,
    ("GET", "/api/antibodies/{antibody_id}"): SIGNED_IN,
    # lots
    ("GET", "/api/lots/"): SIGNED_IN,
    ("POST", "/api/lots/"): STAFF,
    ("PATCH", "/api/lots/{lot_id}"): STAFF,
    ("PATCH", "/api/lots/{lot_id}/qc"): SUPERVISORS,
    ("POST", "/api/lots/{lot_id}/deplete-all"): STAFF,
    ("POST", "/api/lots/{lot_id}/deplete-all-lot"): SUPERVISORS,
    ("PATCH", "/api/lots/{lot_id}/archive"): SUPERVISORS,
    ("GET", "/api/lots/{lot_id}"): SIGNED_IN,
    # stock_count
    ("GET", "/api/stock-count/sheet"): EVERY_ROLE,
    ("GET", "/api/stock-count/sheet.pdf"): EVERY_ROLE,
    ("POST", "/api/stock-count/"): STAFF,
    # vials
    ("GET", "/api/vials/"): SIGNED_IN,
    ("POST", "/api/vials/receive"): STAFF,
    ("POST", "/api/vials/{vial_id}/open"): STAFF,
    ("POST", "/api/vials/{vial_id}/deplete"): STAFF,
    ("POST", "/api/vials/bulk-open"): STAFF,
    ("POST", "/api/vials/bulk-deplete"): STAFF,
    ("POST", "/api/vials/{vial_id}/return-to-storage"): STAFF,
    ("POST", "/api/vials/{vial_id}/correct/revert-open"): SUPERVISORS,
    ("POST", "/api/vials/{vial_id}/correct/revert-deplete"): SUPERVISORS,
    ("POST", "/api/vials/move"): STAFF,
    # storage
    ("GET", "/api/storage/units"): SIGNED_IN,
    ("POST", "/api/storage/units"): SUPERVISORS,
    ("GET", "/api/storage/units/{unit_id}/grid"): SIGNED_IN,
    ("GET", "/api/storage/units/{unit_id}/next-empty"): SIGNED_IN,
    ("GET", "/api/storage/units/{unit_id}/available-slots"): SIGNED_IN,
    ("POST", "/api/storage/units/{unit_id}/stock"): STAFF,
    ("GET", "/api/storage/temp-storage/summary"): SIGNED_IN,
    ("DELETE", "/api/storage/units/{unit_id}"): ADMINS,
    # scan
    ("POST", "/api/scan/lookup"): STAFF,
    ("POST", "/api/scan/enrich"): STAFF,
    # audit
    ("GET", "/api/audit/"): SIGNED_IN,
    ("GET", "/api/audit/range"): SIGNED_IN,
    # documents
    ("POST", "/api/documents/lots/{lot_id}"): SUPERVISORS,
    ("GET", "/api/documents/lots/{lot_id}"): SIGNED_IN,
    ("GET", "/api/documents/{document_id}"): SIGNED_IN,
    ("PATCH", "/api/documents/{document_id}"): SUPERVISORS,
    ("DELETE", "/api/documents/{document_id}"): SUPERVISORS,
    ("POST", "/api/documents/{document_id}/restore"): ADMINS,
    # fluorochromes
    ("GET", "/api/fluorochromes/"): SIGNED_IN,
    ("POST", "/api/fluorochromes/"): SUPERVISORS,
    ("PATCH", "/api/fluorochromes/{fluorochrome_id}"): SUPERVISORS,
    ("DELETE", "/api/fluorochromes/{fluorochrome_id}"): SUPERVISORS,
    # tickets
    ("POST", "/api/tickets/"): SUPERVISORS,
    ("GET", "/api/tickets/"): SUPERVISORS,
    ("GET", "/api/tickets/{ticket_id}"): SUPERVISORS,
    ("POST", "/api/tickets/{ticket_id}/replies"): SUPERVISORS,
    ("PATCH", "/api/tickets/{ticket_id}/status"): SUPERVISORS,
    # search
    ("GET", "/api/search/global"): SUPER_ADMIN_ONLY,
    # lot_requests
    ("GET", "/api/lot-requests/"): SIGNED_IN,
    ("GET", "/api/lot-requests/pending-count"): SUPERVISORS,
    ("POST", "/api/lot-requests/"): STAFF,
    ("PATCH", "/api/lot-requests/{request_id}/approve"): SUPERVISORS,
    ("PATCH", "/api/lot-requests/{request_id}/reject"): SUPERVISORS,
    # orders
    ("GET", "/api/orders/"): SIGNED_IN,
    ("GET", "/api/orders/pending-count"): SUPERVISORS,
    ("GET", "/api/orders/purchasing-list.csv"): SUPERVISORS,
    ("GET", "/api/orders/history.csv"): SUPERVISORS,
    ("POST", "/api/orders/"): STAFF,
    ("PATCH", "/api/orders/{order_id}"): STAFF,
    ("POST", "/api/orders/{order_id}/approve"): SUPERVISORS,
    ("POST", "/api/orders/{order_id}/reject"): SUPERVISORS,
    ("POST", "/api/orders/{order_id}/order"): STAFF,
    ("POST", "/api/orders/{order_id}/backorder"): SUPERVISORS,
    ("POST", "/api/orders/{order_id}/cancel"): STAFF,
    ("POST", "/api/orders/{order_id}/receive"): STAFF,
    ("POST", "/api/orders/{order_id}/deliveries"): STAFF,
    ("DELETE", "/api/orders/{order_id}/receipts/{receipt_id}"): STAFF,
    # supplies
    ("GET", "/api/supplies/"): SIGNED_IN,
    ("GET", "/api/supplies/count-sheet.pdf"): SIGNED_IN,
    ("GET", "/api/supplies/export.csv"): SUPERVISORS,
    ("POST", "/api/supplies/import"): SUPERVISORS,
    ("POST", "/api/supplies/count"): STAFF,
    ("POST", "/api/supplies/"): SUPERVISORS,
    ("GET", "/api/supplies/{supply_id}"): SIGNED_IN,
    ("GET", "/api/supplies/{supply_id}/movements"): SIGNED_IN,
    ("PATCH", "/api/supplies/{supply_id}"): SUPERVISORS,
    ("POST", "/api/supplies/{supply_id}/archive"): SUPERVISORS,
    ("POST", "/api/supplies/{supply_id}/restore"): SUPERVISORS,
    ("POST", "/api/supplies/{supply_id}/receive"): STAFF,
    ("POST", "/api/supplies/{supply_id}/use"): STAFF,
    ("POST", "/api/supplies/{supply_id}/discard"): STAFF,
    # reports
    ("GET", "/api/reports/lot-activity/range"): EVERY_ROLE,
    ("GET", "/api/reports/lot-activity/preview"): EVERY_ROLE,
    ("GET", "/api/reports/lot-activity/csv"): EVERY_ROLE,
    ("GET", "/api/reports/lot-activity/pdf"): EVERY_ROLE,
    ("GET", "/api/reports/usage/range"): EVERY_ROLE,
    ("GET", "/api/reports/usage/preview"): EVERY_ROLE,
    ("GET", "/api/reports/usage/csv"): EVERY_ROLE,
    ("GET", "/api/reports/usage/pdf"): EVERY_ROLE,
    ("GET", "/api/reports/usage-trend/range"): EVERY_ROLE,
    ("GET", "/api/reports/usage-trend/preview"): EVERY_ROLE,
    ("GET", "/api/reports/usage-trend/csv"): EVERY_ROLE,
    ("GET", "/api/reports/usage-trend/pdf"): EVERY_ROLE,
    ("GET", "/api/reports/admin-activity/range"): ADMINS,
    ("GET", "/api/reports/admin-activity/preview"): ADMINS,
    ("GET", "/api/reports/admin-activity/csv"): ADMINS,
    ("GET", "/api/reports/admin-activity/pdf"): ADMINS,
    ("GET", "/api/reports/cocktail-lots/range"): EVERY_ROLE,
    ("GET", "/api/reports/cocktail-lots/preview"): EVERY_ROLE,
    ("GET", "/api/reports/cocktail-lots/csv"): EVERY_ROLE,
    ("GET", "/api/reports/cocktail-lots/pdf"): EVERY_ROLE,
    ("GET", "/api/reports/audit-trail/preview"): EVERY_ROLE,
    ("GET", "/api/reports/audit-trail/csv"): EVERY_ROLE,
    ("GET", "/api/reports/audit-trail/pdf"): EVERY_ROLE,
    ("GET", "/api/reports/on-hand/preview"): EVERY_ROLE,
    ("GET", "/api/reports/on-hand/csv"): EVERY_ROLE,
    ("GET", "/api/reports/on-hand/pdf"): EVERY_ROLE,
    ("GET", "/api/reports/orders/preview"): EVERY_ROLE,
    ("GET", "/api/reports/orders/csv"): EVERY_ROLE,
    ("GET", "/api/reports/orders/pdf"): EVERY_ROLE,
    ("GET", "/api/reports/spend/preview"): SUPERVISORS,
    ("GET", "/api/reports/spend/csv"): SUPERVISORS,
    ("GET", "/api/reports/spend/pdf"): SUPERVISORS,
    ("GET", "/api/reports/lot-activity/export"): EVERY_ROLE,
    ("GET", "/api/reports/usage/export"): EVERY_ROLE,
    ("GET", "/api/reports/cocktail-lots/export"): EVERY_ROLE,
    # cocktails
    ("GET", "/api/cocktails/recipes"): SIGNED_IN,
    ("POST", "/api/cocktails/recipes"): SUPERVISORS,
    ("PATCH", "/api/cocktails/recipes/{recipe_id}"): SUPERVISORS,
    ("GET", "/api/cocktails/recipes/{recipe_id}"): SIGNED_IN,
    ("GET", "/api/cocktails/lots"): SIGNED_IN,
    ("POST", "/api/cocktails/lots"): STAFF,
    ("GET", "/api/cocktails/lots/{lot_id}"): SIGNED_IN,
    ("PATCH", "/api/cocktails/lots/{lot_id}/qc"): SUPERVISORS,
    ("POST", "/api/cocktails/lots/{lot_id}/renew"): SUPERVISORS,
    ("POST", "/api/cocktails/lots/{lot_id}/deplete"): STAFF,
    ("PATCH", "/api/cocktails/lots/{lot_id}/archive"): SUPERVISORS,
    ("POST", "/api/cocktails/lots/{lot_id}/store"): STAFF,
    ("POST", "/api/cocktails/lots/{lot_id}/unstore"): STAFF,
    # cocktail_documents
    ("POST", "/api/cocktail-documents/lots/{cocktail_lot_id}"): SUPERVISORS,
    ("GET", "/api/cocktail-documents/lots/{cocktail_lot_id}"): SIGNED_IN,
    ("GET", "/api/cocktail-documents/{document_id}"): SIGNED_IN,
    ("PATCH", "/api/cocktail-documents/{document_id}"): SUPERVISORS,
    ("DELETE", "/api/cocktail-documents/{document_id}"): SUPERVISORS,
    ("POST", "/api/cocktail-documents/{document_id}/restore"): ADMINS,
    # order_documents
    ("GET", "/api/orders/{order_id}/documents"): SIGNED_IN,
    ("POST", "/api/orders/{order_id}/documents"): STAFF,
    ("GET", "/api/orders/documents/{document_id}"): SIGNED_IN,
    ("DELETE", "/api/orders/documents/{document_id}"): STAFF,
    # sso
    ("GET", "/api/auth/sso/{provider_type}/authorize"): PUBLIC,
    ("GET", "/api/auth/sso/callback"): PUBLIC,
    # admin
    ("GET", "/api/admin/integrity"): SUPER_ADMIN_ONLY,
    ("POST", "/api/admin/purge-deleted-documents"): SUPER_ADMIN_ONLY,
    ("GET", "/api/admin/dashboard"): SUPER_ADMIN_ONLY,
    ("POST", "/api/admin/backfill-period-end"): SUPER_ADMIN_ONLY,
    ("GET", "/api/admin/conversion-funnel"): SUPER_ADMIN_ONLY,
    ("POST", "/api/admin/backfill-trial-subscriptions"): SUPER_ADMIN_ONLY,
    ("POST", "/api/admin/reconcile-subscriptions"): SUPER_ADMIN_ONLY,
    ("GET", "/api/admin/billing-metrics"): SUPER_ADMIN_ONLY,
    ("GET", "/api/admin/super-admins"): SUPER_ADMIN_ONLY,
    ("GET", "/api/admin/super-admins/history"): SUPER_ADMIN_ONLY,
    ("POST", "/api/admin/super-admins"): SUPER_ADMIN_ONLY,
    ("POST", "/api/admin/super-admins/{user_id}/resend-invite"): SUPER_ADMIN_ONLY,
    ("PATCH", "/api/admin/super-admins/{user_id}"): SUPER_ADMIN_ONLY,
    # stripe_webhook
    ("POST", "/api/stripe/webhook"): PUBLIC,
    ("DELETE", "/api/stripe/events/cleanup"): SUPER_ADMIN_ONLY,
    # internal
    ("POST", "/api/internal/stripe-cleanup"): PUBLIC,
    ("POST", "/api/internal/demo-expire"): PUBLIC,
    ("POST", "/api/internal/flag-low-stock"): PUBLIC,
    ("POST", "/api/internal/alert-digest"): PUBLIC,
    ("POST", "/api/internal/monthly-spend-email"): PUBLIC,
    ("POST", "/api/internal/reconcile-subscriptions"): PUBLIC,
    # demo
    ("POST", "/api/demo/try"): PUBLIC,
    ("GET", "/api/demo/login"): PUBLIC,
    ("GET", "/api/demo/labs"): SUPER_ADMIN_ONLY,
    ("POST", "/api/demo/labs/{lab_id}/reset"): SUPER_ADMIN_ONLY,
    ("POST", "/api/demo/labs/{lab_id}/extend"): SUPER_ADMIN_ONLY,
    ("POST", "/api/demo/labs/{lab_id}/revoke"): SUPER_ADMIN_ONLY,
    ("POST", "/api/demo/provision"): SUPER_ADMIN_ONLY,
    ("GET", "/api/demo/leads"): SUPER_ADMIN_ONLY,
    ("POST", "/api/demo/expire-stale"): SUPER_ADMIN_ONLY,
    ("POST", "/api/demo/leads/{lead_id}/resend"): SUPER_ADMIN_ONLY,
    ("POST", "/api/demo/labs/{lab_id}/get-link"): SUPER_ADMIN_ONLY,
    ("POST", "/api/demo/leads/{lead_id}/assign"): SUPER_ADMIN_ONLY,
    # main
    ("GET", "/api/health"): PUBLIC,
}


def _api_routes(routes):
    """Yield every APIRoute, descending into included routers.

    FastAPI 0.165 keeps included routers as wrapper objects instead of
    copying their routes onto the app, so walk ``original_router``.
    """
    for route in routes:
        if isinstance(route, APIRoute):
            yield route
        elif hasattr(route, "original_router"):
            yield from _api_routes(route.original_router.routes)


def _routes():
    """Every (method, route) pair the app serves, so no route can escape the role matrix."""
    return [(method, route) for route in _api_routes(app.routes) for method in sorted(route.methods)]


def _declared_policy(route: APIRoute):
    """The roles a route lets in, read from its dependency tree."""
    roles: set[UserRole] = set()
    signed_in = False

    def visit(dependant):
        nonlocal signed_in
        call = dependant.call
        if call is get_current_user:
            signed_in = True
        # require_role returns a closure named "checker" over its roles tuple.
        if call is not None and getattr(call, "__name__", "") == "checker" and call.__closure__:
            for cell in call.__closure__:
                if isinstance(cell.cell_contents, tuple):
                    roles.update(cell.cell_contents)
        for sub in dependant.dependencies:
            visit(sub)

    visit(route.dependant)
    if roles:
        return frozenset(roles)
    return SIGNED_IN if signed_in else PUBLIC


def test_every_route_has_a_policy():
    actual = {(method, route.path) for method, route in _routes()}
    missing = sorted(actual - ROLE_POLICY.keys())
    stale = sorted(ROLE_POLICY.keys() - actual)
    assert not missing, f"Add these routes to ROLE_POLICY with the roles they should allow: {missing}"
    assert not stale, f"These ROLE_POLICY rows match no route any more: {stale}"


@pytest.mark.parametrize(
    "method,route", _routes(), ids=[f"{m} {r.path}" for m, r in _routes()]
)
def test_declared_roles_match_policy(method, route):
    expected = ROLE_POLICY.get((method, route.path))
    assert _declared_policy(route) == expected


@pytest.fixture()
def role_headers(db, lab, super_token):
    """Authorization headers for one user of each role in the test lab."""
    headers = {SUPER: {"Authorization": f"Bearer {super_token}"}}
    for role in (ADMIN, SUPERVISOR, TECH, READ_ONLY):
        user = User(
            id=uuid.uuid4(),
            lab_id=lab.id,
            email=f"{role.value}@matrix.io",
            hashed_password=hash_password("password123"),
            full_name=role.value,
            role=role,
            is_active=True,
            must_change_password=False,
        )
        db.add(user)
        db.commit()
        token = create_access_token({"sub": str(user.id), "lab_id": str(lab.id), "role": role.value})
        headers[role] = {"Authorization": f"Bearer {token}"}
    return headers


def _concrete(path: str) -> str:
    """Fill every path parameter with a random id; the guard runs before any lookup."""
    parts = []
    for part in path.split("/"):
        parts.append(str(uuid.uuid4()) if part.startswith("{") else part)
    return "/".join(parts)


def test_live_requests_follow_policy(client, role_headers):
    """Signed-out callers get 401 and every role outside the policy gets 403.

    The guard runs before the handler, so these requests never reach any
    data and need no valid body. All routes share one database (a fresh one
    per route took minutes), and every mismatch is reported together.
    """
    failures = []
    for (method, path), policy in ROLE_POLICY.items():
        if policy == PUBLIC:
            continue
        url = _concrete(path)
        response = client.request(method, url)
        if response.status_code != 401:
            failures.append(f"signed out {method} {path}: {response.status_code}")
        if policy == SIGNED_IN:
            continue
        for role in UserRole:
            if role in policy:
                continue
            response = client.request(method, url, headers=role_headers[role])
            refused = (
                response.status_code == 403
                and response.json().get("detail") == f"Role '{role.value}' not authorized for this action"
            )
            if not refused:
                failures.append(f"{role.value} {method} {path}: {response.status_code} {response.text[:120]}")
    assert not failures, "\n".join(failures)
