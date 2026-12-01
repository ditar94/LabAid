# Contributing to LabAid

## Prerequisites

- **Node.js** 20+ (frontend)
- **Python** 3.12+ (backend)
- **Docker** & Docker Compose (local development)

## Local Development

**Ensure Docker Desktop is running**, then:

```bash
# Start all services (backend, frontend, PostgreSQL, MinIO)
docker compose up

# Backend runs at http://localhost:8000
# Frontend runs at http://localhost:5173
```

If the backend fails to start (e.g., missing Python packages), rebuild the images:

```bash
docker compose build
docker compose up
```

### Environment Files

Copy the example files and fill in your local values:

```bash
cp backend/.env.example backend/.env
cp frontend/.env.example frontend/.env
```

Never commit `.env` files. Deployed secrets are set as environment variables in the Render dashboard, never in code.

### Running Tests

```bash
# Backend (uses SQLite in-memory — no Postgres needed)
cd backend && python -m pytest tests/ -v

# Frontend type check
cd frontend && npx tsc --noEmit -p tsconfig.app.json
```

## Branch Strategy

| Branch | Purpose |
|--------|---------|
| `beta` | Active development — all work happens here |
| `main` | Mirror of production — moved by the deploy pipeline after staging smoke tests pass, never push directly |

### Daily Workflow

1. Test changes locally with `docker compose up`
2. Open a PR into `beta`. CI (`ci.yml`) runs tests, typecheck, lint, the Docker build and a secret scan
3. Merging into `beta` runs `deploy.yml`. Render deploys staging, and the smoke tests in `e2e/` run against it
4. When they pass, `main` moves to the tested commit and Render deploys it to labaid.io. There is no manual approval
5. The pipeline checks production's health and rolls back automatically, opening a GitHub issue, if it fails

### Versioning

The app version is in `frontend/package.json`. Bump it on `beta` when you're ready for a new release. The version, environment label, and git SHA are displayed on the login page and sidebar — injected automatically by CI during the build.

## CI/CD Pipeline

Everything after the merge into `beta` is automatic. See [docs/ENGINEERING.md](docs/ENGINEERING.md#release-pipeline) for details.

| Stage | What happens |
|-------|-------------|
| Tests | Backend pytest, migration checks, frontend typecheck, Docker build |
| Staging | Render deploys `beta`; Playwright smoke tests run against it once it serves the commit |
| Production | `main` moves to the tested commit and Render deploys it; the release is tagged |
| Verify | Production health check; on failure `main` is rolled back and a GitHub issue is opened |

PRs run the full `ci.yml` checks (tests with a coverage floor, lint, security scans, typecheck). Docs-only pushes run `docs-sync.yml`.

## Environments

All services, databases and the weekly cron job are defined in `render.yaml` (a Render Blueprint).

| Environment | URL | Render service | Database | Email |
|---|---|---|---|---|
| Staging | labaid-staging.onrender.com | `labaid-staging` (free, sleeps when idle) | `labaid-db-staging` | console |
| Production | labaid.io | `labaid` | `labaid-db` | resend |

Uploaded documents live in Cloudflare R2 (`labaid-documents` and `labaid-documents-staging`). See [docs/DATABASE_SECURITY.md](docs/DATABASE_SECURITY.md) for the security setup.

### Local vs Cloud Databases

Local Docker databases are **not** mirrors of cloud data — they're separate, empty databases with the same schema.

| Environment | Database | Data |
|-------------|----------|------|
| Local Docker | `labaid` on localhost:5433 | Your local test data only |
| Staging | `labaid-db-staging` on Render | Shared test data |
| Production | `labaid-db` on Render | Real customer data |

**Schema stays in sync via Alembic migrations:**
- Create migrations locally: `cd backend && alembic revision --autogenerate -m "description"`
- Test locally: migrations run automatically when backend starts
- Merge to beta: Render deploys staging, and the container runs `alembic upgrade head` on start, applying your migrations to the cloud DB
- The *schema* syncs across environments, but *data* remains separate

### Destructive Migration Protection

CI automatically blocks migrations that could cause **data loss**:
- `DROP COLUMN` / `DROP TABLE` / `DROP INDEX`
- `RENAME COLUMN` (breaks code referencing old name)
- `ALTER COLUMN ... TYPE` (can fail or truncate data)
- `TRUNCATE`

If you intentionally need a destructive migration, add this comment to the migration file:

```python
# DESTRUCTIVE: acknowledged - catalog_number column unused since v2024.06, data migrated to new_field
def upgrade():
    op.drop_column('antibodies', 'catalog_number')
```

**Best practice for removing columns:**
1. First deploy: Remove all code references to the column
2. Wait until that release is live in production (the pipeline promotes it on its own, so there is no manual pause)
3. Second deploy: Add migration with `# DESTRUCTIVE: acknowledged` to drop the column

## Infrastructure Rules

- **Infrastructure changes go through `render.yaml`**, not the Render dashboard, so the repo stays the source of truth. Secret values are the exception: they are entered in the dashboard (`sync: false` in the Blueprint).
- **Never commit secret values** to code, env files or `render.yaml`. The repo is public.
- **Never share production database credentials** in chat sessions, `.env` files, or scripts. See [docs/DATABASE_SECURITY.md](docs/DATABASE_SECURITY.md).
- **All production data changes go through code** — Alembic migrations via the deploy pipeline. No ad-hoc SQL against production.
- **Production only moves through the approved `sync-main` job.** Never push to `main` directly.

## Architecture Invariants

These rules apply to all code changes:

1. **Multi-tenancy**: All database queries must be scoped by `lab_id`. Never return data across lab boundaries.
2. **Audit trail**: All mutations must be logged via `log_audit()`. The audit log is append-only and immutable.
3. **RBAC**: Role hierarchy (`super_admin > lab_admin > supervisor > tech > read_only`) is enforced in every endpoint. Use `require_role()` decorators.
4. **Auth**: JWT tokens are stored in HttpOnly cookies, never in localStorage. Cookie settings are environment-specific.

## Code Standards

### Backend (Python)

- FastAPI routers -> services -> SQLAlchemy models
- Pydantic schemas for request/response validation
- Syntax check: `python3 -c "import ast; ast.parse(open('file.py').read())"`
- Tests: `cd backend && python -m pytest tests/ -v`

### Frontend (TypeScript)

- React 19 + Vite
- Type check: `cd frontend && npx tsc --noEmit -p tsconfig.app.json`
  - Note: The root `tsconfig.json` uses project references — bare `npx tsc --noEmit` checks nothing.
- All API types live in `src/api/types.ts`

## PR Checklist

Before merging, verify:

- [ ] Backend tests pass (`python -m pytest tests/ -v`)
- [ ] Frontend compiles (`npx tsc --noEmit -p tsconfig.app.json`)
- [ ] No secrets in code (no API keys, passwords, connection strings)
- [ ] New mutations include `log_audit()` calls
- [ ] New endpoints enforce role-based access
- [ ] Database queries are scoped by `lab_id`
