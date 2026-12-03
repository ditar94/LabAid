#!/usr/bin/env bash
# Visual regression: photograph the base build and the PR build on identical
# data and report every pixel that changed.
#
#   e2e/visual/run.sh <base checkout> <pr checkout>
#
# Each checkout is a LabAid repo root whose frontend/dist is built (the script
# builds it if missing). Environment:
#   VISUAL_PG   Postgres server URL without a database name, with rights to
#               create databases (default postgresql://labaid:labaid@localhost:5432)
#   PYTHON      Python with backend/requirements.txt installed (default python3)
# Exit status is Playwright's: non-zero when a role check fails, or when any
# screenshot differs, is new, or couldn't be taken.
set -euo pipefail

BASE_SRC=$(cd "$1" && pwd)
HEAD_SRC=$(cd "$2" && pwd)
PG=${VISUAL_PG:-postgresql://labaid:labaid@localhost:5432}
PYTHON=${PYTHON:-python3}
HERE=$(cd "$(dirname "$0")" && pwd)
WORK=${VISUAL_WORK:-$HEAD_SRC/e2e/visual-work}
BASE_PORT=8101
HEAD_PORT=8102
rm -rf "$WORK"; mkdir -p "$WORK"
# Only these throwaway local servers use this key.
export SECRET_KEY=visual-regression-local-only

psql_admin() { psql "$PG/postgres" -v ON_ERROR_STOP=1 -q -c "$1"; }

build_frontend() {
  if [ ! -f "$1/frontend/dist/index.html" ]; then
    (cd "$1/frontend" && npm ci --no-audit --no-fund && npm run build)
  fi
}

migrate() {  # <checkout> <database>
  (cd "$1/backend" && DATABASE_URL="$PG/$2" "$PYTHON" -m alembic upgrade head)
}

serve() {  # <checkout> <database> <port>
  (cd "$1/backend" && DATABASE_URL="$PG/$2" \
    FRONTEND_DIST_DIR="$1/frontend/dist" \
    exec "$PYTHON" -m uvicorn app.main:app --host 127.0.0.1 --port "$3" >"$WORK/server-$3.log" 2>&1) &
  for _ in $(seq 1 60); do
    curl -sf "http://127.0.0.1:$3/api/health" >/dev/null && return 0
    sleep 1
  done
  echo "Server on port $3 didn't start:"; cat "$WORK/server-$3.log"; return 1
}

trap 'kill $(jobs -p) 2>/dev/null || true' EXIT

build_frontend "$BASE_SRC"
build_frontend "$HEAD_SRC"

# Seed the base database once, then copy it for the PR, so both builds show
# the same rows and timestamps. The PR's migrations then run on the copy: a PR
# check runs on the merge with base, so it has every base migration.
psql_admin "DROP DATABASE IF EXISTS visual_base"
psql_admin "DROP DATABASE IF EXISTS visual_head"
psql_admin "CREATE DATABASE visual_base"
migrate "$BASE_SRC" visual_base
(cd "$BASE_SRC/backend" && PYTHONPATH=. DATABASE_URL="$PG/visual_base" "$PYTHON" "$HERE/seed_visual_lab.py")
psql_admin "CREATE DATABASE visual_head TEMPLATE visual_base"
migrate "$HEAD_SRC" visual_head

serve "$BASE_SRC" visual_base $BASE_PORT
serve "$HEAD_SRC" visual_head $HEAD_PORT

cd "$HERE/.."
export VISUAL_BASELINE_DIR="$WORK/baseline"
export VISUAL_FONT_CACHE="$WORK/fonts"
# Reference screenshots from the base build. A failure here only means a
# state couldn't be reached on base (say, a new button); the PR run reports
# those as new screenshots.
VISUAL_URL="http://127.0.0.1:$BASE_PORT" VISUAL_OUTPUT_DIR="$WORK/base-results" VISUAL_REPORT_DIR="$WORK/base-report" \
  VISUAL_AUTH_DIR="$WORK/auth-base" npx playwright test -c visual/playwright.config.ts --update-snapshots=all --reporter=line || true

# Which buttons each role sees, on the PR build. This runs before the
# comparison so a failure leaves no report and the label can't approve it.
if ! VISUAL_SUITE=roles VISUAL_URL="http://127.0.0.1:$HEAD_PORT" VISUAL_OUTPUT_DIR="$WORK/role-results" \
  VISUAL_REPORT_DIR="$WORK/role-report" VISUAL_AUTH_DIR="$WORK/auth-head" \
  npx playwright test -c visual/playwright.config.ts --project=desktop-chromium --reporter=line; then
  echo "::error::Role checks failed: a role sees a button it shouldn't, or misses one it should (e2e/visual/roles.spec.ts)."
  exit 1
fi

# Every screen fits a phone without sideways scrolling, on the PR build.
if ! VISUAL_SUITE=fit VISUAL_URL="http://127.0.0.1:$HEAD_PORT" VISUAL_OUTPUT_DIR="$WORK/fit-results" \
  VISUAL_REPORT_DIR="$WORK/fit-report" VISUAL_AUTH_DIR="$WORK/auth-head" \
  npx playwright test -c visual/playwright.config.ts --project=iphone-safari --reporter=line; then
  echo "::error::A screen scrolls sideways on a phone. Make wide tables phone cards (e2e/visual/fit.spec.ts)."
  exit 1
fi

VISUAL_URL="http://127.0.0.1:$HEAD_PORT" VISUAL_OUTPUT_DIR="$WORK/results" VISUAL_REPORT_DIR="$WORK/report" \
  VISUAL_AUTH_DIR="$WORK/auth-head" npx playwright test -c visual/playwright.config.ts --update-snapshots=none
