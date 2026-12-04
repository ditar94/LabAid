"""Revenue, trial and renewal metrics for the super admin dashboards.

Stripe is the source of truth for what labs pay, so every number here is
computed from the Stripe subscription list rather than ``Lab.billing_status``.
That keeps MRR in step with invoices, and it keeps the history that the lab
row loses: a lab that paid and later cancelled still counts as converted, and
a lab that upgraded from trial through Checkout (which cancels the trial
subscription and starts a new one) is followed as one customer. Every signup
gets a trial subscription, so direct signups count as well as demo leads.

The unit of analysis is the Stripe customer, one per lab. A customer is
paying at a moment if any of its subscriptions was past its trial and not yet
ended then. History uses each subscription's current price, because Stripe's
list call doesn't return past prices, so an upgrade shows its new price for the
whole life of the subscription. Discounts aren't netted out because LabAid
doesn't issue coupons.

Results are cached for five minutes so the page doesn't list every
subscription from Stripe on each load.
"""

import logging
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.models import Lab
from app.services.stripe_service import (
    _get_item_period,
    _resolve_plan_tier,
    _site_price_ids,
    effective_status,
    get_stripe_client,
)

logger = logging.getLogger("labaid")

CACHE_TTL_SECONDS = 300
RENEWAL_WINDOW_DAYS = 90
TREND_MONTHS = 12
CHURN_WINDOW_DAYS = 30
REASONS_WINDOW_DAYS = 365
TRIAL_COHORT_MONTHS = 12

# Statuses that mean the subscription never produced, or no longer produces,
# revenue even though Stripe hasn't set ended_at.
_NON_PAYING_STATUSES = {"incomplete", "incomplete_expired", "unpaid", "paused"}

_cache: dict[str, tuple[float, dict]] = {}


def _ts(value: int | None) -> datetime | None:
    """A Stripe timestamp (seconds) as a UTC datetime, or None when Stripe left it empty."""
    return datetime.fromtimestamp(value, tz=timezone.utc) if value else None


def _items(sub: dict) -> list[dict]:
    """The subscription's line items: the plan, plus one for extra sites when there are any."""
    return (sub.get("items") or {}).get("data") or []


def monthly_amount_cents(sub: dict) -> int:
    """Return the subscription's recurring charge normalized to one month, in cents."""
    total = 0.0
    for item in _items(sub):
        price = item.get("price") or {}
        recurring = price.get("recurring") or {}
        amount = (price.get("unit_amount") or 0) * (item.get("quantity") or 1)
        count = recurring.get("interval_count") or 1
        interval = recurring.get("interval")
        if interval == "year":
            total += amount / (12 * count)
        elif interval == "month":
            total += amount / count
        elif interval == "week":
            total += amount * 52 / 12 / count
        elif interval == "day":
            total += amount * 365 / 12 / count
    return round(total)


def _period_amount_cents(sub: dict) -> int:
    """What one billing period charges in total across all items, before any discount."""
    return sum(
        ((item.get("price") or {}).get("unit_amount") or 0) * (item.get("quantity") or 1)
        for item in _items(sub)
    )


def _price(sub: dict) -> dict:
    """The plan item's price; a lab's extra-site item is skipped so it never labels the plan."""
    site_prices = _site_price_ids()
    for item in _items(sub):
        price = item.get("price") or {}
        if price.get("id") not in site_prices:
            return price
    return {}


def _interval(sub: dict) -> str | None:
    """The plan's billing interval (``month`` or ``year``), which decides how its price turns into MRR."""
    return (_price(sub).get("recurring") or {}).get("interval")


def is_signup_trial(sub: dict) -> bool:
    """True when the subscription began with a trial.

    A trial added later is free days given to a paying lab to move its
    renewal date, so it is neither a trial signup nor a gap in paying.
    """
    trial_start = sub.get("trial_start")
    return bool(trial_start) and trial_start <= (sub.get("start_date") or sub.get("created") or 0)


