# LabAid smoke tests

Browser smoke tests (Playwright, Chromium) that the deploy pipeline runs against staging before it promotes a release to production. They never run against production, because each run creates data.

Each run is self-contained and needs no stored secrets. It signs up a brand-new lab through `/signup` with an email like `smoke+<timestamp>-<random>@example.com` and a random password, then:

| Test | What it checks |
|---|---|
| `auth.spec.ts` | Sign-up lands on the dashboard, and the two-step login (email, then password) works from a fresh browser |
| `inventory.spec.ts` | Adds an antibody and a lot, and sees the lot on the Reagents page after a reload |
| `orders.spec.ts` | Requests an order, sees it listed, cancels it and sees it as Cancelled |
| `storage.spec.ts` | Fills a small storage unit with a long-named kit and opens the vial card for each corner vial, expecting it fully on screen and not covered by the storage window |
| `demo.spec.ts` | `POST /api/demo/try` either assigns a demo lab (the test opens the login link and expects the dashboard) or waitlists when no slot is free (recorded as an annotation, not a failure) |
| `billing.spec.ts` | Starts Stripe Checkout from the Billing page and expects `checkout.stripe.com` with a `cs_test_` session. A live-mode (`cs_live_`) session fails the test and is never loaded. Payment details are never entered |

The tests share one lab and run one at a time, because signup is rate-limited to 3 per minute per IP.

## Running locally

Start the stack (see the main README), for example the backend on port 8000 and `npx vite` in `frontend/`, which proxies `/api` to it. Then:

```bash
cd e2e
npm ci
npx playwright install chromium   # once
BASE_URL=http://localhost:5173 npx playwright test --trace off
```

Options, all environment variables:

- `BASE_URL` (required): the environment to test.
- `SMOKE_SKIP_STRIPE=1`: skip the checkout test. Without Stripe keys on the target the test skips itself with a "Billing is not configured" reason; with keys it must reach a `cs_test_` checkout.
- `SMOKE_SKIP_DEMO=1`: skip the demo test. Locally, with no demo labs provisioned, it passes as waitlisted.
- `PW_CHROMIUM_PATH`: launch an already installed Chromium instead of the one Playwright downloads.

Against staging:

```bash
BASE_URL=https://labaid-staging.onrender.com npx playwright test
```

`npm run typecheck` type-checks the suite; pull-request CI runs it so a broken test is caught before merge.
