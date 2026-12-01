#!/usr/bin/env bash
# Tests for wait-for-deploy.sh, whose exit code decides whether the deploy
# pipeline promotes a commit to production and whether it rolls production back.
#
# Each case builds a throwaway git history, replaces curl with a stub that
# returns a fixed /api/health body, and checks the script's exit code.
#
# Usage: scripts/test-wait-for-deploy.sh   (run from anywhere; needs git and jq)
set -uo pipefail

script="$(cd "$(dirname "$0")" && pwd)/wait-for-deploy.sh"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# curl stub: prints whatever the test last wrote to $work/health.
mkdir "$work/bin"
cat >"$work/bin/curl" <<'STUB'
#!/usr/bin/env bash
cat "$HEALTH_FILE"
STUB
chmod +x "$work/bin/curl"
export PATH="$work/bin:$PATH" HEALTH_FILE="$work/health" WAIT_INTERVAL=0

# History: base -> tested -> docs-only -> code
repo="$work/repo"
git init -q "$repo"
cd "$repo" || exit 1
git config user.email test@example.com
git config user.name test
commit() { mkdir -p "$(dirname "$1")"; echo "$RANDOM" >>"$1"; git add -A; git commit -qm "$1"; git rev-parse HEAD; }
base=$(commit app.py)
tested=$(commit backend/app/main.py)
# Not a .md file, so only the docs/ rule makes it docs.
docs=$(commit docs/images/pipeline.svg)
code=$(commit frontend/src/App.tsx)
# A docs path after code: still newer code relative to the tested commit.
docs_after_code=$(commit README.md)

failures=0
check() {
  local name="$1" expected="$2" body="$3" sha="$4"
  printf '%s' "$body" >"$HEALTH_FILE"
  local actual=0
  "$script" https://example.test "$sha" 2 >/dev/null 2>&1 || actual=$?
  if [ "$actual" -eq "$expected" ]; then
    echo "ok   $name"
  else
    echo "FAIL $name: expected exit $expected, got $actual"
    failures=$((failures + 1))
  fi
}
health() { printf '{"status":"%s","checks":{},"commit":%s}' "$1" "$2"; }

check "same commit, healthy"                  0 "$(health ok "\"$tested\"")"          "$tested"
check "docs-only descendant counts as same"   0 "$(health ok "\"$docs\"")"            "$tested"
check "newer code is superseded"              3 "$(health ok "\"$code\"")"            "$tested"
check "docs on top of newer code superseded"  3 "$(health ok "\"$docs_after_code\"")" "$tested"
check "newer code superseded even if degraded" 3 "$(health degraded "\"$code\"")"     "$tested"
check "older commit keeps waiting"            1 "$(health ok "\"$base\"")"            "$tested"
check "same commit but degraded waits"        1 "$(health degraded "\"$tested\"")"    "$tested"
check "no commit reported waits"              1 "$(health ok null)"                   "$tested"
check "HTML error page waits"                 1 "<html>502 Bad Gateway</html>"        "$tested"
check "unknown commit waits"                  1 "$(health ok '"0123456789abcdef0123456789abcdef01234567"')" "$tested"

if [ "$failures" -gt 0 ]; then
  echo "$failures case(s) failed"
  exit 1
fi
echo "All cases passed"
