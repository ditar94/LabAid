-- ============================================================================
-- Database Security Hardening — Privilege Grants
-- ============================================================================
-- Run this script ONCE per database after creating the labaid_app,
-- labaid_migrate and labaid_readonly roles. Connect as the database owner.
-- See docs/DATABASE_SECURITY.md.
--
-- Usage (with the external connection string from the Render dashboard):
--   psql "$EXTERNAL_DATABASE_URL" -f scripts/setup_db_users.sql
-- ============================================================================

-- ── App user (web service runtime — SELECT/INSERT/UPDATE/DELETE only) ───────

GRANT USAGE ON SCHEMA public TO labaid_app;

-- Existing tables
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO labaid_app;

-- Future tables (created by migrations)
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO labaid_app;

-- Sequences (for serial/identity columns)
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO labaid_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO labaid_app;


-- ── Migration user (Alembic — full DDL for schema changes) ──────────────────

GRANT ALL PRIVILEGES ON SCHEMA public TO labaid_migrate;
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO labaid_migrate;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT ALL PRIVILEGES ON TABLES TO labaid_migrate;
GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public TO labaid_migrate;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT ALL PRIVILEGES ON SEQUENCES TO labaid_migrate;


-- ── Read-only user (support queries, reporting, debugging) ──────────────────

GRANT USAGE ON SCHEMA public TO labaid_readonly;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO labaid_readonly;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT SELECT ON TABLES TO labaid_readonly;