def paid_window(sub: dict) -> tuple[datetime, datetime | None] | None:
    """Return when the subscription started and stopped paying, or None if it never paid.

    Paying starts when a signup trial ends (or at the start date otherwise)
    and stops at ``ended_at``. A subscription that ended on or before its
    trial end was a trial that never converted.
    """
    if sub.get("status") in _NON_PAYING_STATUSES:
        return None
    trial_end = _ts(sub.get("trial_end")) if is_signup_trial(sub) else None
    start = trial_end or _ts(sub.get("start_date")) or _ts(sub.get("created"))
    end = _ts(sub.get("ended_at"))
    if start is None or (end is not None and end <= start):
        return None
    return start, end


def _paying_at(window: tuple[datetime, datetime | None] | None, moment: datetime) -> bool:
    """True when ``moment`` falls inside a lab's paying window (start included, end
    excluded; no end means still paying).
    """
    if window is None:
        return False
    start, end = window
    return start <= moment and (end is None or moment < end)


def _month_key(moment: datetime) -> str:
    """The ``YYYY-MM`` label used to group metrics by month."""
    return moment.strftime("%Y-%m")


def _month_ends(now: datetime, months: int) -> list[tuple[str, datetime]]:
    """Return (YYYY-MM, measuring moment) for the last ``months`` months, oldest first.

    Past months are measured at their last second, the current month at ``now``.
    """
    points = []
    for back in range(months - 1, -1, -1):
        year, month = divmod(now.year * 12 + now.month - 1 - back, 12)
        first = datetime(year, month + 1, 1, tzinfo=timezone.utc)
        next_year, next_month = divmod(year * 12 + month + 1, 12)
        next_first = datetime(next_year, next_month + 1, 1, tzinfo=timezone.utc)
        points.append((_month_key(first), min(now, next_first - timedelta(seconds=1))))
    return points


def _cancellation_reason(sub: dict) -> str:
    """Return the customer's stated reason when they gave one, else Stripe's reason."""
    details = sub.get("cancellation_details") or {}
    if details.get("feedback"):
        return details["feedback"]
    if details.get("reason") in ("payment_failed", "payment_disputed"):
        return details["reason"]
    return "no_reason_given"


def _cohort_start(now: datetime) -> datetime:
    """Return the first moment of the oldest trial cohort shown."""
    return datetime.strptime(_month_ends(now, TRIAL_COHORT_MONTHS)[0][0], "%Y-%m").replace(tzinfo=timezone.utc)


