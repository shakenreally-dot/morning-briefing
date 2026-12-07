"""Private-output diagnostic of the ordinary production reading path on archived news."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import contextlib
import inspect
import io
import json
from pathlib import Path
import re
import subprocess
import sys
from types import ModuleType
from urllib.error import HTTPError
from urllib.parse import urlsplit

import daily_pipeline
import daily_reading as reading

DAY = "2026-12-07"
SAMPLE = {
    "f87de6d6dfffbc98": "CNBC market hours",
    "a9edd545413eed5e": "FT pipeline project",
    "2a85c7e34ed3dd7f": "TechCrunch Anything",
    "c06af998a93de69a": "CNBC/NPR retirement",
    "e31a61d2ddbbfaea": "Sina Anker",
}
ROOT = Path(__file__).resolve().parents[1]
data_root = ROOT / "public" / "data"
edition = reading.load_edition(data_root, DAY)
stories = [story for story in edition["events"] if story["id"] in SAMPLE]
assert set(SAMPLE) == {story["id"] for story in stories}
assert all(story.get("section") != "A3" for story in stories)
assert not (data_root / "workbench" / "reading" / (DAY + ".json")).exists()
config = reading.detect_llm_config()
assert config
print("model configuration present; sample contains no manual reading sidecar", flush=True)

sources = {}
fetch = reading.http_get

def observed_fetch(url, **options):
    try:
        body = fetch(url, **options)
    except (OSError, ValueError) as error:
        sources[url] = {"fetch": f"HTTP {error.code}" if isinstance(error, HTTPError) else type(error).__name__}
        raise
    markup = reading.PageMarkup(body)
    paragraphs = tuple(dict.fromkeys(markup.paragraphs[:14]))
    kept_text = "\n".join(paragraphs)[:reading.MAX_SOURCE_TEXT]
    sources[url] = {"fetch": "ok", "html_chars": len(body), "paragraphs": len(paragraphs),
                    "usable_chars": len(reading.compact(kept_text))}
    return body

reading.http_get = observed_fetch
with ThreadPoolExecutor(max_workers=5) as pool:
    packs = list(pool.map(lambda story: reading.source_pack(data_root, DAY, story), stories))
print("FETCH", json.dumps({
    SAMPLE[story["id"]]: {
        "current": [{"host": urlsplit(ref["url"]).hostname, **sources.get(ref["url"], {"fetch": "not_called"})}
                    for ref in reading.collect_refs(story)[:3]],
        "accepted_current_sources": sum(ref["scope"] == "current" for ref in pack),
        "accepted_prior_sources": sum(ref["scope"] == "prior" for ref in pack),
    }
    for story, pack in zip(stories, packs)
}, sort_keys=True), flush=True)

legacy = ModuleType("legacy_reading")
legacy.__file__ = str(ROOT / "scripts" / "daily_reading.py")
previous_module = subprocess.check_output(["git", "show", "098c3be:scripts/daily_reading.py"], text=True)
exec(compile(previous_module, legacy.__file__ + ".before", "exec"), legacy.__dict__)

guard_specs = {
    "checked_section": {
        'not isinstance(item, dict)': "section_schema",
        'len(normalized_text) < minimum': "section_length_or_format",
        'normalized_text in compact(old_summary)': "copies_summary",
        'not isinstance(locator, dict)': "locator_schema",
        'len(normalized_anchor) <= 70': "locator_missing_or_length",
        'find_longest_match': "copies_source",
        'if not refs': "no_references",
        'for number in re.findall': "unmatched_numeric_token",
        'not checked_claims': "local_claim",
    },
    "checked_claims": {
        'RELATIVE_DATE.search': "relative_date",
        'CAUSAL_WORD.search': "unparsed_cause_word",
        'kind == source_kind': "causal_relation_unconfirmed",
        'dates <= dates_in': "local_date_or_certainty_unconfirmed",
    },
    "checked_draft": {
        'not isinstance(paragraphs, list)': "draft_schema_or_paragraph_count",
        'not guide or not all(checked)': "section_or_total_length",
        'SequenceMatcher(None, first': "redundant_sections",
        'ref["url"] in current': "no_current_sources",
    }
}
guards = {}
for name, markers in guard_specs.items():
    lines, start = inspect.getsourcelines(getattr(reading, name))
    for offset, line in enumerate(lines):
        if line.strip() in {"return None", "return False"}:
            antecedent = " ".join(lines[max(0, offset - (5 if name == "checked_claims" else 2)):offset])
            immediate = lines[offset - 1]
            matching = [label for needle, label in markers.items() if needle in immediate]
            if not matching:
                matching = [label for needle, label in markers.items() if needle in antecedent]
            guards[(name, start + offset)] = matching[-1] if matching else f"unclassified_{name}_{start+offset}"

def profile(frame, event, arg):
    name = frame.f_code.co_name
    if frame.f_code.co_filename == reading.__file__ and name in guard_specs:
        if event == "return" and (arg is None or arg is False):
            if reason := guards.get((name, frame.f_lineno)):
                draft_reasons[reason] += 1
        return profile
    if frame.f_code == daily_pipeline.call_llm_json.__code__:
        if event == "exception":
            error = arg[1]
            transport[f"HTTP {error.code}" if isinstance(error, HTTPError) else type(error).__name__] += 1
        elif event == "return":
            data = frame.f_locals.get("data")
            if isinstance(data, dict):
                choices = data.get("choices")
                transport["response_has_choices"] += int(isinstance(choices, list) and bool(choices))
                if choices and isinstance(choices[0], dict):
                    finish = choices[0].get("finish_reason")
                    transport["finish_" + (finish if finish in {"stop", "length", "content_filter"} else "other")] += 1
        return profile
    return None

actual_call = reading.call_llm_json
draft_reasons = Counter()
transport = Counter()
calls = []

def observed_model(config, system_prompt, user_prompt, timeout):
    transport.clear()
    with contextlib.redirect_stdout(io.StringIO()):
        out = actual_call(config, system_prompt, user_prompt, timeout=timeout)
    stage = "draft" if system_prompt == reading.WRITE_SYSTEM else "review"
    keys = ("articles", "items") if stage == "draft" else ("approved", "items")
    metadata = {"stage": stage, "submitted": len(json.loads(user_prompt)),
                "object": isinstance(out, dict), "transport": dict(transport)}
    for key in keys:
        value = out.get(key) if isinstance(out, dict) else None
        metadata[key] = len(value) if isinstance(value, list) else None
    calls.append((stage, out, metadata))
    print("MODEL", json.dumps(metadata, sort_keys=True), flush=True)
    return out

reading.call_llm_json = observed_model
cases = [(story, pack) for story, pack in zip(stories, packs) if pack]
for start in range(0, len(cases), reading.BATCH_SIZE):
    batch = cases[start:start + reading.BATCH_SIZE]
    calls.clear()
    sys.settrace(profile)
    try:
        accepted = reading.generate(config, batch)
    finally:
        sys.settrace(None)
    response = next((obj for stage, obj, _ in calls if stage == "draft"), None) or {}
    draft_items = response.get("articles")
    drafts = {row["id"]: row for row in draft_items if isinstance(row, dict) and isinstance(row.get("id"), str)} if isinstance(draft_items, list) else {}
    review_output = next((obj for stage, obj, _ in calls if stage == "review"), None)
    for story, evidence in batch:
        sid = story["id"]
        draft = drafts.get(sid)
        draft_reasons.clear()
        sys.settrace(profile)
        try:
            checked = bool(draft and reading.checked_draft(draft, story, evidence))
        finally:
            sys.settrace(None)
        print("OUTCOME", json.dumps({
            "sample": SAMPLE[sid],
            "draft_present": bool(draft),
            "legacy_guard": bool(draft and legacy.checked_draft(draft, story, evidence)),
            "current_guard": checked,
            "current_rejection_reasons": dict(draft_reasons),
            "second_review": (sid in accepted) if checked and isinstance(review_output, dict) else None,
        }, sort_keys=True), flush=True)
