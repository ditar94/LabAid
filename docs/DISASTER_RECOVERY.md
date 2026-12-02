# Disaster Recovery Playbook

> Last verified: 2026-12-02 (point-in-time restore of production, see Test History below).

LabAid runs on Render (`render.yaml`) with uploaded documents in Cloudflare R2. This playbook covers restoring the database and documents.

## RPO / RTO Targets

| Metric | Target | Current Capability |
|--------|--------|--------------------|
| **RPO** (max data loss) | 15 minutes | Render point-in-time recovery (continuous; restores can't target the last 10 minutes) |
| **RTO** (max downtime) | 4 hours | New database from PITR plus a `DATABASE_URL` switch and redeploy |

## Backup Configuration

### Database (Render Postgres)

- **Production**: `labaid-db` (PostgreSQL 16, Basic 256 MB, Ohio)
- **Staging**: `labaid-db-staging` (same plan, separate database)
- **Point-in-time recovery (PITR)**: on for all paid Render databases. The window is the past 3 days on a Hobby workspace and the past 7 days on Pro or higher.
- **Logical backups**: Render no longer makes daily ones. Create an export on demand from the database's **Recovery** page (kept 7 days, downloaded as a `.dir.tar.gz` directory-format dump), or run `pg_dump` against the external connection string.

Take a logical export (or `pg_dump`) before any risky migration or data change, and keep a copy outside Render if the window above is too short.

### Document Storage (Cloudflare R2)

- **Buckets**: `labaid-documents` (production), `labaid-documents-staging`
- **No versioning or soft delete**: R2 doesn't keep old versions, so a deleted or overwritten object can't be recovered from R2 itself.
- **Bucket locks** (optional): a lock rule on a prefix blocks deletes and overwrites for a set period. Consider one for production documents if accidental deletion becomes a concern.
- Documents are referenced by rows in the `lot_documents`, `cocktail_lot_documents` and `reagent_order_documents` tables, so a database restore without the matching files leaves broken links (and the reverse).

---

## Restore Procedures

### Scenario 1: Restore the database to a point in time

Use this when data was corrupted or accidentally deleted and you know approximately when.

1. In the Render dashboard, open `labaid-db`, then **Recovery**, then **Restore database**.
2. Pick the target time (UTC). Render creates a **new** database instance with the data as of that time. The original is untouched.
3. Connect to the new instance with its external connection string and run the validation queries below.
4. If it looks right, choose one:
   - **Copy back selected rows** (preferred for production): export the affected tables from the restored instance and import them into `labaid-db`. Nothing about the services changes.
   - **Swap to the restored instance**: a database URL changed only in the dashboard is reverted by the next Blueprint sync, because `render.yaml` binds it to `labaid-db` by name. So, in this order: (1) take a logical export of `labaid-db`; (2) in `render.yaml`, change every `fromDatabase: name: labaid-db` to the restored instance's name and add that database under `databases:`; (3) remove the old `labaid-db` entry only once the swap is verified, because removing it from the Blueprint can delete it; (4) merge through the normal approved release so Render re-syncs; (5) change the host in the hand-entered `DATABASE_URL` (`labaid_app`) to the restored instance's internal host.
5. Delete the temporary instance once you're done with it.

### Scenario 2: Restore from a logical export

1. Download the export from the database's **Recovery** page (or use your own `pg_dump` file).
2. Create a new Render database (or use an empty one). For a Render export, extract it first (`tar -xzf <export>.dir.tar.gz`) and restore the directory with `pg_restore -Fd --no-owner --dbname "$TARGET_URL" <extracted dir>`. For your own custom-format `pg_dump` file, use `pg_restore --no-owner --dbname "$TARGET_URL" <file>`.
3. Validate and promote as in Scenario 1, step 4.

### Scenario 3: Deleted documents

R2 has no undelete. Recover from whatever copy exists outside R2 (the lab's original file, or a separate backup if one was set up), and re-upload it through the app so the `documents` row and the object match.

### Scenario 4: Full outage of the web service

1. Check the `labaid` service's **Events** and **Logs** in Render.
2. Roll back from the service's **Events** page: pick the last good deploy and click **Rollback**. **Caveat:** if the bad deploy ran a migration, the older image fails at start (`alembic upgrade head` can't find the newer revision in its code), so a rollback won't work. Fix forward on `beta` instead, or restore the database first (Scenario 1).
3. If Render itself is down, check status.render.com. The Blueprint (`render.yaml`) can recreate every service in a new Render workspace; secrets marked `sync: false` must be re-entered.

---

## Validation Queries

Run these after any restore to verify data integrity.

```sql
-- 1. Basic counts (compare against expected values)
SELECT 'labs' AS entity, COUNT(*) FROM labs
UNION ALL SELECT 'users', COUNT(*) FROM users
UNION ALL SELECT 'antibodies', COUNT(*) FROM antibodies
UNION ALL SELECT 'lots', COUNT(*) FROM lots
UNION ALL SELECT 'vials', COUNT(*) FROM vials
UNION ALL SELECT 'audit_log', COUNT(*) FROM audit_log
UNION ALL SELECT 'lot_documents', COUNT(*) FROM lot_documents
UNION ALL SELECT 'reagent_orders', COUNT(*) FROM reagent_orders;

-- 2. Verify no orphaned records
SELECT 'orphaned_lots' AS check, COUNT(*)
FROM lots l LEFT JOIN antibodies a ON l.antibody_id = a.id
WHERE a.id IS NULL
UNION ALL
SELECT 'orphaned_vials', COUNT(*)
FROM vials v LEFT JOIN lots l ON v.lot_id = l.id
WHERE l.id IS NULL
UNION ALL
SELECT 'orphaned_documents', COUNT(*)
FROM lot_documents d LEFT JOIN lots l ON d.lot_id = l.id
WHERE l.id IS NULL;

-- 3. Verify audit log integrity (should be non-zero, always growing)
SELECT MIN(created_at) AS earliest, MAX(created_at) AS latest, COUNT(*) AS total
FROM audit_log;

-- 4. Verify active labs have users
SELECT l.id, l.name, COUNT(u.id) AS user_count
FROM labs l LEFT JOIN users u ON u.lab_id = l.id
WHERE l.is_active = true
GROUP BY l.id, l.name
HAVING COUNT(u.id) = 0;

-- 5. Verify vial status consistency
SELECT status, COUNT(*) FROM vials GROUP BY status;
```

---

## Restore Test Procedure

Run quarterly. Record results below.

1. Restore `labaid-db` to a recent time as a new instance (Scenario 1, steps 1–2). With the API: `POST /v1/postgres/{id}/recovery` with `restoreTime` and `restoreName`.
2. Connect to it with its external connection string. If your network blocks port 5432 (cloud sandboxes do), create a logical export of the **test instance** instead (`POST /v1/postgres/{test id}/export`, ready in about 10 minutes), download it over HTTPS and restore it into a local Postgres 16 (Scenario 2). That also tests the export path.
3. Run all validation queries above
4. Verify row counts roughly match production, and that the newest `audit_log` row is close to the restore time
5. Delete the test instance (its exports go with it) and any local copy
6. Record the result below

Render one-off jobs don't return their output through the API, so they are not a way to read query results.

### Test History

| Date | Type | Result | Notes |
|------|------|--------|-------|
| 2026-12-02 | PITR restore (05:56 UTC target) + logical export of the copy | Pass | Copy ready in about 2.5 minutes. Export restored cleanly into local Postgres 16. Counts: 3 labs, 4 users, 8 antibodies, 48 lots, 210 vials, 631 audit rows, 46 lot documents, 3 orders. No orphaned lots, vials or documents; every active lab has users; schema at the latest migration (`c3f5a7b9d1e2`). Newest audit row 03:15 UTC, consistent with no activity after that. Test instance and local copy deleted. |

---

## Lessons from past incidents

**Beta database lost (2026-02-16, Google Cloud era).** Renaming the infrastructure resource that held the beta database made the tool delete it and create an empty one; all beta data was lost. The lesson still applies on Render: never rename or remove a database in `render.yaml` without first exporting it, and review what a Blueprint sync will create or delete before applying it.

**Restored databases and passwords.** A restored instance gets a new connection string. If you swap to it, the Blueprint updates `DATABASE_URL_MIGRATE` (it uses `fromDatabase`), but `DATABASE_URL` is entered by hand: change its host to the new instance's internal host. The restore copies the `labaid_app` role and its password.

---

## Contacts

| Role | Contact |
|------|---------|
| Infrastructure | [CONTACT_EMAIL] |
| Database | [CONTACT_EMAIL] |
| On-call | [CONTACT_EMAIL] |
