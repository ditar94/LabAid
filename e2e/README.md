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

## Visual regression (`visual/`)

A separate suite, run on every PR to `beta` by `.github/workflows/visual.yml`, that compares how LabAid *looks* on the base branch and on the PR. `visual/run.sh <base checkout> <pr checkout>` seeds one lab (`visual/seed_visual_lab.py`: the demo data plus one user per role), copies the database so both builds show identical rows, starts both builds, records reference screenshots from the base, and compares the PR against them.

It photographs every screen for every role at rest, and the popups and dialogs people open most (`visual/screens.spec.ts`). It covers four setups: bench desktop in Chromium and in Safari, iPad Safari and iPhone Safari. Any changed pixel fails the check. The report (artifact `visual-report`) shows expected, actual and diff for each one. When the changes are intended, the reviewer adds the `visual-change-reviewed` label.

To run it locally you need Postgres with a user that can create databases, the backend's Python dependencies, and Chromium and WebKit for Playwright:

```bash
git worktree add ../labaid-base origin/beta
VISUAL_PG=postgresql://user:pass@localhost:5432 PYTHON=.venv/bin/python e2e/visual/run.sh ../labaid-base .
npx --prefix e2e playwright show-report e2e/visual-work/report
```

Before the comparison, `run.sh` runs `visual/roles.spec.ts` against the PR build: it signs in as each role and checks which menu items and buttons show on every screen (a tech has no Approve button, a lab admin can't edit a fellow admin's email). A failure there fails the check outright. Add a row to it for any button only some roles may use.

It then runs `visual/fit.spec.ts` on iPhone: every screen, for every role and the super admin, must fit the phone with no sideways scrolling, either of the page or of a box on it such as a wide table. A failure there fails the check outright too. New screens go in `LAB_SCREENS` or `SUPER_ADMIN_SCREENS` in `visual/roles.ts`.

When you add a screen or a popup, add it to `screens.spec.ts`. The first run after that reports it as new, which the reviewer approves like any other change.
