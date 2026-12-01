# Stripe on Render

> Last updated: 2026-12-01

## Current State

Production runs on **Stripe live mode**. The keys were set on Render when LabAid moved off Google Cloud (December 2026). Staging has no Stripe settings yet, so billing is off there until Stripe **test-mode** keys are added.

| Environment | Render service | Stripe mode | Webhook URL |
|-------------|----------------|-------------|-------------|
| Staging | `labaid-staging` | Not configured | — |
| Production | `labaid` | Live | `https://labaid.io/api/stripe/webhook` |

Settings (entered in the Render dashboard, `sync: false` in `render.yaml`, never committed):

| Variable | What it is |
|----------|------------|
| `STRIPE_SECRET_KEY` | API secret key (`sk_live_...` in production, `sk_test_...` on staging) |
| `STRIPE_WEBHOOK_SECRET` | Signing secret of the webhook endpoint that points at this service |
| `STRIPE_PRICE_ID` | Price for the Standard plan |
| `STRIPE_ENTERPRISE_PRICE_ID` | Price for the Enterprise plan |

Stripe keeps test and live mode fully separate: products, prices, webhooks and customers don't carry over between them.

---

## Webhook events

The endpoint must send every event `backend/app/routers/stripe_webhook.py` handles. Nothing checks this automatically any more (the old Terraform parity check was removed with Google Cloud), so when you add a handler, add the event to the endpoint in the Stripe dashboard too.

Handled today:

- `checkout.session.completed`, `checkout.session.async_payment_succeeded`, `checkout.session.async_payment_failed`
- `invoice.paid`, `invoice.payment_succeeded`, `invoice.payment_failed`, `invoice.overdue`, `invoice.marked_uncollectible`, `invoice.sent`, `invoice.upcoming`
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

### Set up Stripe on staging

Use test-mode keys, test-mode prices and a test-mode webhook pointing at the staging address, entered on the `labaid-staging` service.

### Verify

```bash
curl -s https://labaid.io/api/health | python3 -m json.tool
```

Then send a test event from the webhook's page in the Stripe dashboard and confirm it returns 200.
