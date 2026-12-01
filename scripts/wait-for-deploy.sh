#!/usr/bin/env bash
# Wait until a Render environment serves a given commit and reports healthy.
#
# Usage: wait-for-deploy.sh <base-url> <commit-sha> [timeout-seconds]
#
# Polls <base-url>/api/health every 15 seconds (WAIT_INTERVAL overrides this,
# for scripts/test-wait-for-deploy.sh). /api/health reports the
# running commit (RENDER_GIT_COMMIT) and an overall status.
#
# A newer commit that only adds docs on top of <commit-sha> counts as this
# commit: docs-only pushes skip the deploy pipeline (and docs-sync.yml moves
# main for them) but Render still redeploys, so the code it runs is the same.
#
# Exit codes:
#   0  the commit (or a docs-only descendant) is live and status is "ok"
#   3  a newer commit with code changes is already live, so a later
#      pipeline run owns this deploy
#   1  timed out
#
# Run it inside a git checkout: telling "newer" from "older" needs history.
set -uo pipefail

base_url="$1"
sha="$2"
timeout="${3:-1200}"
interval="${WAIT_INTERVAL:-15}"

deadline=$((SECONDS + timeout))
last=""
while [ "$SECONDS" -lt "$deadline" ]; do
  # Render answers with an HTML error page while an instance is starting, so
  # anything that isn't JSON just means "not yet".
  body=$(curl -sS --max-time 60 "$base_url/api/health" 2>/dev/null || true)
  status=$(jq -r '.status // empty' <<<"$body" 2>/dev/null || true)
  commit=$(jq -r '.commit // empty' <<<"$body" 2>/dev/null || true)
  last="status=${status:-none} commit=${commit:-none}"

  same_code=false
  if [ "$commit" = "$sha" ]; then
    same_code=true
  elif [ -n "$commit" ]; then
    git cat-file -e "$commit^{commit}" 2>/dev/null || git fetch -q origin "$commit" 2>/dev/null || true
    if git merge-base --is-ancestor "$sha" "$commit" 2>/dev/null; then
      # Same pattern as deploy.yml's paths-ignore and docs-sync.yml.
      code_changes=$(git diff --name-only --no-renames "$sha" "$commit" | grep -vE '^$|\.md$|^docs/|^LICENSE$|^\.gitignore$' || true)
      if [ -n "$code_changes" ]; then
        echo "$base_url is already serving newer commit $commit."
        exit 3
      fi
      same_code=true
    fi
  fi

  if [ "$same_code" = true ] && [ "$status" = "ok" ]; then
    echo "$base_url is serving $sha (live commit $commit) and is healthy."
    exit 0
  fi

  echo "Waiting for $base_url to serve $sha ($last)"
  sleep "$interval"
done

echo "::error::Timed out after ${timeout}s waiting for $base_url to serve $sha ($last)"
exit 1
