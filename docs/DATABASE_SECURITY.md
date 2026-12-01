# Database Security

## Architecture

### Two Render Postgres databases

| Database | Render name | Used by |
|----------|-------------|---------|
| `labaid` | `labaid-db` | Production (`labaid` service) |
| `labaid_staging` | `labaid-db-staging` | Staging (`labaid-staging` service) |

Both are defined in `render.yaml`. Production and staging are separate database instances with separate credentials, so staging access never reaches production data.

### Connection and credentials

| Variable | Role | Privileges | Used by |
|----------|------|------------|---------|
| `DATABASE_URL_MIGRATE` | `labaid` (owner Render created) | Full DDL | Alembic, at container start only |
| `DATABASE_URL` | `labaid_app` | `SELECT, INSERT, UPDATE, DELETE` (no DDL) | The running app |

- The Blueprint passes the owner's internal connection string as `DATABASE_URL_MIGRATE` (`fromDatabase` → `connectionString`). The password never appears in the repo.
- `DATABASE_URL` is entered by hand in the Render dashboard (`sync: false`): the internal connection string with `labaid_app`'s credentials. The app can read and write rows but can't create, alter or drop tables, so a SQL injection can't change the schema.
- The external connection string (for `psql` or `pg_dump` from outside Render) is on the database's **Connect** page. Treat it like a password.
- Render databases accept external connections from the IP ranges in the database's **Access Control** list. Narrow it to the addresses that need it, or remove external access entirely.

### Setting up `labaid_app`

The container creates the role itself: on every start, after migrations and while the owner credentials are still available, `backend/scripts/setup_app_role.py` creates `labaid_app` (or sets its password) from the password in `DATABASE_URL`, grants DML on existing tables and sequences, and sets default privileges for tables later migrations create. Until `DATABASE_URL` names `labaid_app`, it only logs a warning, so the app keeps running on the owner connection while you switch.

To switch a service over, or to rotate the password:

1. Generate a URL-safe password: `openssl rand -hex 24` (never `-base64`).
2. In Render, open the database's **Connect** page and copy the **internal** connection string. Replace the user and password in it with `labaid_app` and the new password.
3. Paste that into the web service's `DATABASE_URL` and save. Render redeploys, the startup step creates or updates the role, and the app connects as `labaid_app`.
4. Check `/api/health` shows `"database": "ok"`.

---

## Operational rules

1. **Never share production database credentials in chat, `.env` files, or scripts.** They live only in the Render dashboard.
2. **All production data changes go through code** — Alembic migrations via the deploy pipeline. No ad-hoc SQL against production.
3. **Read-only by default.** For production debugging, connect with the least-privileged role available and avoid writes.
4. **Staging is fair game** — direct database access for testing, seeding, and debugging is expected.
5. **Never rename or remove a database in `render.yaml`** without exporting it first. A Blueprint sync can delete a database that disappears from the file. See [DISASTER_RECOVERY.md](DISASTER_RECOVERY.md).

---

## How migrations run

The root `Dockerfile` starts the container with:

```dockerfile
CMD alembic upgrade head && python scripts/setup_app_role.py && unset DATABASE_URL_MIGRATE && exec uvicorn app.main:app ...
```

Alembic connects with `DATABASE_URL_MIGRATE` (the owner), so every table and sequence stays owned by one role and later migrations can alter them. The owner credentials are then removed from the environment, and the server starts with only `DATABASE_URL` (`labaid_app`). Every deploy applies pending migrations before the app starts. If a migration fails, the container exits, the deploy fails, and Render keeps the previous version running.
