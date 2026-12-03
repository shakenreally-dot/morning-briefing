#!/usr/bin/env bash
set -euo pipefail

# Trigger GitHub Actions daily-edition.yml via workflow_dispatch when today's
# Asia/Shanghai edition is not yet live on GitHub Pages.
# Resilient to macOS sleep/wake DNS delays and skips quietly before 08:00 BJT.

OWNER="shakenreally-dot"
REPO="morning-briefing"
WORKFLOW_FILE="daily-edition.yml"
PAGES_INDEX="https://${OWNER}.github.io/${REPO}/data/issues.json"
KEYCHAIN_ACCOUNT="${OWNER}"
KEYCHAIN_SERVICE="morning-briefing-gh-token"

HOUR_NUM="$((10#$(TZ=Asia/Shanghai date '+%H')))"
if [ "$HOUR_NUM" -lt 8 ]; then
  exit 0
fi

TODAY="$(TZ=Asia/Shanghai date '+%Y-%m-%d')"
NOW_STAMP="$(TZ=Asia/Shanghai date '+%Y-%m-%d %H:%M:%S %Z')"

# Wait briefly for DNS/Wi-Fi readiness after macOS wake before calling GitHub API
NET_READY=0
for attempt in 1 2 3 4; do
  if ISSUES_JSON="$(curl -sSfL --max-time 12 "${PAGES_INDEX}?v=$(date +%s)" 2>/dev/null)"; then
    NET_READY=1
    break
  fi
  [ "$attempt" -lt 4 ] && sleep 15
done

if [ "$NET_READY" -eq 0 ]; then
  echo "[$NOW_STAMP] [skip-offline] network/DNS unavailable after retries"
  exit 0
fi

if printf '%s' "$ISSUES_JSON" | python3 -c "import json,sys; ids={x.get('id') for x in json.load(sys.stdin)}; sys.exit(0 if '${TODAY}' in ids else 1)" 2>/dev/null; then
  echo "[$NOW_STAMP] [skip] ${TODAY} already live on GitHub Pages"
  exit 0
fi

if ! GH_TOKEN="$(security find-generic-password -a "$KEYCHAIN_ACCOUNT" -s "$KEYCHAIN_SERVICE" -w 2>/dev/null)"; then
  echo "[$NOW_STAMP] [error] GitHub token not found in macOS Keychain (account=$KEYCHAIN_ACCOUNT, service=$KEYCHAIN_SERVICE)" >&2
  exit 1
fi

if [ -z "$GH_TOKEN" ]; then
  echo "[$NOW_STAMP] [error] GitHub token in macOS Keychain is empty" >&2
  exit 1
fi

RUNS_JSON="$(curl -sSfL --retry 2 --retry-delay 5 --max-time 15 \
  -H "Authorization: Bearer ${GH_TOKEN}" \
  -H "Accept: application/vnd.github+json" \
  "https://api.github.com/repos/${OWNER}/${REPO}/actions/workflows/${WORKFLOW_FILE}/runs?per_page=3")"

if printf '%s' "$RUNS_JSON" | python3 -c "import json,sys; runs=json.load(sys.stdin).get('workflow_runs',[]); sys.exit(0 if any(r.get('status') in ('in_progress','queued','waiting','pending') for r in runs) else 1)" 2>/dev/null; then
  echo "[$NOW_STAMP] [skip] workflow already running"
  exit 0
fi

HTTP_CODE="$(curl -sS --retry 2 --retry-delay 5 -o /tmp/mb_dispatch_resp.txt -w "%{http_code}" --max-time 20 -X POST \
  -H "Authorization: Bearer ${GH_TOKEN}" \
  -H "Accept: application/vnd.github+json" \
  "https://api.github.com/repos/${OWNER}/${REPO}/actions/workflows/${WORKFLOW_FILE}/dispatches" \
  -d '{"ref":"main","inputs":{"window_hours":"36","skip_if_published":"true"}}')"

if [ "$HTTP_CODE" = "204" ]; then
  echo "[$NOW_STAMP] [ok] dispatched ${WORKFLOW_FILE} for ${TODAY}"
  exit 0
fi

echo "[$NOW_STAMP] [error] dispatch failed HTTP ${HTTP_CODE}: $(cat /tmp/mb_dispatch_resp.txt 2>/dev/null || true)" >&2
exit 1
