"""Check the configured editorial API only, without printing credentials or article prose."""
from collections import Counter
import contextlib
import io
import json
from pathlib import Path
import re
import sys
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

import daily_pipeline as pipeline
import daily_reading as reading

config = pipeline.detect_llm_config()
assert config
base, key, spec = config
configured = [slot.strip() for slot in spec.split(",") if slot.strip()]
assert configured
router = urlsplit(base).hostname == "openrouter.ai"

def response_error(error):
    try:
        raw = json.loads(error.read(20_000))
    except (ValueError, OSError):
        return ["non_json_error"]
    obj = raw.get("error") if isinstance(raw, dict) else None
    if not isinstance(obj, dict):
        return ["unrecognized_error_schema"]
    metadata = obj.get("metadata")
    message = " ".join([str(obj.get("message", "")), str(metadata or "")]).casefold()
    patterns = {
        "account_daily_quota": r"daily|per.day|requests per (?:day|minute)|free-models-per",
        "upstream_throttle": r"provider returned error|upstream|temporarily rate-limited",
        "no_endpoints": r"no endpoints|no available providers|no providers",
        "invalid_model": r"not a valid model|model not found|no such model|unknown model",
        "routing_policy": r"data policy|privacy policy|data collection|zero data retention",
        "auth": r"invalid (?:api key|token)|authentication|unauthorized",
    }
    return [key for key, pattern in patterns.items() if re.search(pattern, message)] or ["unclassified"]

catalog = {}
req = Request(base + "/models", headers={"User-Agent": "MorningBriefing-Cloud-Diagnostic"})
req.add_unredirected_header("Authorization", "Bearer " + key)
try:
    with urlopen(req, timeout=12) as response:
        listed = json.loads(response.read(2_000_000)).get("data", [])
        catalog = {row["id"]: row for row in listed if isinstance(row, dict) and isinstance(row.get("id"), str)}
    print("CATALOG", json.dumps({
        "router": router, "model_count": len(catalog),
        "configured_in_catalog": [slot in catalog for slot in configured],
        "configured_count": len(configured),
    }), flush=True)
except HTTPError as error:
    print("CATALOG", json.dumps({"router": router, "http": error.code, "details": response_error(error)}), flush=True)
except (OSError, ValueError, AttributeError) as error:
    print("CATALOG", json.dumps({"router": router, "result": type(error).__name__}), flush=True)

root = Path(__file__).resolve().parents[1] / "public" / "data"
edition = reading.load_edition(root, "2026-12-07")
story = next(row for row in edition["events"] if row["id"] == "2a85c7e34ed3dd7f")
pack = reading.source_pack(root, "2026-12-07", story)
assert pack
options = configured[:3]
if router:
    options.append("openrouter/free")
    fresh_free = [slot for slot in (
        "google/gemma-4-26b-a4b-it:free",
        "qwen/qwen3-next-80b-a3b-instruct:free",
        "arcee-ai/trinity-large-preview:free",
        "openai/gpt-oss-120b:free",
        "deepseek/deepseek-r1-0528:free",
    ) if slot in catalog and slot not in options]
    options.extend(fresh_free[:2])

messages = [{"role": "system", "content": '仅返回 {"articles":[]} 或含一条简短导读的同一结构。'},
            {"role": "user", "content": json.dumps({"id": story["id"], "source": pack[0]["text"][:550]}, ensure_ascii=False)}]
working = None
for slot, model in enumerate(dict.fromkeys(options), 1):
    req = Request(base + "/chat/completions", data=json.dumps({
        "model": model, "messages": messages, "temperature": 0.2, "max_tokens": 500,
    }).encode(), headers={"Content-Type": "application/json", "User-Agent": "MorningBriefing-Cloud-Diagnostic"})
    req.add_unredirected_header("Authorization", "Bearer " + key)
    state = {"slot": slot, "kind": ("configured" if model in configured else "free-router"
                                   if model == "openrouter/free" else "public-free-alternative"),
             "listed": model in catalog}
    try:
        with urlopen(req, timeout=17) as response:
            payload = json.loads(response.read(40_000))
        choice = payload["choices"][0]
        raw = choice["message"]["content"]
        parsed = pipeline._extract_json_object(raw)
        has_articles = isinstance(parsed, dict) and isinstance(parsed.get("articles"), list)
        state.update({"http": 200, "articles_array": has_articles})
        if has_articles and working is None:
            working = model
    except HTTPError as error:
        state.update({"http":error.code, "details":response_error(error),
                      "retry_after_present":bool(error.headers.get("Retry-After"))})
    except (OSError, ValueError, KeyError, TypeError, IndexError) as error:
        state["result"] = type(error).__name__
    print("PROBE", json.dumps(state), flush=True)

if working:
    actual_model = reading.call_llm_json
    transport = []
    def observed_call(*args, **kwargs):
        with contextlib.redirect_stdout(io.StringIO()):
            out = actual_model(*args, **kwargs)
        stage = "draft" if args[1] == reading.WRITE_SYSTEM else "review"
        key = "articles" if stage == "draft" else "approved"
        value = (out or {}).get(key)
        transport.append((stage, len(value) if isinstance(value, list) else None))
        return out
    reading.call_llm_json = observed_call
    options = [working] + [model for model in options if model != working]
    result = reading.generate((base, key, ",".join(dict.fromkeys(options))), [(story, pack)])
    print("REPLAY", json.dumps({"ran": True, "stage_output": transport, "approved": len(result)}), flush=True)
else:
    print("REPLAY", json.dumps({"ran": False, "reason": "no_healthy_existing_route"}), flush=True)
