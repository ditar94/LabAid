# LabAid architecture

This is a map of the codebase for engineers new to LabAid. It covers how a request moves through the system, the mechanisms that span every feature, and where each piece of logic lives. For running the app locally, see the [README](../README.md). For coding standards and the review process, see [ENGINEERING.md](ENGINEERING.md).

## What LabAid does

LabAid tracks reagent inventory for flow cytometry labs. A lab registers **antibodies** (a target plus a fluorochrome, such as CD45 FITC), receives **lots** of each antibody from a vendor, and tracks each physical **vial** from receipt through opening to depletion. Vials sit in **storage units** (fridges and boxes laid out as grids of cells). Labs can also prepare **cocktails**, which are mixes of several antibodies with their own lots and expiry dates. Every change is written to an immutable **audit log**, which labs rely on for compliance.

In the app, antibodies and IVD kits appear as **Reagents** (route `/inventory`, code names `antibody`/`InventoryPage`) and everything else the lab stocks, such as gloves, tips and buffers, as **Supplies** (`/supplies`). Both sit under an "Inventory" heading in the sidebar. Use these two words in any new UI, email or marketing text rather than "Inventory" for one of them.

LabAid is multi-tenant. Many labs share one deployment and one database, and each lab must only ever see its own data.

## Repository layout

```
backend/            FastAPI application
  app/
    main.py         App setup: logging, middleware, router registration
    core/           Settings, database session, password and JWT helpers, in-process caches
    middleware/     Authentication dependencies (get_current_user, require_role)
    models/         SQLAlchemy models, one table per class
    schemas/        Pydantic request and response models
    routers/        HTTP endpoints, one file per area (lots, vials, storage...)
    services/       Business logic, called by routers
  alembic/          Database migrations
  tests/            pytest suite (runs against in-memory SQLite)
  scripts/          Maintenance scripts (vendor catalog sync)
frontend/           React + TypeScript single-page app (Vite)
  src/
    api/            Axios client and TypeScript types mirroring the API schemas
    context/        App-wide state: auth, shared reference data, toasts
    pages/          One component per route
    components/     Reusable UI pieces; components/storage/ holds the storage grid
    hooks/          Shared stateful logic (vial actions, moving vials, view preferences)
    utils/          Pure helpers (formatting, normalization, lot actions)
e2e/                Playwright smoke tests run against staging before each production release
docs/               Operational and policy documents
scripts/            Database setup, seeding, restore drills, deploy waits and the CI comment check (check_docs.py)
```

## How a request flows

1. The browser calls `/api/...` with the session cookie (or a `Bearer` token for API clients).
2. Middleware in `main.py` runs in this order, outermost first. Starlette runs the middleware added *last* first:
   - **CORS** allows only the configured frontend origins.
   - **LabSuspensionMiddleware** blocks writes (anything but GET, HEAD and OPTIONS) for labs whose subscription has lapsed or that a super admin suspended (`Lab.suspended_by_admin`), so a suspended lab can still read and export its data. Lab status is cached for 60 seconds (`core/cache.py`), and Stripe is checked again before a lapsed lab is actually blocked; that check never overrides an admin suspension.
   - **SlidingWindowMiddleware** issues a fresh session cookie once half the token lifetime has passed, so active users stay signed in. It reloads the user's role and lab from the database, so role changes take effect at the next refresh. It never renews a session that has ended (see Sessions below), and a renewal keeps the session's id and sign-in time.
   - **SecurityHeadersMiddleware** adds security headers and cache rules to every response. The app's pages get a CSP with no inline script (only `'wasm-unsafe-eval'`, for the camera barcode reader's self-hosted WebAssembly); the public marketing pages (`/`, `/about`, `/pricing`) keep `'unsafe-inline'` for their inline handlers. They also load Cloudflare Web Analytics' cookieless beacon (static.cloudflareinsights.com) for homepage visit counts, because labaid.io's DNS isn't proxied by Cloudflare and Cloudflare's own traffic graphs stay empty; the numbers are in the Cloudflare dashboard under Web Analytics. App pages don't load it.
   - **SameOriginWriteMiddleware** refuses a write that carries the session cookie but whose `Origin` (or `Referer`) is neither the app's own host nor a configured frontend origin.
