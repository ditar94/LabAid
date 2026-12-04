## Why

<!-- The problem or request this solves. -->

## Changes

<!-- What changed, in plain words. Note any migration and its down_revision. -->

## Tests

<!-- What the tests cover, and which guards you removed to check that a test fails. -->

## Review checklist

From `docs/ENGINEERING.md`. Tick each item, or write why it doesn't apply.

#### Security

- [ ] Every new or changed query on lab data filters by `lab_id` taken from the authenticated user.
- [ ] Every new endpoint has an auth dependency (`get_current_user` or `require_role`) with the narrowest roles that work.
- [ ] No IDOR: IDs from the request are looked up within the caller's lab, including IDs nested in request bodies (`lot_id`, `antibody_id` and so on).
- [ ] User input reaching SQL, HTML (including emails), file paths, shell commands, redirects or headers is parameterized, escaped or validated.
- [ ] No secrets, tokens, passwords or personal data in code, logs, error messages or test fixtures.
- [ ] Cookies, CORS, CSP and rate limits aren't weakened. Client IPs aren't taken from spoofable headers.
- [ ] File uploads check size and type, and storage keys can't be steered by the client.
- [ ] New dependencies are needed, maintained and pinned. CI workflows don't run unpinned remote scripts, and secrets in workflows are masked and scoped to the jobs that need them.
- [ ] Impersonated (super admin support) actions are marked in the audit log.

#### Architecture and design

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

#### Test quality

- [ ] New behavior and each bug fix have tests that fail without the change.
- [ ] Tests cover the edges: wrong role, other lab, invalid input, invalid state transition and empty data.
- [ ] Assertions check outcomes (response body, database state, audit rows), not just status codes.
- [ ] Tests are deterministic: no reliance on wall-clock timing, ordering or network access. External services are faked.
- [ ] Tests don't write into the repository or leak state between tests.
- [ ] Removing any guard the PR adds (lab filter, role check, status check, audit call) makes a test fail.
- [ ] Coverage stays above the CI floor, and the full suite passes locally and in CI.
- [ ] If the PR changes a flow the smoke suite covers (`e2e/tests`: signup, inventory, orders, demo, billing), the specs are updated and pass against staging in both projects, desktop Chromium and iPhone WebKit (`BASE_URL=https://labaid-staging.onrender.com npx playwright test` in `e2e/`). They only run after merge, so a stale spec blocks every release.
