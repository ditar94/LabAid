# LabAid engineering standards

This is how code gets written, reviewed and shipped in LabAid. It applies to every change, whoever writes it. For how the codebase is laid out and how a request flows through it, see [ARCHITECTURE.md](ARCHITECTURE.md).

## How a change ships

1. **Branch from `beta`, and open the pull request against `beta`.** `beta` is the integration branch, and a merge into `beta` ships to production with no manual step (see [Release pipeline](#release-pipeline)). Anything merged only into `main` is lost at the next release.
2. **Keep pull requests small and focused on one concern.** A refactor, a feature and a dependency bump go in separate PRs. Before you touch a shared file (`main.py`, `models.py`, `schemas.py`, `App.css`, `App.tsx`, `Layout.tsx`, CI workflows, `CLAUDE.md`), check whether another open PR changes it, and coordinate with its owner.
3. **CI must pass.** See [CI gates](#ci-gates). A red check is never merged, and a check is never disabled or skipped to get green.
4. **Three specialist reviews must pass**, using the checklists below: security, architecture and design, and test quality. Each reviewer reads the diff against its own checklist and either approves or lists blocking findings. Every blocking finding is fixed, or answered with a reason the reviewer accepts, before merge.
5. **The owner merges.** Because merging into `beta` now ships to production automatically, these pull requests must have the product owner's explicit OK before they are merged: anything that changes customer-facing legal text (terms, privacy policy), changes pricing or billing, deletes or migrates production data, shuts down infrastructure, or sends email or anything else to customers that they didn't get before.

## Code standards

### Backend (FastAPI, SQLAlchemy)

- **Routers, then services, then models.** Routers handle HTTP concerns: parsing, auth dependencies, status codes, committing the session. Business rules live in `services/`.
- **Tenancy.** Every query on lab-owned data filters by `lab_id`, and that `lab_id` comes from the authenticated user, never from the request. A record that belongs to another lab returns 404. Endpoints a super admin can reach without a lab must handle `lab_id is None` with a clear 4xx, never a 500.
- **Audit.** Every data mutation calls `log_audit()` with before and after snapshots, and passes `is_support_action=is_support(user)` so impersonated actions are marked. Audit rows are never updated or deleted. The one exception is resetting a demo lab, which wipes that sandbox's history.
- **Migrations.** Every schema change has an Alembic migration that chains from the current head and has a working `downgrade()`. Prefer additive changes. A migration that drops or rewrites existing data counts as a production-data change (see step 5 above).
- **Validation at the edge.** Request bodies are Pydantic schemas with constraints (`Field(gt=0)` and so on). Services still enforce state rules, such as which status transitions are allowed.
- **Errors.** Raise `HTTPException` with a message a lab user can act on. Don't catch exceptions you can't handle, and don't log secrets, tokens or personal data such as email addresses.
- **Configuration.** Settings come from `core/config.py` and environment variables. Never commit secrets; the repository is public.

### Frontend (React, TypeScript)

- TypeScript must pass `npx tsc --noEmit -p tsconfig.app.json`, and a PR must not add ESLint errors to the files it changes (CI compares each changed file with `beta`). Don't add `any` to silence errors.
- Server state goes through TanStack Query. Shared reference data comes from `SharedDataContext`.
- Gate features on lab settings (for example `labSettings.storage_enabled`) and on role, both in the UI and on the server. The server check is the one that matters.
- Styles live in `App.css`. Search it for an existing class before adding one, and keep new rules next to related ones.
- Escape or render user text as text. Never use `dangerouslySetInnerHTML` with user data.

### General

- No dead code, debug logging or commented-out blocks. Remove code once nothing calls it, but first check open PRs as well as `beta` for callers.
- Match the naming and structure of the surrounding code.
- Comments explain *why*, not *what*. See [Comments and docstrings](#comments-and-docstrings).

### Comments and docstrings

An engineer new to LabAid should be able to tell what any file, class or function is for, and why it works the way it does, without reading its body or asking anyone.

- **Every file says what it is for.** Python modules open with a docstring. TypeScript files open with a `/** */` comment naming the screen, component or helper set and its job in the lab's workflow.
- **Every class and every module- or class-level function has a docstring** (Python) or a `/** */` comment (TypeScript, including components and hooks). Say what it is for and what a caller needs to know: the lab or business rule behind it, what it returns in the edge cases, side effects (audit rows, emails, Stripe calls), and who may call it. Router handlers' docstrings also become the API docs at `/docs`.
- **Why-comments on anything non-obvious inside a function:** a rule that comes from how labs work, a workaround for a browser, Stripe or Render quirk, an ordering that matters, a guard whose reason isn't visible. If a reviewer would ask "why?", the answer goes in a comment.
- **Don't restate the code.** "Clean product name for parsing." on `_clean_name` tells the reader nothing the name didn't; "Strip trademark symbols and vendor prefixes such as 'CyFlow' so the marker and fluorochrome can be read from what's left" does. Comments such as "# Remove trademark symbols" above an obvious regex add nothing either.
- Exempt: `test_*` functions (their names describe them; test helpers and test modules still need docstrings), dunder methods, nested `Config` classes, small closures nested inside a function, and handlers inside a component (cover them with why-comments where needed).
- **CI enforces it** on everything a PR adds or edits: `python3 scripts/check_docs.py` lists each touched file, class or function with no comment of at least three words. Untouched code isn't checked, so the backlog shrinks as code is edited; `python3 scripts/check_docs.py --all <path>` shows it for backfill. The check can't judge quality, so the design reviewer does (see the checklist below).
- BD and Sysmex barcode parsing may gain comments, but its logic must not change without the owner's OK.
- Don't commit generated files or local artifacts, such as test uploads in `backend/uploads/`, build output or `.env` files.

## Testing standards

- New behavior comes with tests that would fail without the change. Bug fixes come with a regression test.
- Every new endpoint gets a cross-lab test: a user from another lab gets 404 or 403, and list endpoints don't leak other labs' rows (see `backend/tests/test_tenant_isolation.py`). A route that takes a record id fails `test_every_record_route_is_checked_across_labs` until it is added to `CROSS_LAB_REQUESTS`.
- Every new endpoint gets a row in `ROLE_POLICY` (`backend/tests/test_role_matrix.py`) naming the roles it allows. The suite fails until it has one, and fails again if the code's `require_role` and the table disagree, so a reviewer sees every change to who can do what.
- Test role restrictions (an under-privileged role gets 403), invalid input (422 or 400) and invalid state transitions, not only the happy path. Role rules checked inside a handler (rank checks on user management, inline super admin checks) need their own tests, as in `test_user_admin_roles.py`.
- A new screen goes in `LAB_SCREENS` or `SUPER_ADMIN_SCREENS` in `e2e/visual/roles.ts`, so it is photographed and checked for sideways scrolling on a phone. A new table wraps in `.table-scroll mobile-cards` and gives each cell a `data-label`.
- A new button that only some roles may use gets a row in `e2e/visual/roles.spec.ts`, which checks in the browser that each role sees exactly the menu items and buttons it may use.
- Tests are independent of order and don't write into the repository.
- Backend coverage must stay at or above the CI floor (`--cov-fail-under` in `ci.yml`). Raise the floor when coverage goes up; never lower it to get a PR green.

## CI gates

Every pull request into `beta` runs `.github/workflows/ci.yml`:

| Gate | What it checks |
|---|---|
| Backend Tests | pip-audit, destructive-migration check, migrations against Postgres (upgrade, missing-migration check, rollback), model loading, and the pytest suite with a coverage floor |
| Frontend Typecheck | npm audit and `tsc` |
| Docker Build | the production image (root `Dockerfile`) builds |
| Smoke Tests Typecheck | `tsc` over the Playwright smoke suite in `e2e/`, so a broken smoke test is caught before it can block a release |
| Lint and Security Scan | Ruff on the backend (`backend/ruff.toml`), Bandit high-severity findings, comments on every file, class and function the PR touches (`scripts/check_docs.py`), and no new ESLint errors in changed frontend files |
| Secret Scan | gitleaks over the PR's commits |
| Visual Regression | `.github/workflows/visual.yml` runs `e2e/visual/run.sh`: it starts the base branch and the PR side by side on one seeded lab (copied, so both show the same rows and timestamps) and photographs every screen for every role, plus the most used popups and dialogs open (vial cards at the grid edges, receive, new order, documents, supply detail, scan result typed like a USB scanner, the phone menu). It does this on bench desktop in Chromium (Chrome, Edge) and Safari, on iPad Safari and on iPhone Safari. Any changed pixel fails the check. The design reviewer downloads the `visual-report` artifact, looks at every expected/actual/diff, and only then adds the `visual-change-reviewed` label, which turns the check green. A new push takes the label off again, so every new version of the PR gets its own look. A run that couldn't take the base or PR screenshots can't be approved by label. Before the comparison it runs the role checks (`e2e/visual/roles.spec.ts`) on the PR build; if a role sees a button it shouldn't, the check fails and no label can approve it. It also runs the phone width check (`e2e/visual/fit.spec.ts`) on iPhone for every role and the super admin: if any screen is wider than the phone or has a box that scrolls sideways (a wide table), the check fails and no label can approve it. Wide tables become cards on phones (`.mobile-cards` plus a `data-label` on each cell). Super admin screens (Labs, All labs, Demos, Analytics, Support, Search, Users) are photographed too |

A failing dependency audit means a new advisory landed, often with no code change. Fix it in one small dependency PR rather than inside feature PRs.

### Release pipeline

Every push to `beta` (except docs-only pushes) runs `.github/workflows/deploy.yml`, and each stage must pass before the next starts:

| Stage | What it checks |
|---|---|
| Tests, Build Docker image | backend tests with migration checks, frontend typecheck and the production image build. Lint, security scans and the coverage floor run only in PR CI, so code reaches `beta` through pull requests |
| Smoke test staging | Render deploys `beta` to staging on its own. The job waits (up to 20 minutes, since staging sleeps when idle) until staging's `/api/health` reports this commit and status `ok`, then runs the Playwright suite in `e2e/` against it: sign-up and login, adding an antibody and lot, creating and cancelling an order, the demo request, and starting a Stripe test-mode checkout. Sign-up, inventory and orders run twice, in desktop Chromium and in WebKit at iPhone size, because layout bugs on phones and in Safari don't show in desktop Chromium. If staging is serving newer code, before or after the tests run, the newer run takes over and this one stops without promoting |
| Promote to production | moves `main` to the tested commit and tags the release. There is no manual approval; the smoke tests are the gate |
| Verify production | waits until `https://labaid.io/api/health` reports the commit with status `ok`, and `/` loads. Production gets no smoke tests, because they create data. If the check fails or times out, the job pushes the previous release back to `main` (Render redeploys it), opens a GitHub issue assigned to the owner and fails the run, so GitHub emails the owner. It never rolls back over a newer release: if production already runs newer code, the job stops, and the rollback refuses to push if `main` has moved to newer code |

### Task walkthrough

Screenshots catch what changed; they don't catch a flow that is confusing, slow or dead. So the nightly UI sweep (and the reviewer of any PR that changes a flow) also works through real bench tasks on staging the way a tech and a supervisor would: scan a vial (typed as a USB scanner types: fast keystrokes, then Enter), receive an order, open and deplete a vial, count reagents and supplies, request and approve an order, and upload a QC document. They do this on a bench desktop in Chrome and Safari, an iPad and an iPhone, and report anything clipped, dead, slow, confusing or ugly, not only what is broken. Findings go into `labaid-qa/ui-sweep/coverage.md` and are fixed in small PRs.

A rollback restores the old code, not the database. If the failed release ran a migration, the old code may not start against the new schema, so someone must check production after every rollback.

Runs queue rather than cancel each other, so a newer push never interrupts a promotion or rollback. Docs-only pushes skip this pipeline, and `docs-sync.yml` fast-forwards `main` when the only changes are docs. `scripts/test-wait-for-deploy.sh` tests the promote, supersede and wait decisions, and runs in PR CI.

## Review checklists

Reviewers work through their own list and report each finding as **blocking** or **suggestion**, with the file, line and a concrete failure scenario. The same lists are in `.github/pull_request_template.md`, so every PR description starts with them: the author ticks each item or says why it doesn't apply.

### Security

- [ ] Every new or changed query on lab data filters by `lab_id` taken from the authenticated user.
- [ ] Every new endpoint has an auth dependency (`get_current_user` or `require_role`) with the narrowest roles that work.
- [ ] No IDOR: IDs from the request are looked up within the caller's lab, including IDs nested in request bodies (`lot_id`, `antibody_id` and so on).
- [ ] User input reaching SQL, HTML (including emails), file paths, shell commands, redirects or headers is parameterized, escaped or validated.
- [ ] No secrets, tokens, passwords or personal data in code, logs, error messages or test fixtures.
- [ ] Cookies, CORS, CSP and rate limits aren't weakened. Client IPs aren't taken from spoofable headers.
- [ ] File uploads check size and type, and storage keys can't be steered by the client.
- [ ] New dependencies are needed, maintained and pinned. CI workflows don't run unpinned remote scripts, and secrets in workflows are masked and scoped to the jobs that need them.
- [ ] Impersonated (super admin support) actions are marked in the audit log.

### Architecture and design

- [ ] Business logic is in `services/`, and routers stay thin.
- [ ] Every mutation is audited with meaningful before and after snapshots.
- [ ] Migrations chain from the current head, are reversible and don't lose data.
- [ ] The change fits existing patterns (naming, error handling, schemas, React Query keys) rather than adding a parallel way to do the same thing.
- [ ] The scope matches the PR description, there is no unrelated change, and the PR doesn't collide with other open PRs.
- [ ] No dead code, debug leftovers or commented-out code. Nothing deleted is still used on `beta` or in open PRs.
- [ ] Every file, class and function the PR adds or changes says what it is for and why, in words an engineer new to LabAid would understand, and non-obvious logic inside functions has a why-comment. CI checks that the comments exist; the reviewer checks that they explain purpose, the lab rule or quirk behind the code, and edge cases, rather than restating the code. Missing or empty comments are blocking.
- [ ] Feature gates (lab settings, roles) are applied on the server, and in the UI where relevant.
- [ ] Behavior on the current production hosting is unchanged unless the PR says otherwise.
- [ ] Docs (`ARCHITECTURE.md`, this guide, `CLAUDE.md`) are updated when the change alters how things work.
- [ ] A PR that changes the UI includes Playwright screenshots of every screen it changes, at phone width (390px) and desktop width, in Chromium and WebKit (Safari). They show the interactive states too: open popups, menus and dialogs, long names, and empty and full data, including popups near the screen edges. The design reviewer looks at each one before approving; a UI PR without them is blocked.
- [ ] If the Visual Regression check found changed screens, every diff in its report is intended, and nothing else on those screens moved (look at popups and dialogs as well as pages at rest). Only then add the `visual-change-reviewed` label. A change to a screen the PR didn't mean to touch is blocking.

### Test quality

- [ ] New behavior and each bug fix have tests that fail without the change.
- [ ] Tests cover the edges: wrong role, other lab, invalid input, invalid state transition and empty data.
- [ ] Assertions check outcomes (response body, database state, audit rows), not just status codes.
- [ ] Tests are deterministic: no reliance on wall-clock timing, ordering or network access. External services are faked.
- [ ] Tests don't write into the repository or leak state between tests.
- [ ] Removing any guard the PR adds (lab filter, role check, status check, audit call) makes a test fail.
- [ ] Coverage stays above the CI floor, and the full suite passes locally and in CI.
- [ ] If the PR changes a flow the smoke suite covers (`e2e/tests`: signup, inventory, orders, demo, billing), the specs are updated and pass against staging in both projects, desktop Chromium and iPhone WebKit (`BASE_URL=https://labaid-staging.onrender.com npx playwright test` in `e2e/`). They only run after merge, so a stale spec blocks every release.