3. FastAPI routes the request to a function in `routers/`. Its dependencies do the authentication:
   - `get_current_user` (`middleware/auth.py`) decodes the JWT, loads the user, and rejects inactive users, ended sessions and expired demo sessions.
   - `require_role(...)` additionally restricts an endpoint to certain roles.
4. The router validates input with a Pydantic schema, then calls a function in `services/` for anything beyond simple reads.
5. The service changes models and calls `log_audit()`. The session is committed either by the router or by the service itself (several `vial_service` functions commit their own changes), and the router returns a response schema.

## Cross-cutting mechanisms

### Every query is scoped by lab

Every query on lab-owned data filters by `lab_id == current_user.lab_id`. The lab always comes from the authenticated user (via the JWT), never from the request body or query string. A record from another lab gets a 404, so its existence isn't revealed. `backend/tests/test_tenant_isolation.py` checks this on every lab-scoped route that takes a record id, and fails when a new one is missing. Which roles reach each endpoint is pinned in `backend/tests/test_role_matrix.py`.

Super admins have no lab of their own. Some read endpoints skip the lab filter for them, for example `if current_user.role != UserRole.SUPER_ADMIN`.

### Impersonation

A super admin can act inside a customer's lab for support. The JWT then carries `impersonating: true` and the target `lab_id`. `get_current_user` expunges the user from the session before overriding `user.lab_id`. Without that step, SQLAlchemy would write the impersonated lab onto the super admin's own row at the next flush. `is_support(user)` reports whether the current action is impersonated, so audit entries can be marked as support actions.

### People in several labs

Labs can belong to an `Organization` (a lab network run by one company; super admins group labs under `/api/organizations`). Someone who works in several labs of one organization keeps one login and holds a seat in each lab:

- Their home `User` row holds the login: email, password, lockout and invite tokens. Login, forgot-password and SSO discovery only look at home rows (`lab_seat_service.find_login_user`).
- In each sister lab they get an extra `User` row with that lab's `lab_id` and role, pointing home through `primary_user_id`. A lab admin creates it by adding the person's email; this only works when both labs are in the same organization, and any other existing email is still refused as already registered.
- `POST /api/auth/switch-lab` issues a session for the seat in the chosen lab, so `current_user` is that seat and every lab-scoped query, role check and audit entry follows it unchanged. `GET /api/auth/my-labs` (also in `/api/bootstrap` as `my_labs`) lists the labs a person can switch to; the sidebar shows a lab picker when there is more than one. Labs that require SSO can't be entered by switching.
- A seat stops working when its home row is deactivated (`get_current_user` checks), and a sister lab can deactivate its seat without touching the person's other labs. A seat also can't be entered or reactivated once its lab and the home lab are no longer in the same organization. Passwords and emails are managed in the home lab only; an email change there is copied to the seats.

`backend/tests/test_lab_seats.py` covers adding, switching and that a switched session reaches only its current lab.

A lab admin can open a sister site themselves (`POST /api/organizations/sites`, `lab_seat_service.add_sister_lab`): the lab joins an organization (created and named after it if needed), the new lab copies its working settings, and the admin gets a lab admin seat there. The site is billed on the paying lab's subscription (`labs.billed_with_lab_id`; see docs/STRIPE.md) and is capped at two sites per paying lab. `backend/tests/test_add_site.py` and `test_site_billing.py` cover it.