def compute_metrics(subscriptions: list[dict], lab_names: dict[str, tuple[str, str]], now: datetime) -> dict:
    """Compute the metrics from plain Stripe subscription dicts.

    ``lab_names`` maps a Stripe customer id to (lab id, lab name). Customers
    with no LabAid lab, such as demo labs or test customers, are left out.
    """
    subs_by_customer: dict[str, list[dict]] = defaultdict(list)
    for sub in subscriptions:
        customer = sub.get("customer")
        if isinstance(customer, dict):
            customer = customer.get("id")
        if customer in lab_names:
            subs_by_customer[customer].append(sub)

    windows = {sub["id"]: paid_window(sub) for subs in subs_by_customer.values() for sub in subs}

    def paying_subs(customer: str, moment: datetime) -> list[dict]:
        return [s for s in subs_by_customer[customer] if _paying_at(windows[s["id"]], moment)]

    def mrr_snapshot(moment: datetime) -> dict[str, int]:
        """Map each customer paying at ``moment`` to its MRR then."""
        snapshot = {}
        for customer in subs_by_customer:
            amount = sum(monthly_amount_cents(s) for s in paying_subs(customer, moment))
            if amount > 0:
                snapshot[customer] = amount
        return snapshot

    current = mrr_snapshot(now)
    paying_now = set(current)
    mrr = sum(current.values())
    paying = len(current)

    # Plan mix of what's paying now.
    plans: dict[tuple[str, str], dict] = {}
    for customer in paying_now:
        for s in paying_subs(customer, now):
            key = (_resolve_plan_tier(_price(s).get("id")), _interval(s) or "unknown")
            plan = plans.setdefault(key, {"plan_tier": key[0], "interval": key[1], "labs": 0, "mrr_cents": 0})
            plan["labs"] += 1
            plan["mrr_cents"] += monthly_amount_cents(s)

    # Month-end trend, with revenue gained and lost since the previous month end.
    trend = []
    previous = None
    for month, moment in _month_ends(now, TREND_MONTHS + 1):
        snapshot = current if moment == now else mrr_snapshot(moment)
        if previous is not None:
            trend.append({
                "month": month,
                "mrr_cents": sum(snapshot.values()),
                "paying_labs": len(snapshot),
                "new_mrr_cents": sum(v for c, v in snapshot.items() if c not in previous),
                "churned_mrr_cents": sum(v for c, v in previous.items() if c not in snapshot),
                "new_labs": len(snapshot.keys() - previous.keys()),
                "churned_labs": len(previous.keys() - snapshot.keys()),
            })
        previous = snapshot

    # Churn over the trailing window, against who was paying at its start.
    start_snapshot = mrr_snapshot(now - timedelta(days=CHURN_WINDOW_DAYS))
    lost = {c: v for c, v in start_snapshot.items() if c not in current}
    start_mrr = sum(start_snapshot.values())
    churn = {
        "window_days": CHURN_WINDOW_DAYS,
        "labs_at_start": len(start_snapshot),
        "churned_labs": len(lost),
        "churned_mrr_cents": sum(lost.values()),
        "new_labs": len(current.keys() - start_snapshot.keys()),
        "new_mrr_cents": sum(v for c, v in current.items() if c not in start_snapshot),
        "logo_churn_rate": (len(lost) / len(start_snapshot) * 100) if start_snapshot else None,
        "revenue_churn_rate": (sum(lost.values()) / start_mrr * 100) if start_mrr else None,
    }

    # Why paying labs left, one reason per lost lab: its last paid subscription's.
    reasons_since = now - timedelta(days=REASONS_WINDOW_DAYS)
    reasons: Counter[str] = Counter()
    for customer, subs in subs_by_customer.items():
        if customer in paying_now:
            continue
        ended = [s for s in subs if windows[s["id"]] and windows[s["id"]][1] and windows[s["id"]][1] >= reasons_since]
        if ended:
            reasons[_cancellation_reason(max(ended, key=lambda s: windows[s["id"]][1]))] += 1

    # Trial cohorts, by the month each customer's first trial started.
    oldest_cohort = _cohort_start(now)
    cohorts: dict[str, dict] = {}
    trials_active = 0
    trials_ending_7d = 0
    for customer, subs in subs_by_customer.items():
        signup_trials = [s for s in subs if is_signup_trial(s)]
        if not signup_trials:
            continue
        first_trial = min(_ts(s["trial_start"]) for s in signup_trials)
        trial_ends = [
            _ts(s["trial_end"]) for s in signup_trials
            if s.get("status") == "trialing" and s.get("trial_end") and _ts(s["trial_end"]) > now
        ]
        in_trial = bool(trial_ends)
        if in_trial:
            trials_active += 1
            if min(trial_ends) <= now + timedelta(days=7):
                trials_ending_7d += 1
        if first_trial < oldest_cohort:
            continue
        month = _month_key(first_trial)
        cohort = cohorts.setdefault(month, {
            "month": month, "started": 0, "converted": 0, "in_trial": 0, "expired": 0, "still_paying": 0,
        })
        cohort["started"] += 1
        if any(windows[s["id"]] and first_trial <= windows[s["id"]][0] <= now for s in subs):
            cohort["converted"] += 1
            if customer in paying_now:
                cohort["still_paying"] += 1
        elif in_trial:
            cohort["in_trial"] += 1
        else:
            cohort["expired"] += 1
    cohort_list = sorted(cohorts.values(), key=lambda c: c["month"], reverse=True)
    for cohort in cohort_list:
        decided = cohort["converted"] + cohort["expired"]
        cohort["conversion_rate"] = (cohort["converted"] / decided * 100) if decided else None
    total_converted = sum(c["converted"] for c in cohort_list)
    total_decided = total_converted + sum(c["expired"] for c in cohort_list)

    # Renewals and revenue at risk among subscriptions paying now.
    renewals = []
    past_due = {"labs": 0, "mrr_cents": 0}
    cancelling = {"labs": 0, "mrr_cents": 0}
    horizon = now + timedelta(days=RENEWAL_WINDOW_DAYS)
    for customer, subs in subs_by_customer.items():
        lab_id, lab_name = lab_names[customer]
        for sub in subs:
            if not _paying_at(windows[sub["id"]], now):
                continue
            will_cancel = bool(sub.get("cancel_at_period_end") or sub.get("cancel_at"))
            if sub.get("status") == "past_due":
                past_due["labs"] += 1
                past_due["mrr_cents"] += monthly_amount_cents(sub)
            if will_cancel:
                cancelling["labs"] += 1
                cancelling["mrr_cents"] += monthly_amount_cents(sub)
            _, period_end = _get_item_period(sub)
            renews_at = _ts(period_end)
            if renews_at and now < renews_at <= horizon:
                renewals.append({
                    "lab_id": lab_id,
                    "lab_name": lab_name,
                    "renews_at": renews_at,
                    "amount_cents": _period_amount_cents(sub),
                    "interval": _interval(sub),
                    "plan_tier": _resolve_plan_tier(_price(sub).get("id")),
                    "payment_method": "invoice" if sub.get("collection_method") == "send_invoice" else "card",
                    "status": effective_status(sub),
                    "will_cancel": will_cancel,
                })
    renewals.sort(key=lambda r: r["renews_at"])

    return {
        "stripe_available": True,
        "generated_at": now,
        "mrr_cents": mrr,
        "arr_cents": mrr * 12,
        "paying_labs": paying,
        "arpa_cents": round(mrr / paying) if paying else 0,
        "plans": sorted(plans.values(), key=lambda p: -p["mrr_cents"]),
        "trend": trend,
        "churn": churn,
        "cancellation_reasons": [{"reason": r, "labs": n} for r, n in reasons.most_common()],
        "at_risk": {"past_due": past_due, "cancelling": cancelling},
        "trials": {
            "active": trials_active,
            "ending_7d": trials_ending_7d,
            "converted": total_converted,
            "expired": total_decided - total_converted,
            "conversion_rate": (total_converted / total_decided * 100) if total_decided else None,
            "cohorts": cohort_list,
        },
        "renewals": renewals,
    }


