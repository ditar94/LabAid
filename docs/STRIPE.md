# Stripe on Render

> Last updated: 2026-12-04

## Current State

Production runs on **Stripe live mode**. The keys were set on Render when LabAid moved off Google Cloud (December 2026). Staging runs on **Stripe test mode** (set up December 2026), so checkout can be tested there with Stripe's test cards and the `billing.spec.ts` smoke test runs on every release.

| Environment | Render service | Stripe mode | Webhook URL |
|-------------|----------------|-------------|-------------|
| Staging | `labaid-staging` | Test | `https://labaid-staging.onrender.com/api/stripe/webhook` |
| Production | `labaid` | Live | `https://labaid.io/api/stripe/webhook` |

Settings (entered in the Render dashboard, `sync: false` in `render.yaml`, never committed):

| Variable | What it is |
|----------|------------|
| `STRIPE_SECRET_KEY` | API secret key (`sk_live_...` in production, `sk_test_...` on staging) |
| `STRIPE_WEBHOOK_SECRET` | Signing secret of the webhook endpoint that points at this service |
| `STRIPE_PRICE_ID` | Price for the Standard plan, billed yearly |
| `STRIPE_MONTHLY_PRICE_ID` | Price for the Standard plan, billed monthly (card only) |
| `STRIPE_ENTERPRISE_PRICE_ID` | Price for the Enterprise plan |

Stripe keeps test and live mode fully separate: products, prices, webhooks and customers don't carry over between them.

## Plans and prices

| Plan | Price | Lookup key | How it can be paid |
|------|-------|------------|--------------------|
| Standard, yearly | $2,400/yr | `standard_annual` | Card or invoice |
| Standard, monthly | $249/mo | `standard_monthly` | Card only |
| Enterprise | $5,400/yr | `enterprise_annual` | Card or invoice |
| Extra site, yearly | $1,800/yr each | `site_annual` | Added to the paying lab's subscription |
| Extra site, monthly | $186.75/mo each | `site_monthly` | Added to a monthly subscription |

Both Standard prices sit on the "LabAid Standard" product. Monthly is card only because a net-30 invoice every month would overlap the next one, so `switch_to_invoice` refuses a monthly subscription; the lab switches to yearly first (Billing page, "Switch to yearly"), which charges the yearly price at once less credit for the unused month. An Enterprise upgrade from monthly works the same way: the interval changes, so the period restarts and the full year is charged less the credit. Trials start on the yearly Standard price, and a trial converted to invoice billing is moved onto the price of the plan the lab chose.

**Extra sites.** A lab admin can add up to two sister sites (Settings, "Add a site"); a fourth site needs an Enterprise quote. Each site is its own lab with `labs.billed_with_lab_id` pointing at the paying lab, and follows that lab's billing status (middleware, bootstrap and the Billing page all read the payer). The payer's subscription carries one "LabAid Extra Site" item whose quantity is the number of sites (`stripe_service.sync_site_items`), at the price matching the plan's interval. A paid subscription is billed for a new site at once, prorated to renewal (`always_invoice`; a declined card refuses the site); a trial adds the item free so it is billed at conversion; a deleted site is credited. Checkout and new invoice subscriptions include the item, and switching to yearly moves it too. `_get_subscription_item_and_price` always returns the plan item, never the site item. Sites take the payer's plan tier at creation and whenever it changes (`sync_sites_plan_tier`), and a lab that still pays for sites can't be deleted. Env: `STRIPE_SITE_PRICE_ID`, `STRIPE_SITE_MONTHLY_PRICE_ID`.

The app's displayed prices live in `frontend/src/utils/pricing.ts`; `frontend/pricing.html` has its own copy. Change them together with the Stripe prices. Prices can't be edited in Stripe, so a price change means a new price (move the lookup key with `transfer_lookup_key`), new `STRIPE_*_PRICE_ID` values on both Render services, and then archiving the old price. Existing subscriptions keep their old price until they are moved.

---

## Webhook events

The endpoint must send every event `backend/app/routers/stripe_webhook.py` handles. Nothing checks this automatically any more (the old Terraform parity check was removed with Google Cloud), so when you add a handler, add the event to the endpoint in the Stripe dashboard too.

Handled today:

- `checkout.session.completed`, `checkout.session.async_payment_succeeded`, `checkout.session.async_payment_failed`
- `invoice.created`, `invoice.paid`, `invoice.payment_succeeded`, `invoice.payment_failed`, `invoice.overdue`, `invoice.marked_uncollectible`, `invoice.sent`, `invoice.upcoming`
- `customer.subscription.created`, `customer.subscription.updated`, `customer.subscription.deleted`, `customer.subscription.trial_will_end`
- `customer.updated`, `charge.dispute.created`

---

## Common tasks

### Rotate a key or change a price

1. Create the new key or price in the Stripe dashboard (in the right mode).
2. In Render, open the service → **Environment**, update the variable and save. Render redeploys with the new value.
3. Check `https://labaid.io/api/health`, then open a checkout as the super admin to confirm the price.

### Add or move the webhook endpoint

1. In Stripe → **Developers → Webhooks**, add an endpoint at `https://<site>/api/stripe/webhook` with the events above.
2. Copy its signing secret into `STRIPE_WEBHOOK_SECRET` on the matching Render service.
3. Delete endpoints that point at addresses no longer served, so Stripe stops retrying them. Changing an existing endpoint's URL keeps its signing secret.

