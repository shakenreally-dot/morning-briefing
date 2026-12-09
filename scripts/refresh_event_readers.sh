#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
edition="${1:-}"
if [[ -z "$edition" ]]; then
  edition="$(python3 -c 'import json; print(max(x["date"] for x in json.load(open("public/data/issues.json")) if not x.get("preview")))')"
fi

# Keep translation dependencies local to the checkout on the editor's machine.
python_exec=python3
if ! python3 -c 'import ctranslate2, sentencepiece, pymupdf' >/dev/null 2>&1; then
  env_dir=logs/source-translation-env
  if [[ ! -x "$env_dir/bin/python" ]]; then python3 -m venv "$env_dir"; fi
  python_exec="$env_dir/bin/python"
  "$python_exec" -m pip install --disable-pip-version-check -r scripts/translation-requirements.txt
fi
python3 scripts/workbench_features.py --merge-local
python3 scripts/event_topics.py --date "$edition" --refresh
"$python_exec" scripts/source_articles.py --date "$edition" --reports logs/event-report-inputs.json --online --translate
python3 scripts/edition_photos.py --date "$edition"
python3 scripts/feature_readers.py
python3 scripts/check_event_readers.py --date "$edition" --require-daily-fulltext --write-status
