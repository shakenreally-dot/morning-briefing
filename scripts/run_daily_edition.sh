#!/usr/bin/env bash
set -euo pipefail

export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR"

mkdir -p logs
echo "=== [$(date '+%Y-%m-%d %H:%M:%S %z')] Starting Daily Edition Build ==="

# 1. Refresh A-share / US / HK yesterday closes (with holiday/weekend detection)
python3 scripts/fetch_market_and_arena.py --market-only

# 2. Run automated 24-source ingestion + LLM Chinese editorial desk + localized photos
python3 scripts/daily_pipeline.py "$@"

edition_date="$(python3 - "$@" <<'PY'
import argparse
import json
import sys

parser = argparse.ArgumentParser(add_help=False)
parser.add_argument("--preview", action="store_true")
parser.add_argument("--issue-date")
options, _ = parser.parse_known_args(sys.argv[1:])
if not options.preview:
    with open("public/data/issues.json", encoding="utf-8") as stream:
        latest = next(item for item in json.load(stream) if not item["preview"])
    print(options.issue_date or latest["date"])
PY
)"
if [ -n "$edition_date" ]; then
  python3 scripts/daily_reading.py --date "$edition_date"
  python3 scripts/broker_mornings.py --date "$edition_date"
fi
npm run refresh-features
if [[ -n "$edition_date" ]]; then
  bash scripts/refresh_event_readers.sh "$edition_date"
fi

# 3. Build static broadsheet bundle to dist/
npm run build

# 4. Optional auto-push to remote git repo (triggers Cloudflare Pages / GitHub Pages)
if [ "${AUTO_GIT_PUSH:-0}" = "1" ] && [ -d .git ]; then
  git add public/data public/media data/source-articles.json.gz
  if ! git diff --cached --quiet; then
    git commit -m "edition: auto-publish $(date '+%Y-%m-%d')"
    git push
  fi
fi

echo "=== [$(date '+%Y-%m-%d %H:%M:%S %z')] Daily Edition Build Completed ==="
