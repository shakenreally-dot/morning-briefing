#!/usr/bin/env bash
set -euo pipefail

export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR"

mkdir -p logs
echo "=== [$(date '+%Y-%m-%d %H:%M:%S %z')] Starting Daily Edition Build ==="

# 1. Refresh A-share / US / HK yesterday closes (with holiday/weekend detection) & LMArena leaderboards
python3 scripts/fetch_market_and_arena.py

# 2. Run automated 24-source ingestion + LLM Chinese editorial desk + localized photos
python3 scripts/daily_pipeline.py "$@"

# 3. Build static broadsheet bundle to dist/
npm run build

# 4. Optional auto-push to remote git repo (triggers Cloudflare Pages / GitHub Pages)
if [ "${AUTO_GIT_PUSH:-0}" = "1" ] && [ -d .git ]; then
  git add public/data public/media
  if ! git diff --cached --quiet; then
    git commit -m "edition: auto-publish $(date '+%Y-%m-%d')"
    git push
  fi
fi

echo "=== [$(date '+%Y-%m-%d %H:%M:%S %z')] Daily Edition Build Completed ==="