The All labs page (`/all-labs`, `GET /api/organizations/overview`) is the one place that reads several labs in a single request. `organization_overview_service.managed_labs` picks the labs from the person's own active seats where they are a lab admin or supervisor and the lab is still in the home lab's organization, so the lab ids come from the signed-in person, never from the request. Each row reuses the single-lab queries (`order_service.low_stock_antibodies`, `alert_digest_service.expiring_lots_query`, the spend report's order lines), so the numbers match what that lab's own dashboard shows. `backend/tests/test_organization_overview.py` covers which labs appear and what each count includes.

### Every mutation is audited

`services/audit.py:log_audit()` appends a row to the `audit_log` table with before and after snapshots (the `snapshot_*` helpers). Audit rows are never updated or deleted, including when a lab deletes its data. The one exception is resetting a demo lab, which clears that lab's log through the `wipe_demo_audit_logs` database function (created in the `add_demo_environment` migration). The function briefly disables the `audit_log_immutable` trigger, which otherwise rejects every update and delete on the table. Any new code that changes data must call `log_audit()`. `log_audit()` marks an entry as support activity (`is_support_action`) whenever the acting user is a super admin working in a lab that isn't their own, so impersonated changes are flagged even if the caller doesn't pass the flag.

Changes to LabAid's own staff accounts belong to no lab, so they go to a separate append-only `platform_audit_log` table (same immutability trigger function). Super admins invite, deactivate and reactivate each other from the Super Admins page (`routers/super_admins.py`, `services/super_admin_service.py`). An invite always creates a fresh lab-less account, never promotes an existing login, and nobody can deactivate themselves, so there is always an active super admin.

The log shows each row's entity by name through `batch_resolve_audit_logs`. Antibodies are named with `services/labels.antibody_label` (an IVD kit's product name, else "CD3-PE"), which the count sheet, reports and emails also use, and `antibodyLabel` in `utils/format.ts` mirrors it in the frontend. Orders show as "Order: <item>".

### Roles

`UserRole` in `models/models.py` defines five roles, from most to least access:

| Role | Can |
|---|---|
| `super_admin` | Manage all labs, billing and support. Can impersonate any lab |
| `lab_admin` | Manage their lab's users, settings, name (`lab_service.rename_lab`) and inventory. May demote or deactivate a fellow lab admin (who gets an email), but not change their email or password, and never the lab's last active admin |
| `supervisor` | Approve QC, correct vial records, manage inventory |
| `tech` | Receive, open and deplete vials |
| `read_only` | View only |

### Lab settings gate features

`Lab.settings` is a JSON column of per-lab feature switches. For example, `storage_enabled` turns the storage grid on or off, and `sso_enabled` turns single sign-on on or off. Check the relevant setting before adding UI or endpoints for a gated feature.

## Core domain flows

**Receiving.** `vial_service.receive_vials()` creates one `Vial` per physical tube and places each in an empty cell of the chosen storage unit. If no unit is chosen, vials go to the lab's *temporary storage*, a hidden unit that grows automatically (`services/storage.py`), so every vial always has a location. Receiving from an order (`order_service.receive_delivery`, `POST /api/orders/{id}/deliveries`) creates the lot if it is new, receives the vials with `commit=False` and records the order receipt, so the stock and the order count save together. Files kept with an order (packing slips, invoices, COAs, quotes) are `reagent_order_documents` rows served by `routers/order_documents.py`, stored like lot documents and deleted with the lab's orders in `order_service.delete_lab_orders`. The Reports tab's Orders report (`/api/reports/orders/*`) reads `order_service.orders_report`, which shares its row shape with the order history CSV; its `date_to` is exclusive, matching the month picker.

**QC and expiry.** A new lot needs an expiration date unless the user ticks "No expiry printed" (`vial_service.require_expiration_date`; the audit note records it), because a lot without a date never expires and keeps counting as stock. It starts with `qc_status = pending`. A supervisor approves it, or fails it with a required reason that goes into the audit note. After approval, only a supervisor or admin can change the lot number or expiration date, and must give a reason (`lots.update_lot`); an earlier expiry date re-runs the low-stock check. `vial_service._lot_override_notes` decides whether a vial may be opened: a failed lot is always refused with a 409. A pending lot, or one past its expiration date, is refused with a 409 unless the user confirms by passing `force` (tech and above). Opening a pending lot also needs a typed `qc_override_reason`. Each override is recorded in the vial's audit entry. Failed and expired lots are left out of the scan page's use-first suggestions.

**Low stock.** An antibody's usable stock is its sealed vials in lots that are not archived, not failed and not expired (`order_service.usable_lot_filters`; the inventory and dashboard badges mirror it in `utils/lotActions.ts`). When an action drops it below the reorder point, `order_service.flag_low_stock` adds an order request. Expiry lowers stock without any action, so the hourly cron's `flag-low-stock` job runs the same check for antibodies with a lot that expired in the last two days and no order since yesterday, so a rejected request isn't re-requested every hour.

