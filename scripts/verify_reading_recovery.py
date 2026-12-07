"""Verify the shared retry code and aggregate route status against the configured service."""
import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

import daily_pipeline as pipeline
import daily_reading as reading


config = pipeline.detect_llm_config()
assert config
base, key, spec = config
first = spec.split(",")[0].strip()
known_retired = {"baidu/ernie-5.5-flash-preview:free", "nvidia/nemotron-3-ultra-550b-a55b:free"}
first_confirmed = first if first in known_retired else "configured-first-slot"
print("ROUTE", json.dumps({"first_matches_public_slug": first_confirmed}), flush=True)
if urlsplit(base).hostname == "openrouter.ai":
    req = Request(base + "/key", headers={"User-Agent": "MorningBriefing-Cloud-Diagnostic"})
    req.add_unredirected_header("Authorization", "Bearer " + key)
    try:
        with urlopen(req, timeout=12) as response:
            data = json.loads(response.read(1_000_000)).get("data", {})
            quota = data.get("free_model_daily_requests") or {}
        print("QUOTA", json.dumps({name: quota.get(name) for name in ("limit", "used", "remaining")
                                   if isinstance(quota.get(name), int)}), flush=True)
    except HTTPError as error:
        print("QUOTA", json.dumps({"http": error.code}), flush=True)
    except (OSError, ValueError, TypeError, AttributeError) as error:
        print("QUOTA", json.dumps({"error": type(error).__name__}), flush=True)

public = Path(__file__).resolve().parents[1] / "public" / "data"
edition = reading.load_edition(public, "2026-12-07")
story = next(row for row in edition["events"] if row["id"] == "2a85c7e34ed3dd7f")
pack = reading.source_pack(public, "2026-12-07", story)
assert pack
original_open = pipeline.urlopen
posts = []

def counted_open(req, **overrides):
    if req.get_method() != "POST":
        return original_open(req, **overrides)
    try:
        resp = original_open(req, **overrides)
    except HTTPError as error:
        posts.append(error.code)
        raise
    posts.append(resp.status)
    return resp

pipeline.urlopen = counted_open
for phase in ("first", "same_job_next_batch"):
    unhealthy = []
    result = pipeline.call_llm_json(config, reading.WRITE_SYSTEM,
                                    json.dumps({story["id"]: {"title": story["title"], "published":
                                               story["published"], "evidence": pack}}, ensure_ascii=False),
                                    timeout=20, on_unavailable=lambda status, retry_after: unhealthy.append(
                                        {"status": status, "retry_after_seconds": round(retry_after)
                                         if retry_after is not None else None}))
    print("VERIFY", json.dumps({"phase": phase, "posts": posts.copy(), "has_articles": isinstance(result, dict)
                                 and isinstance(result.get("articles"), list), "unavailable": unhealthy}), flush=True)
    posts.clear()
