# LabAid — Flow Cytometry Inventory System

Full-stack web application for Flow Cytometry labs to track antibody inventory, lots, and QC status.

## Tech Stack

- **Backend**: Python / FastAPI / SQLAlchemy / Alembic
- **Database**: PostgreSQL 16
- **Frontend**: React / TypeScript / Vite
- **Auth**: JWT (lab_id derived from token, never trusted from frontend)
- **Infra**: Render (Docker web service + managed Postgres), Cloudflare R2 for uploads, GitHub Actions CI

## Environments & CI/CD

| Environment | Branch | URL | Email | Database |
|---|---|---|---|---|
| Staging | `beta` | labaid-staging.onrender.com | console | labaid-db-staging |
| Production | `main` | labaid.io | resend | labaid-db |

**Deploy flow** (fully automatic): merge to `beta` -> tests + Docker build -> Render deploys staging -> Playwright smoke tests against staging (`e2e/`) -> `main` moves to the tested commit -> Render deploys production -> production health check, which on failure rolls `main` back to the previous release and opens a GitHub issue.

## Getting Started

```bash
# Start all containers (database, backend, frontend)
# Migrations run automatically on backend startup
docker compose up -d --build
```

### Common Commands

```bash
# View logs (all services)
docker compose logs -f

# View logs (specific service)
docker compose logs -f backend
docker compose logs -f frontend
docker compose logs -f db

# Restart everything
docker compose restart

# Stop everything
docker compose down

# Full rebuild (use after major changes or if things break)
docker compose down && docker compose up -d --build && docker compose exec backend alembic upgrade head && docker compose restart backend

# Check migration status
docker compose exec backend alembic current
docker compose exec backend alembic history

# Reset admin password to 'admin' (if locked out)
docker compose exec db psql -U labaid -d labaid -c "UPDATE users SET hashed_password = '\$2b\$12\$LQv3c1yqBWVHxkd0LHAkCOYz6TtxMQJqhN8/X4.G5j8kFqMwNxmPC' WHERE email = 'admin@labaid.com';"
```

### Troubleshooting

Migrations now run automatically on backend startup. If you still see database errors:
```bash
# Check migration status
docker compose exec backend alembic current
docker compose exec backend alembic history

# Force re-run migrations
docker compose exec backend alembic upgrade head
docker compose restart backend
```

If login doesn't work after a restart:
```bash
# Check backend logs for errors
docker compose logs backend | grep -i error

# Verify the database has users
docker compose exec db psql -U labaid -d labaid -c "SELECT email FROM users;"
```

## Testing the App

| What | URL |
|------|-----|
| **Desktop browser** | https://localhost:5173 |
| **Mobile / other device** (same Wi-Fi) | https://\<your-mac-ip\>:5173 |
| **API docs (Swagger)** | http://localhost:8000/docs |

**First-time setup:** Visit `/setup` to create your first lab and admin account, then log in at `/login`.

**Mobile testing notes:**
- The dev server uses a self-signed HTTPS certificate (required for camera access). Accept the browser's certificate warning when prompted.
- Find your Mac's local IP with `ipconfig getifaddr en0` (e.g. `192.168.1.218`).
- API requests are proxied through Vite — no need to expose port 8000 to the network.

---

## Hosting & Data Architecture

- **Model**: Site-managed SaaS — LabAid hosts and manages the platform on behalf of labs
- **Compute**: Render web service running the root `Dockerfile` (API + built frontend), defined in `render.yaml`
- **Database**: Render managed PostgreSQL 16
- **File storage**: Cloudflare R2 via `ObjectStorageService` (S3-compatible interface, local filesystem fallback for dev)
- **Secrets**: Render environment variables (JWT key, DB URL, API keys, storage keys); SSO client secrets encrypted in the database with `SSO_SECRET_KEY`
- **Monitoring**: Render logs and `/api/health` health checks
- **Auth**: Pluggable per-lab authentication (password, Microsoft Entra ID, Google Workspace). JWT in HttpOnly cookies, bcrypt password hashing, rate-limited endpoints. SSO via OIDC with id_token signature validation.

### Data Retention

- Active labs: documents in Hot tier
- Older docs: lifecycle rules move to Nearline after 365 days
- Inactive labs: data preserved (read-only access on suspension), never deleted
- Audit logs: append-only, immutable (PostgreSQL trigger prevents UPDATE/DELETE)

---

## Original Vision

> A program for use in Flow Cytometry labs where I can scan an antibody vial and
> track inventory (vials on hand, vials opened, vials per lot, which lot is
> newer/older). Store information indefinitely with no risk of it disappearing.
> Scan a vial using a barcode/QR scanner and it tells me whether the lot is
> registered, whether it's been QC'd, and lets me "open" a vial so inventory
> updates. The scan screen should be convenient — if the lot isn't registered yet,
> let the user register it inline (with quantity received) and store it in a
> storage container. Labs can create storage racks and scan antibodies into
> specific spots so users can quickly find each antibody/lot. Multiple vials per
> lot are stored individually, each in its own cell.