**Alert digest.** The hourly cron (`labaid-hourly-jobs`) calls `/api/internal/alert-digest`, which only sends in the 11:00 UTC run (`ALERT_DIGEST_HOUR_UTC`). `alert_digest_service.build_alert_digests` sends one email per lab to its active supervisors and admins, listing lots with vials on hand that entered the lab's expiry warning window (`expiry_warn_days`) and lots waiting for QC. Each listed lot is stamped (`expiry_alert_sent_at`, `qc_alert_sent_at`) so it is reported once; editing the expiry date or putting QC back to pending clears the stamp. It also lists reagents and supplies over their `max_stock` (rules in `stock_levels.py`), stamping `overstock_alert_sent_at` on each; the stamp clears when stock is back at or under the max or the max changes. With a max set and no Order Quantity, low-stock requests order back up to the max. Demo labs, read-only labs and labs that turned off `daily_alert_email` get nothing.

**Spend report.** `spend_report_service` totals what labs spent on orders: `unit_price × quantity` for every order placed with the vendor (ordered, backordered or received), counted in the month it was placed in the viewer's time zone, grouped by month, vendor and category (Reagents, each supply category, Other items). Orders without a price are listed and counted, not silently dropped. `spend_lines` takes a list of lab ids so an organization view can total several labs. Prices fill in without a new step: a new order or low-stock request reuses the item's last price (`order_service.last_unit_price`), and the price can be confirmed when marking an order as ordered. The Reports tab shows it with CSV and PDF downloads, to supervisors and admins only, since it carries prices and budget totals. In the first week of each month the hourly cron's 11:00 UTC run calls `/api/internal/monthly-spend-email`, which emails last month's spend to lab admins (lab setting `monthly_spend_email`, on by default) and records the month in `settings.spend_report_sent_month` so it sends once.

**Stock counts.** `services/stock_count_service.py` (`routers/stock_count.py`) prints a count sheet of sealed vials per lot per storage unit and applies what was counted: missing vials are marked depleted with a "not found on the shelf" note, extra vials are received into the unit (or temporary storage when it is full), and every counted row writes a `lot.counted` audit entry. A reason is required when any count differs, and the low-stock check runs afterwards.

**Ordering a new reagent.** An order can add a reagent the lab doesn't stock yet (`new_antibody`). It is created through `services/antibody_service.create_antibody`, the same code the Reagents page (`/inventory`) uses, with the audit note "Added with an order". If that order is rejected or cancelled and the reagent never got a lot, `order_service._archive_unused_new_reagent` archives it.

**Opening and depleting.** `open_vial()` requires the user to select the exact grid cell the vial is in. This guards against picking up the wrong tube. Opening frees the cell and starts the open-vial expiry clock. `deplete_vial()` ends a vial's life. `correct_vial()` lets a supervisor reverse a mistaken open or deplete, and it is audited like any other change.

**Scanning.** `routers/scan.py` resolves a scanned barcode to a lot, a cocktail lot or a new product. It understands Sysmex QR codes (`services/barcode_parser.py`) and GS1 DataMatrix codes (`services/gs1_parser.py`), and it can enrich unknown products from the FDA GUDID database (`services/gudid_client.py`) and the shared vendor catalog (`services/vendor_catalog_service.py`). A GS1 vial is matched to a stored lot by GTIN plus either the label without GS separators or the lot number, because a phone camera keeps separators that a USB scanner drops and some suppliers add a per-vial serial (`services/lot_matching.py`). When a USB scanner drops the separator after a lot printed before its expiry, `gs1_parser` splits a trailing `17YYMMDD` back out of the lot, but only when the label has no AI 17 of its own. Beckman Coulter and Miltenyi list IVD reagents in GUDID as "Target-Fluorochrome" ("CD45 -Krome Orange"), so for those vendors only, `product_name_parser.parse_hyphenated_product` reads the name. A tech who scans a reagent the lab has never stocked files a lot request (`routers/lot_requests.py`); one pending request per barcode, and approving it creates the reagent, lot and vials and adds the barcode to the shared catalog, as registering a lot directly does.

**Cocktails.** A `CocktailRecipe` lists component antibodies. A `CocktailLot` records which source lots went into one preparation (`CocktailLotSource`) and has its own expiry and QC. A cocktail can't outlast its ingredients: failed or expired source lots are refused, and its expiry (and any renewal) is capped at the earliest source lot expiry. The logic lives in `services/cocktail_service.py`.

