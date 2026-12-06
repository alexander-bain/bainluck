#!/usr/bin/env bash
set -eu
if [ "$GITHUB_EVENT_NAME" = pull_request ]; then
  HEAD="$PR_HEAD"
  BASE="$(git merge-base "$PR_BASE" "$HEAD")"
else
  HEAD="$GITHUB_SHA"
  BASE="${RESOLVED_BASE:-$(bash .github/scripts/ci-deploy-base.sh "$PUSH_BASE" "$HEAD" || echo "$PUSH_BASE")}"
fi
# A failed API read never admits a label into the fast lane.
if [ "$GITHUB_EVENT_NAME" = pull_request ]; then
  gh api "repos/$GITHUB_REPOSITORY/pulls/$PR_NUMBER" --jq '[.]' > /tmp/live-prs.json || echo '[]' > /tmp/live-prs.json
else
  gh api "repos/$GITHUB_REPOSITORY/commits/$HEAD/pulls" > /tmp/live-prs.json || echo '[]' > /tmp/live-prs.json
fi
python tools/release/live_path.py --base "$BASE" --head "$HEAD" --prs-json /tmp/live-prs.json
