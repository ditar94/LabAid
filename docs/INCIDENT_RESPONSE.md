# Incident Response Plan

## Severity Levels

| Level | Definition | Examples | Response Time |
|-------|-----------|----------|---------------|
| **SEV-1** | Service down, all users affected | Database unreachable, web service not serving, auth completely broken | Immediate |
| **SEV-2** | Major feature broken, workaround exists | Email delivery failing, document uploads broken, storage grids not loading | Within 2 hours |
| **SEV-3** | Minor issue, limited impact | UI glitch, slow queries, non-critical feature degraded | Within 1 business day |
| **SEV-4** | Cosmetic or low-priority | Typo, minor styling issue, feature request | Next sprint |

---

## Detection

### Automated

- **Health check**: `/api/health` reports DB connectivity and object storage. It always answers HTTP 200 and puts `"status": "degraded"` in the body when a check fails, so Render's health check only catches a server that isn't answering at all. Read the `status` field rather than relying on the HTTP code.
- **Render notifications**: Render emails the workspace on failed deploys and service outages (configure under the workspace's **Notifications** settings).
- **Render metrics**: CPU, memory, and HTTP response metrics on each service's **Metrics** tab.

### Manual

- User reports via support tickets (in-app)
- Email to [CONTACT_EMAIL]
- Monitoring dashboard review

---

## Response Procedure

### 1. Acknowledge

- Confirm the issue exists and assess severity level
- If SEV-1 or SEV-2: immediately begin investigation
- Note the start time

### 2. Investigate

**Quick checks:**

- Render dashboard → `labaid` service → **Events** (recent deploys and restarts) and **Logs** (errors)
- Render dashboard → `labaid-db` → **Info** (status) and **Metrics** (connections, storage)
- https://status.render.com and https://www.cloudflarestatus.com for provider outages

```bash
# Health check (database + object storage)
# Read "status" (ok / degraded) and "checks"; the HTTP code is 200 either way
curl -s https://labaid.io/api/health | python3 -m json.tool
```

### 3. Mitigate

**Common mitigations:**

| Issue | Action |
|-------|--------|
| Bad deploy broke prod | In Render, open `labaid` → **Events**, pick the last good deploy and click **Rollback**, then fix forward on `beta`. If the bad deploy ran a migration, rollback fails (the old image can't find the newer Alembic revision): fix forward instead |
| Database connection errors | Check `labaid-db` status and connection count in Render; restart the `labaid` service if connections are stuck |
| Database corruption | Restore from backup (see [DISASTER_RECOVERY.md](DISASTER_RECOVERY.md)) |
| Auth/cookie issues | Verify APP_URL and CORS_ORIGINS match the site address, check SECRET_KEY hasn't changed in Render |
| Email delivery failing | Check Resend dashboard, verify RESEND_API_KEY in Render |
| Storage/uploads broken | Check the R2 bucket and API token in Cloudflare, verify S3_ENDPOINT_URL/S3_ACCESS_KEY/S3_SECRET_KEY in Render |
| Rate limiting too aggressive | Temporary: increase limits in code and redeploy |

### 4. Communicate

**SEV-1/SEV-2:**
- Notify affected lab admins via email (if email is working) or direct contact
- Post status update if a status page exists

**Template:**
```
Subject: [LabAid] Service Disruption — [Brief Description]

We are aware of an issue affecting [description of impact].

Current status: [Investigating / Identified / Fixing / Monitoring]
Start time: [UTC timestamp]
Estimated resolution: [ETA or "investigating"]

We will provide updates as we have them.
```

### 5. Resolve

- Confirm the fix is deployed and verified
- Run validation queries if data was affected (see [DISASTER_RECOVERY.md](DISASTER_RECOVERY.md))
- Send resolution notification to affected users

### 6. Post-Mortem

Complete within 48 hours of resolution for SEV-1/SEV-2 incidents.

---

## Post-Mortem Template

```markdown
# Post-Mortem: [Incident Title]

**Date**: YYYY-MM-DD
**Severity**: SEV-X
**Duration**: X hours Y minutes
**Author**: [Name]

## Summary
One-paragraph description of what happened and the impact.

## Timeline (UTC)
- HH:MM — [Event: issue detected / alert fired / user reported]
- HH:MM — [Event: investigation started]
- HH:MM — [Event: root cause identified]
- HH:MM — [Event: fix deployed]
- HH:MM — [Event: confirmed resolved]

## Root Cause
What specifically caused the incident.

## Impact
- Users affected: [number or "all"]
- Data loss: [none / description]
- Duration of impact: [time]

## Resolution
What was done to fix the immediate issue.

## Lessons Learned
### What went well
-

### What went poorly
-

### Action Items
- [ ] [Action] — Owner — Due date
- [ ] [Action] — Owner — Due date
```

---

## Escalation Path

| Step | Contact | When |
|------|---------|------|
| 1 | On-call engineer | All incidents |
| 2 | [CONTACT_EMAIL] | SEV-1 or SEV-2 unresolved after 30 min |
| 3 | Render or Cloudflare support | Infrastructure issues beyond our control |

---

## Key Links

| Resource | URL |
|----------|-----|
| Render Dashboard | https://dashboard.render.com |
| Cloudflare Dashboard (R2, DNS) | https://dash.cloudflare.com |
| Resend Dashboard | https://resend.com/emails |
| GitHub Actions | https://github.com/ditar94/LabAid/actions |
| Disaster Recovery | [DISASTER_RECOVERY.md](DISASTER_RECOVERY.md) |