**Documents.** QC certificates and similar files are attached to lots (`LotDocument`) and cocktail lots (`CocktailLotDocument`). Files go to object storage (`services/object_storage.py`), or to a local `uploads/` folder in development. Deleting a document is soft: it can be restored, and it is purged later by an admin job.

**Full data export.** A lab admin can download everything the lab keeps from Settings (`GET /api/labs/data-export`, `services/data_export_service.py`). The zip holds one CSV per table (IDs kept, plus a readable "(name)" column beside each reference to a person, reagent, lot or supply, every cell through `safe_csv_cell`) and every non-deleted document from all three document tables, in folders named after its reagent lot, cocktail lot or order, with an index CSV per document table. It is built in a temporary file rather than in memory, deleted once sent, and is a GET so a read-only (lapsed) lab can still take its data out. Each export writes a `lab.data_exported` audit entry. A new lab-owned table or document type must be added to `_TABLES` or `_DOCUMENT_TABLES` there.

**Supplies.** Non-antibody stock (gloves, tips, buffers) lives in `Supply`, apart from antibodies, and `services/supply_service.py` holds the rules. Stock is counted in the unit techs use (`unit_name`, e.g. box). Receiving can be entered in the purchase pack (`package_name`, e.g. case) and is multiplied by `units_per_package`. Stock sits in `SupplyBatch` rows: a supply with `tracks_expiry` gets one batch per lot, its expired batches stop counting as stock and can only be discarded, and use draws from the soonest-expiring batch. Any other supply keeps a single batch with no lot. Every receipt, use, count and discard adds a `SupplyMovement` (signed change in units, for usage history) and an audit entry. A shelf count (`POST /api/supplies/count`) sets each item to what was counted, and `GET /api/supplies/count-sheet.pdf` prints the sheet for it. A lab can switch supplies off with the `supplies_enabled` setting, which the API enforces. Supplies are ordered through the same `ReagentOrder` flow as antibodies: an order with `supply_id` counts its quantity in purchase packs and copies the pack size into `units_per_package` when it is made, so receiving it (`_receive_supply_delivery`) adds packs × pack size to stock even if the supply's pack size changes later. Its receipts point at a `SupplyBatch` instead of a lot. Use, discard and counts call `order_service.flag_low_supplies`, which flags a supply that has dropped below its reorder level for ordering (once, while no order is open), as antibodies are flagged. The hourly check also catches supplies whose batches expired. Supervisors can set up or edit many supplies at once from a spreadsheet (`services/supply_import.py`): `GET /api/supplies/export.csv` downloads the list in the import layout (or a starter sheet), and `POST /api/supplies/import` previews an uploaded CSV row by row and, with `apply=true`, saves it only when every row is valid. Rows match existing supplies by name, blank cells leave fields unchanged, and "In stock now" is recorded as a shelf count. The Dashboard's Low Stock card lists low or empty supplies under the low antibodies, using the `is_low` flag from `GET /api/supplies/`.

**Supply locations.** A supply's `location` is text, but the lab keeps one list of them: `supply_service.canonical_location` snaps whatever is typed (form or spreadsheet) to an existing location that matches ignoring case and spacing, so "fridge 2" files under "Fridge 2". The form picks from that list or adds a new entry (`SearchableSelect` with `allowCreate`). Reagent storage units are separate: they are grids of vial positions, not shelves.

**Billing.** Labs start on a trial. `services/stripe_service.py` and `routers/stripe_webhook.py` keep `Lab.billing_status` in sync with Stripe, and webhooks are de-duplicated through `StripeEvent`. A lapsed subscription makes the lab read-only (see LabSuspensionMiddleware above). Standard is sold yearly or monthly and Enterprise yearly; the plans and how labs move between them are in `docs/STRIPE.md`. Super admins fix billing support cases (a check received, a renewal moved, a lapsed lab restarted, credits and refunds) from the Labs page billing panel, whose actions all go through Stripe (`services/billing_support_service.py`).

