"""Call a /api/internal/* job endpoint. Used by the Render cron job.

Usage: python backend/scripts/run_internal_job.py stripe-cleanup
"""
import os
import sys
import urllib.request

job = sys.argv[1]
request = urllib.request.Request(
    f"{os.environ['APP_URL'].rstrip('/')}/api/internal/{job}",
    method="POST",
    headers={"Authorization": f"Bearer {os.environ['INTERNAL_CRON_SECRET']}"},
)
with urllib.request.urlopen(request, timeout=120) as response:
    print(response.status, response.read().decode())