---

## Development Checklist

### Pending: Ops Hardening

- [x] Persist blob metadata in DB (file_size, content_type, checksum_sha256 on lot_documents)
- [x] Store document checksums + integrity check endpoint (`GET /api/admin/integrity`)
- [x] Request size limits (50MB, configurable) + rate limiting for uploads (10/min) and login (5/min)
- [x] Tag releases and keep a mapping of schema version to app version for restores/rollbacks
- [x] Use backward-compatible migrations — [docs/DATABASE_GUIDE.md](docs/DATABASE_GUIDE.md)
- [x] Add automated integrity checks that validate the full graph after migrations/restores
- [x] Verify foreign keys and cascading rules — audited, all correct (RESTRICT by default, soft-delete pattern)

### Pending: Documentation & Compliance

- [x] Document backup/restore process and run periodic restore tests — [docs/DISASTER_RECOVERY.md](docs/DISASTER_RECOVERY.md)
- [x] Define RPO/RTO targets (15 min RPO / 4 hr RTO) and align backup cadence
- [x] Write and rehearse a restore playbook (DB restore + blob restore + validation queries)
- [x] Run first scheduled restore test and record results (2026-12-02, [docs/DISASTER_RECOVERY.md](docs/DISASTER_RECOVERY.md#test-history))
- [x] Incident response plan + basic status/communication plan — [docs/INCIDENT_RESPONSE.md](docs/INCIDENT_RESPONSE.md)
- [x] Legal baseline: Terms of Use and Privacy Policy, published at `/terms` and `/privacy`. The only copy of each is `frontend/src/components/TermsContent.tsx` / `PrivacyContent.tsx` (dates in `frontend/src/utils/legal.ts`); `backend/tests/test_legal_single_source.py` fails if a second copy appears
- [x] Security vulnerability disclosure policy — [SECURITY.md](SECURITY.md)
- [x] Database security hardening (separate users, network restrictions, prod instance isolation) — [docs/DATABASE_SECURITY.md](docs/DATABASE_SECURITY.md)

### Pending: Account Creation & Password Reset — Remaining Items

> Backend and frontend implementation is complete. Email-based invite/reset flow is live. These are the remaining ops and testing tasks.

- [x] Add SPF record for `labaid.io` allowing Resend
- [x] Add DKIM record for `labaid.io` from Resend dashboard
- [x] Verify domain in Resend dashboard
- [x] Create Resend account and generate API key -> store in Render environment
- [x] Integration test: create user -> token stored -> accept-invite -> password set, token cleared, user logged in
- [x] Integration test: expired token -> reject with 400
- [x] Integration test: used token -> reject with 400
- [x] Integration test: reset password -> old token invalidated, new token works
- [x] Integration test: console email backend logs email content to stdout
- [x] Manual test: full flow on beta with console backend
- [x] Manual test: full flow on staging with Resend

### AUTH Overhaul — Pluggable Enterprise Authentication

> Full plan in [docs/archive/AUTH_OVERHAUL.md](docs/archive/AUTH_OVERHAUL.md). Adds per-lab SSO (Microsoft Entra ID, Google Workspace, future SAML) while keeping all authorization internal.

- [x] Phase 1 — Auth Provider Infrastructure (DB tables, provider management API, admin UI, self-service config)
- [x] Phase 2 — OIDC Integration (Microsoft + Google SSO login flow, id_token validation, identity matching)
- [x] Phase 3 — Login Flow Overhaul (email-first discovery, SSO buttons, SSO-only lab support)
- [x] Phase 4 — Hardening & Security Audit (token refresh guard, lockout prevention, full test suite)
- [ ] Phase 5 — SAML Support (future, only when a customer requires it)

### Pending: Compliance Exports

> Formatted reports for lab inspections and audits. Builds on the existing audit log infrastructure.

- [x] Audit trail export (CSV + PDF) — filterable by date range, entity, action
- [x] Lot lifecycle report — full history of a lot from receipt to depletion with all events
- [x] QC history export — all QC approvals/failures with documents, approvers, dates
- [x] Inspection export — combined report (inventory snapshot + QC status + audit trail)

### Pending: Email Notifications

> Scheduled alerts via a Render cron job + daily digest endpoint. Uses existing Resend integration.

- [x] Low stock alerts — an order request is created and supervisors are emailed when usable stock drops below the reorder point (also checked hourly for expiry)
- [x] Expiring reagent alerts — daily digest of lots expiring within configurable window
- [x] QC pending alerts — notify supervisors of lots awaiting QC approval

### Pending: Demo Environment

> Self-service demo access from the landing page. Full plan in [.claude/plans/iterative-weaving-firefly.md](.claude/plans/iterative-weaving-firefly.md).

- [x] Phase 1 — Database migration (demo columns on labs, demo_leads table, SECURITY DEFINER wipe function)
- [x] Phase 2 — Pydantic schemas
- [x] Phase 3 — Demo service (wipe + seed helpers)
- [x] Phase 4 — Demo router (try, magic link login, admin endpoints)
- [x] Phase 5 — Safety guards (filter demo labs from billing/bootstrap/search, block user mgmt in demo)
- [x] Phase 6 — Frontend TypeScript types
- [x] Phase 7 — Admin demo management page
- [x] Phase 8 — Landing page demo form (email → magic link)
- [x] Phase 9 — Seed script (`scripts/seed_demo_labs.py`)
- [x] Provision demo labs on production (2 seeded demo labs, checked 2026-12-02)
- [ ] Provision demo labs on beta
- [ ] End-to-end test on beta (full prospect flow + admin reset)

### Backlog

- [ ] Catalog number auto-lookup — auto-populate vendor/catalog fields by querying vendor databases (BD, Cytek, Sysmex, BioLegend) during antibody registration; deferred due to fragile web scraping dependencies

---

## Completed Features

<details>
<summary>Click to expand full list of completed work</summary>

### Code Efficiency
- N+1 query fixes (storage grids, scan lookup, audit log, move_vials)
- Database indexes on audit_log
- React.lazy code splitting, SharedDataContext, stabilized props

### Production Readiness
- HTTPS, CORS lockdown, secrets management, database backups
- Rate limiting (login endpoint), health checks (DB + storage)
- Staging environment, deployment automation, integration tests
- Billing automation (trial/active/past_due/cancelled)
- Database security hardening plan — [docs/DATABASE_SECURITY.md](docs/DATABASE_SECURITY.md)

### Core Features
- Barcode/QR scanning with GS1 DataMatrix parsing and AccessGUDID enrichment
- Full vial lifecycle tracking (sealed -> opened -> depleted)
- Storage racks with visual grid, hover popouts, fluorochrome tinting
- Temporary storage with auto-sizing grid
- Move vials between containers (Storage page + Scan screen)
- Intent-based scan actions (Open, Return, Receive, Deplete)
- Older-lot enforcement (FEFO prompts)
- QC verification with document upload and configurable requirements
- Antibody stability expiration tracking
- Reagent designations (IVD/RUO/ASR) with multi-antibody cocktail support
- Lot archiving, bulk operations, audit log export

### Auth & Multi-Tenancy
- Pluggable per-lab authentication: each lab independently configures password, Microsoft Entra ID, or Google Workspace SSO
- Email-first login discovery: user enters email, backend returns available auth methods for their domain
- Labs can run password + SSO simultaneously (transition period), then go SSO-only by disabling password
- SSO authenticates identity; LabAid assigns roles — roles never leave the app
- Role-based access (super_admin, lab_admin, supervisor, tech, read_only)
- Super admin impersonation with audit attribution
- Lab admins self-configure SSO from Settings (client ID, tenant ID, client secret encrypted in the database)
- Lockout prevention: password cannot be disabled until at least one lab admin has completed an SSO login
- Email-based invite/password reset flow (invite tokens, Resend integration); skipped for SSO-only labs
- Support ticket system, global search, lab setup wizard, support access toggle

### UI/UX
- Full visual redesign (design tokens, typography, color palette, animations)
- Responsive layout with mobile bottom nav, tablet breakpoints
- Dark mode, skeleton loading, toast notifications, pull-to-refresh
- Storage grid compact cells with hover popouts and fluorochrome tinting
- Fullscreen mobile scanner with corner marks and scanning animation
- WCAG AA accessibility audit, print stylesheet, reduced motion support

### Code Quality
- Shared components (QcBadge, LotAgeBadge, CapacityBar, GridLegend, AntibodyCard, etc.)
- Shared hooks (useVialActions, useLotBarcodeCopy, useViewPreference, useMoveVials)
- Extracted modules (StorageGridPanel, MovePanel, AntibodyForm, LotRegistrationForm, LotStorageDrilldown)

### Infrastructure
- GitHub Actions CI/CD (tests, Docker build and browser smoke tests on staging gate an automatic production release, with a health check and automatic rollback)
- Staging (from `beta`) and production (from `main`) on Render, each with its own database
- Render Blueprint (`render.yaml`) describes every service, database and cron job
- Uploaded documents in Cloudflare R2; SSO client secrets encrypted in the database

### Demo Environment
- Self-service demo access from landing page (email → magic link → 72h session)
- Pool of pre-provisioned demo labs with realistic seed data
- Admin management: provision, reset, extend, revoke, expire stale
- Lead capture with waitlist when pool is exhausted
- Full tenant isolation — demo labs excluded from billing, bootstrap, and search

</details>