**Revenue metrics.** `billing_metrics_service` (`GET /api/admin/billing-metrics`, super admin only) lists every Stripe subscription and computes MRR, ARR, a 12-month MRR trend with new and lost revenue, 30-day churn with cancellation reasons, revenue at risk (past due or cancelling), trial results by start month and renewals due in the next 90 days. It reads Stripe rather than `Lab.billing_status` and groups subscriptions by customer, so a lab that converted through Checkout (which replaces the trial subscription) or later cancelled is still counted as converted. Results are cached for five minutes; `?refresh=true` re-reads Stripe. The Analytics page shows it all (`components/RevenueOverview.tsx`) and the super admin dashboard shows the headline numbers.

**Demo labs.** `services/demo_service.py` seeds sandbox labs with realistic history for prospects. The seed includes received orders for recent lots and an open order for every antibody below its reorder point, so the dashboard and Orders page agree. Low-stock flagging runs in demo labs too, but never sends email. `routers/demo.py` hands them out and resets them. When every demo lab is in use, a new visitor gets a newly created lab (up to `DEMO_POOL_MAX`) before anyone is waitlisted. Requests with source `smoke_test` (the staging smoke suite) never create labs or join the waitlist, and their lab is reset after `SMOKE_TEST_DEMO_MINUTES`. The super admin's lead list (`services/demo_lead_service.py`) is searched, filtered and paged in SQL, and hides `smoke_test` and `qa_check` requests unless asked. Long super admin lists share the search box, status chips and pager in `components/ListTools.tsx`.

## Authentication

- **Password login** (`routers/auth.py`): bcrypt hashes, a JWT in an HttpOnly cookie, and login rate limiting via slowapi. New users get an invite link to set their password. Resets use single-use tokens.
- **Sign-in audit**: successful, failed and locked-out sign-ins are written to the person's lab audit log (`user.login`, `user.login_sso`, `user.login_failed`, `user.locked_out`). The Audit page hides them unless filtered for. A super admin outside any lab has no lab log, so their account events go to the application log.
- **SSO** (`routers/sso.py`, `services/oidc_service.py`): per-lab OpenID Connect providers (Microsoft, Google) are configured in `routers/auth_providers.py`. SSO users must already exist in the lab, so SSO never creates accounts. SSO comes with Enterprise: the plan change switches `sso_enabled` on (`services/sso_service.py`) and only a super admin can change it by hand. An SSO login opens the person's account in the lab whose provider verified them (home row or seat), and the lab switcher sends people into an SSO-only sister lab through that lab's provider (`authorize?lab_id=`).
- **Sessions**: every token carries a session id (`sid`), its issue time (`iat`) and the sign-in time (`auth_time`). `session_is_current` (`middleware/auth.py`) refuses a session that was signed out (its `sid` is in `revoked_sessions`), one that began before the person's password was changed or reset (`users.sessions_revoked_at` on the home row), and any session more than `SESSION_MAX_HOURS` (12) after sign-in, however active.
- **CSRF**: the session cookie is `SameSite=lax`, so browsers don't send it on cross-site POSTs, and `SameOriginWriteMiddleware` also blocks writes from sibling subdomains, which SameSite treats as the same site.

## Frontend

The SPA in `frontend/src` talks only to `/api`. `context/AuthContext.tsx` holds the signed-in user and lab settings. `context/SharedDataContext.tsx` caches reference data that most pages need, such as storage units and fluorochromes. Server data is fetched with TanStack Query. Pages are lazily loaded in `App.tsx`. Most styling lives in `App.css`. Search it before adding a new rule, since many components share classes.

## Testing

`backend/tests` runs against in-memory SQLite with fixtures in `conftest.py` (`lab`, `admin_user`, `auth_headers`, and so on). Run it with:

```bash
SECRET_KEY=test-secret-key DATABASE_URL="sqlite://" .venv/bin/python -m pytest
```

PostgreSQL-only behavior is not covered by these tests. Check it against the Docker database. The frontend is checked with `npx tsc --noEmit -p tsconfig.app.json`.

`e2e/` holds browser smoke tests (Playwright) for a deployed environment. Each run signs up a new lab, so they never run against production. The release pipeline runs them against staging, and a release reaches production only after they pass; see [ENGINEERING.md](ENGINEERING.md#release-pipeline). `e2e/README.md` explains how to run them locally.
