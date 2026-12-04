"""In-process caches the subscription middleware in main.py uses, so it doesn't query the
database (or Stripe) on every request to check whether a lab may make changes.

Each worker keeps its own copy, and entries live for a minute, so a change to a lab's status
can take up to that long to apply everywhere unless the code that made it clears the entry.
"""

from datetime import datetime

# Lab suspension status by lab id.
# Tuple: (is_active, billing_status, trial_ends_at, cache_time, stripe_subscription_id)
suspension_cache: dict[str, tuple[bool, str | None, datetime | None, float, str | None]] = {}
SUSPENSION_TTL = 60  # seconds

# Stripe verification cache — only populated when middleware is about to block a lab
# Tuple: (should_block: bool, cache_time: float)
stripe_verify_cache: dict[str, tuple[bool, float]] = {}
