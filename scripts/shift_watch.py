"""Read-only shift inspection. Only the scheduled Pages workflow can redeploy."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import subprocess
import time

from check_publication import PAGES, PublicationError, fetch, index_by_id, verify_body, SHANGHAI

REPO = "shakenreally-dot/morning-briefing"
SLOTS = {"50 1 * * *": "0930", "20 7 * * *": "1500", "20 13 * * *": "2100"}
STATES = {"running", "published", "unchanged", "partial", "failed"}
SHA = re.compile(r"[0-9a-f]{40}")


def git(*args):
    return subprocess.check_output(["git", *args], text=True, timeout=30,
                                   stderr=subprocess.DEVNULL).strip()


def start_time(now, slot):
    start = now.replace(hour=int(slot[:2]), minute=int(slot[2:]), second=0, microsecond=0)
    return start if start <= now else start - timedelta(days=1)


def receipt(raw, start, now):
    try:
        data = json.loads(raw)
        if not isinstance(data, dict) or set(data) != {"state", "at"}:
            return "invalid"
        stamp = datetime.fromisoformat(data["at"].replace("Z", "+00:00"))
        if start <= stamp <= now and data["state"] in STATES:
            return data["state"]
    except (TypeError, ValueError, AttributeError):
        pass
    return "invalid"


def read_status(start, now):
    jobs = ["selected", "market", "daily"] if start.hour == 9 else ["increment"]
    result = {}
    try:
        git("fetch", "--quiet", "--no-tags", f"https://github.com/{REPO}.git",
            "refs/heads/ops/shift-receipts")
        tree = git("rev-parse", "FETCH_HEAD")
    except subprocess.SubprocessError:
        return dict.fromkeys(jobs, "unavailable")
    for job in jobs:
        path = f"receipts/{start:%Y-%m-%d}/{start:%H%M}-{job}.json"
        try:
            if int(git("cat-file", "-s", f"{tree}:{path}")) > 256:
                result[job] = "invalid"
            else:
                result[job] = receipt(git("show", f"{tree}:{path}"), start, now)
        except (subprocess.SubprocessError, UnicodeError, ValueError):
            result[job] = "missing"
    return result


def probe(day):
    def get(path):
        try:
            return fetch(PAGES, path) or b""
        except (PublicationError, OSError):
            return b""

    revision = get("deploy-version.txt").strip().decode("ascii", "ignore")
    page = get("")
    info = {"version": revision if SHA.fullmatch(revision) else "unknown",
            "home": b'id="root"' in page and b"<script" in page,
            "daily": "unknown"}
    try:
        entries = index_by_id(get("data/issues.json"))
        if day not in entries or entries[day]["preview"]:
            info["daily"] = "absent"
        else:
            verify_body(get(f"data/issues/{day}.json"), entries[day])
            info["daily"] = "readable"
    except (ValueError, PublicationError, KeyError, TypeError):
        info["daily"] = "unverified"
    return info


def eligible(repo, event, ref, elapsed, head, first, second, remote, ancestor):
    return (repo == REPO and event == "schedule" and ref == "refs/heads/main"
            and 20 <= elapsed < 60 and SHA.fullmatch(head) is not None
            and head == remote and first == second and first != head
            and SHA.fullmatch(first) is not None and ancestor)


def assess(status, site):
    if all(state == "missing" for state in status.values()):
        progress = "no_receipt_check_private_runs"
    elif any(state in ("invalid", "unavailable", "missing", "partial", "failed")
             for state in status.values()):
        progress = "follow_up"
    elif "running" in status.values():
        progress = "in_progress"
    else:
        progress = "reported"
    return {"progress": progress, "check_home": not site["home"],
            "check_daily": site["daily"] != "readable"}


def inspect(slot):
    now = datetime.now(SHANGHAI)
    start = start_time(now, slot)
    day = start.date().isoformat()
    head = git("rev-parse", "HEAD")
    status = read_status(start, now)
    site = probe(day)
    version = site["version"]
    retry = False
    if version != head and version != "unknown":
        time.sleep(10)
        site = probe(day)
        try:
            remote = git("ls-remote", f"https://github.com/{REPO}.git", "refs/heads/main").split()[0]
            ancestor = git("merge-base", version, head) == version
            elapsed = (datetime.now(SHANGHAI) - start).total_seconds() / 60
            retry = eligible(os.getenv("GITHUB_REPOSITORY"), os.getenv("GITHUB_EVENT_NAME"),
                             os.getenv("GITHUB_REF"), elapsed, head, version, site["version"],
                             remote, ancestor)
        except (subprocess.SubprocessError, IndexError):
            pass
    return {"day": day, "slot": slot, "checked": now.isoformat(), "main": head,
            "receipts": status, "site": site, **assess(status, site), "redeploy": retry}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--slot", choices=list(SLOTS.values()))
    args = parser.parse_args()
    slot = args.slot or SLOTS[os.environ["WATCH_SCHEDULE"]]
    report = inspect(slot)
    summary = json.dumps(report, indent=2)
    print(summary)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as out:
            print("### 工作台班次巡检\n\n    " + summary.replace("\n", "\n    "), file=out)
    if os.getenv("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as out:
            print("retry=" + str(report["redeploy"]).lower(), file=out)
            print("revision=" + report["main"], file=out)