def _lab_names(db: Session) -> dict[str, tuple[str, str]]:
    """Map each real (non-demo) lab's Stripe customer id to its id and name.

    This is a platform-wide view for super admins only, so it reads every lab.
    """
    rows = (
        db.query(Lab.stripe_customer_id, Lab.id, Lab.name)
        .filter(Lab.stripe_customer_id.isnot(None), Lab.is_demo.is_(False))
        .all()
    )
    return {customer: (str(lab_id), name) for customer, lab_id, name in rows}


def get_billing_metrics(db: Session, refresh: bool = False) -> dict:
    """Return the billing metrics, from cache when fresh.

    When Stripe isn't configured (local dev) or can't be reached, returns
    ``{"stripe_available": False}`` so the page can say so instead of failing.
    """
    cached = _cache.get("metrics")
    if cached and not refresh and time.monotonic() - cached[0] < CACHE_TTL_SECONDS:
        return cached[1]
    if not settings.STRIPE_SECRET_KEY:
        return {"stripe_available": False}
    try:
        client = get_stripe_client()
        subscriptions = [
            sub.to_dict()
            for sub in client.subscriptions.list(params={"status": "all", "limit": 100}).auto_paging_iter()
        ]
    except Exception as e:
        logger.warning("Could not list Stripe subscriptions for billing metrics: %s", type(e).__name__)
        return {"stripe_available": False}
    metrics = compute_metrics(subscriptions, _lab_names(db), datetime.now(timezone.utc))
    _cache["metrics"] = (time.monotonic(), metrics)
    return metrics
