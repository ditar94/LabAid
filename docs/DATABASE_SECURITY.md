# Database Security

## Architecture

### Two Render Postgres databases

| Database | Render name | Used by |
|----------|-------------|---------|
| `labaid` | `labaid-db` | Production (`labaid` service) |
| `labaid_staging` | `labaid-db-staging` | Staging (`labaid-staging` service) |

Both are defined in `render.yaml`. Production and staging are separate database instances with separate credentials, so staging access never reaches production data.

### Connection and credentials

- Render creates the database user (`labaid`) and password. The Blueprint passes the connection string to the web service as `DATABASE_URL` (`fromDatabase` → `connectionString`), which is the internal address on Render's private network. The password never appears in the repo or in `render.yaml`.
- The external connection string (for `psql` or `pg_dump` from outside Render) is on the database's **Connect** page in the dashboard. Treat it like a password.
- Render databases accept external connections from the IP ranges in the database's **Access Control** list. Narrow it to the addresses that need it, or remove external access entirely, from the dashboard.

### Database users today

The app and Alembic both connect as the database owner Render created. That's simpler than the old Google Cloud setup, which ran the app as a DML-only user, but it means a compromised app process could change the schema.

The code still supports splitting them: `alembic/env.py` uses `DATABASE_URL_MIGRATE` when it's set and falls back to `DATABASE_URL`. `scripts/setup_db_users.sql` grants the privileges for `labaid_app` (DML only), `labaid_migrate` (DDL) and `labaid_readonly`. To restore least privilege:

1. Create the three roles with URL-safe passwords (`openssl rand -hex 24`, never `-base64`), connected as the owner.
2. Run `scripts/setup_db_users.sql` against the database.
3. In Render, set `DATABASE_URL` to the `labaid_app` connection string and `DATABASE_URL_MIGRATE` to the `labaid_migrate` one.
4. Change the Docker `CMD` to `unset DATABASE_URL_MIGRATE` after `alembic upgrade head` and before starting uvicorn, so the DDL credentials aren't in the server's environment.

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
CMD alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-10000} --workers 2
```

Every deploy applies pending migrations before the app starts. If a migration fails, the container exits, the deploy fails, and Render keeps the previous version running.
