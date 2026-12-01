"""Call /api/internal/* job endpoints over Render's private network. Used by the Render cron jobs.

Usage: python backend/scripts/run_internal_job.py JOB [JOB ...]
e.g.   python backend/scripts/run_internal_job.py demo-expire reconcile-subscriptions

Every job runs even if an earlier one fails; the exit status is non-zero if any
failed, so Render marks the run as failed.
"""
import os
import sys
import urllib.request

failed = False
for job in sys.argv[1:]:
    request = urllib.request.Request(
        f"http://{os.environ['BACKEND_HOSTPORT']}/api/internal/{job}",
        method="POST",
        headers={"Authorization": f"Bearer {os.environ['INTERNAL_CRON_SECRET']}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            print(job, response.status, response.read().decode())
    except Exception as exc:
        print(job, "failed:", exc)
        failed = True
sys.exit(1 if failed else 0)