### Stripe on staging

Staging uses its own test-mode objects, entered on the `labaid-staging` service: the products "LabAid Standard" ($2,400/yr and $249/mo) and "LabAid Enterprise" ($5,400/yr), a webhook at the staging address with the events above, and a default Customer Portal configuration matching production's (payment method, invoice history, email/address/tax ID updates, cancel at period end, no plan switching). If any of these is recreated, update the matching staging variable.

Checkout's card form sits behind a captcha, so automated checks stop at the `cs_test_` checkout page. To exercise the webhook end to end, create a subscription in test mode for a staging lab's Stripe customer (card `pm_card_visa`) and confirm its events show as delivered.

### How a lab's billing status moves

Verified end to end on December 2, 2026 with Stripe test clocks (real Stripe events replayed into a local LabAid) and on staging:

| What happens in Stripe | Lab status | Writes allowed |
|------------------------|------------|----------------|
| Signup creates a 7-day trial subscription, no card | `trial` | Yes |
| Trial ends with no card (Stripe cancels it) | `cancelled`, reason `trial_expired` | No |
| Checkout completes (old trial subscription is cancelled) | `active` | Yes |
| Card renewal paid | `active`, new period end | Yes |
| Card renewal fails | `past_due` while Stripe retries (up to about a month) | Yes |
| All retries fail (Stripe cancels) | `cancelled`, reason `payment_failed` | No |
| Customer cancels in the portal | `active` with `cancel_at_period_end`, then `cancelled` at period end | Yes, then No |
| Trial or cancelled lab chooses invoice billing | `invoice_pending` | Yes |
| Invoice paid (or marked paid for a check) | `active` | Yes |
| Invoice renewal sent | `invoice_pending` | Yes |
| Invoice past its 30-day due date | `past_due` (reminders don't change it) | Yes |
| Invoice never paid (Stripe cancels) | `cancelled`, reason `invoice_uncollectible`; invoice billing then needs a super admin to clear the block | No |
| Enterprise upgrade | Card is charged the prorated difference at once (refused if the card declines); invoice labs get the invoice by email | Yes |
| Monthly renewal paid or failed | Same as a card renewal, every month | Yes |
| Monthly lab switches to yearly | Card is charged the yearly price less the unused month at once (refused if the card declines); the period restarts | Yes |
| Free days added to a paid subscription (renewal pushed later) | `active`; the period end moves to the new renewal date. Stripe reports these days as a trial, but only signup trials are set to cancel when they end, so LabAid reads a trial that ends by invoicing as paid time (`effective_status`) | Yes |
| Super admin suspends the lab (Labs page) | Unchanged; `suspended_by_admin` keeps it read-only whatever Stripe says, and lifting it restores only what billing allows (a cancelled lab stays read-only) | No |

Invoice labs pay on Stripe's hosted invoice page by card or ACH bank debit (set per subscription, so card Checkout is unchanged). Invoices only mention paying by check when `STRIPE_CHECK_ADDRESS` is set; the `invoice.created` handler copies the current footer onto each renewal draft, so setting the address later reaches the next renewal without touching existing subscriptions.

### Billing support cases

Super admins handle these from **Labs → Billing** on the lab's row (`components/LabBillingPanel.tsx`, `routers/billing_support.py`, `services/billing_support_service.py`). Every action changes Stripe, never `Lab.billing_status` directly, then reads the subscription back so the page updates before the webhook lands. Each is audited with the super admin's name. Verified in test mode on December 4, 2026, including a test clock run past the end of pushed free days.

| Case | What it does in Stripe | Effect on access and renewals |
|------|------------------------|-------------------------------|
| Paid by check or wire | Marks the open invoice paid out of band, with the method and reference in its metadata | Lab turns `active` (also from `past_due`). Renewal date unchanged |
| Move the renewal later | Sets `trial_end` to the new date with `proration_behavior: none` and `end_behavior: create_invoice` (Stripe won't take a new `billing_cycle_anchor` on a running subscription) | Lab stays `active` through the free days; on the new date the card is charged or an invoice is sent for the full price, and later renewals follow that date. Can't move a renewal earlier, and at most a year at a time |
| Extend a trial | Moves `trial_end` of the signup trial (Labs page trial date, up to 90 days ahead) | Still a trial; it ends as usual if no plan is chosen. An expired trial is cancelled and needs a restart |
| Undo a scheduled cancellation | `cancel_at_period_end: false` | Renewal date unchanged |
| Cancel | At period end, or now | Now: read-only at once. Nothing is refunded automatically |
| Restart a cancelled lab | New yearly invoice subscription (Stripe can't revive a cancelled one); either emails the invoice or records a check/wire against it without emailing | New renewal a year from today. Unpaid: `invoice_pending` with 30 days to pay. Paid: `active` |
| Account credit | Negative customer balance transaction | Taken off the next invoices automatically |
| Refund | Full or partial refund of a card or bank payment | Access and renewal unchanged; cancel separately if the lab is leaving |

Refunds and credits made in the Stripe dashboard instead don't appear in LabAid's audit log, because no webhook for them is subscribed.

To repeat the time-based checks, create the customer on a test clock (`test_clock=` on customer create) before the lab's trial subscription, then advance the clock. Test clocks can't be attached to an existing customer.

### Verify

```bash
curl -s https://labaid.io/api/health | python3 -m json.tool
```

Then send a test event from the webhook's page in the Stripe dashboard and confirm it returns 200.
