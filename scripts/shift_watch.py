"""Read-only shift inspection. Only the scheduled Pages workflow can redeploy."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta
import json
import os
from urllib.request import urlopen
from edition_quality import MORNING_LIMIT, verify_article
import re
import subprocess
import time

from check_publication import PAGES, PublicationError, fetch, index_by_id, verify_body, SHANGHAI
from selected_recovery import missing

REPO = "shakenreally-dot/morning-briefing"
SLOTS = {"50 1 * * *": "0930", "20 7 * * *": "1500", "20 13 * * *": "2100"}
STATES = {"running", "published", "unchanged", "partial", "failed"}
SHA = re.compile(r"[0-9a-f]{40}")
SELECTION = "public/data/workbench/selected/manifest.json"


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


def verify_readers(day, issue, get):
    articles = {}
    for suffix in (".json", "-revision.json"):
        raw = get(f"data/workbench/reading/{day}{suffix}")
        if raw:
            data = json.loads(raw)
            if data.get("date", day) == day and isinstance(data.get("articles"), dict):
                articles.update(data["articles"])
    for story in issue["events"]:
        verify_article(story, articles[story["id"]])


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
            raw = get(f"data/issues/{day}.json")
            verify_body(raw, entries[day])
            issue = json.loads(raw)
            verify_readers(day, issue, get)
            info["dailyCount"] = len(issue["events"])
            info["daily"] = "readable"
    except (ValueError, PublicationError, KeyError, TypeError, AttributeError, IndexError):
        info["daily"] = "unverified"
    return info


def check_selected(start, head, version):
    """Compare live IDs with main just before this slot. No new deployment trigger."""
    if version != head:
        return {"status": "version_unconfirmed"}
    try:
        live = json.loads(fetch(PAGES, SELECTION.removeprefix("public/")))
        if live != json.loads(git("show", f"{head}:{SELECTION}")):
            return {"status": "manifest_mismatch"}
        complete = live.get("timelineComplete")
        total = len(live["events"])
        count = live.get("timelineVerifiedCount", total if complete else None)
        if (not total or not live["hotEvents"] or type(complete) is not bool
                or "timelineVerifiedCount" in live and (
                    type(count) is not int or not 0 <= count <= total or complete and count != total)
                or any(type(c["hasReaderFile"]) is not bool for field in ("hotEvents", "events")
                       for c in live[field])):
            return {"status": "unverified"}
        pending = missing(live)
        hot = sum(card["format"] == "event" for card in pending.values())
        # Having local readers for the retained tail is not proof of a complete listing.
        status = "complete" if complete else "timeline_incomplete"
        result = {"status": "pending" if pending else status, "hot": hot, "timeline": len(pending)-hot,
                  "timelineComplete": complete, "timelineVerifiedCount": count, "timelineTotal": total}
        if pending:
            # A repeated ID is a lead. Private handoffs determine actual eligible shifts.
            before = git("rev-list", "-1", "--first-parent", "--before=" +
                         (start-timedelta(seconds=1)).isoformat(), head)
            result["alsoPendingBeforeShift"] = None
            if SHA.fullmatch(before):
                prior = json.loads(git("show", f"{before}:{SELECTION}"))
                result["alsoPendingBeforeShift"] = len(pending.keys() & missing(prior).keys())
        return result
    except (ValueError, TypeError, KeyError, OSError, PublicationError, subprocess.SubprocessError):
        return {"status": "unverified"}


def eligible(repo, event, ref, elapsed, head, first, second, remote, ancestor):
    return (repo == REPO and event == "schedule" and ref == "refs/heads/main"
            and 20 <= elapsed < 60 and SHA.fullmatch(head) is not None
            and head == remote and first == second and first != head
            and SHA.fullmatch(first) is not None and ancestor)


def assess(status, site, *, elapsed=0):
    # At the scheduled desk review a start receipt is no longer a sufficient
    # progress signal. It still cannot tell us whether another worker is active.
    verify = sorted(job for job, state in status.items() if state == "running" and elapsed >= 60)
    if all(state == "missing" for state in status.values()):
        progress = "no_receipt_check_private_runs"
    elif verify or any(state in ("invalid", "unavailable", "missing", "partial", "failed")
                       for state in status.values()):
        progress = "follow_up"
    elif "running" in status.values():
        progress = "in_progress"
    else:
        progress = "reported"
    # GitHub can see publication, never the private queue. Ask the morning
    # reviewer for closeout evidence even if the receipt already says published.
    review = "daily" in status and (status["daily"] != "published"
                                   or site.get("dailyCount") != MORNING_LIMIT)
    if review and progress == "reported":
        progress = "follow_up"
    return {"progress": progress, "runningToVerify": verify, "check_home": not site["home"],
            "check_daily_review": review, "check_daily": site["daily"] != "readable" or review}


def first_run(runs, start, run_id):
    ids = [int(run["id"]) for run in runs
           if start <= datetime.fromisoformat(run["created_at"].replace("Z", "+00:00"))
           < start + timedelta(minutes=60)]
    return bool(ids) and min(ids) == int(run_id)


def confirm_retry(env):
    # Never trust timing or site state from a job that may have waited in a queue.
    if env.get("GITHUB_RUN_ATTEMPT") != "1" or env.get("GITHUB_REPOSITORY") != REPO:
        return False
    try:
        day = env["WATCH_DAY"]
        slot = SLOTS[env["WATCH_SCHEDULE"]]
        start = datetime.strptime(day + slot, "%Y-%m-%d%H%M").replace(tzinfo=SHANGHAI)
        head = git("rev-parse", "HEAD")
        if head != env["EXPECTED"] or not 20 <= (datetime.now(SHANGHAI) - start).total_seconds()/60 < 60:
            return False
        url = (f"https://api.github.com/repos/{REPO}/actions/workflows/deploy-pages.yml/runs"
               "?event=schedule&branch=main&per_page=20")
        with urlopen(url, timeout=10) as response:
            runs = json.load(response)["workflow_runs"]
        if not first_run(runs, start, env["GITHUB_RUN_ID"]):
            return False
        version = (fetch(PAGES, "deploy-version.txt") or b"").strip().decode("ascii")
        remote = git("ls-remote", f"https://github.com/{REPO}.git", "refs/heads/main").split()[0]
        elapsed = (datetime.now(SHANGHAI) - start).total_seconds() / 60
        # watch already verified ancestry for this exact (old, head) pair.
        return eligible(REPO, env["GITHUB_EVENT_NAME"], env["GITHUB_REF"], elapsed, head,
                        env["OLD_VERSION"], version, remote, True)
    except (subprocess.SubprocessError, PublicationError, OSError, ValueError, TypeError,
            KeyError, IndexError, AttributeError):
        return False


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
    selected = check_selected(start, head, site["version"])
    minutes = (now - start) // timedelta(minutes=1)
    return {"day": day, "slot": slot, "checked": now.isoformat(), "main": head,
            "selected": selected, "check_selected": selected["status"] != "complete",
            "elapsedMinutes": minutes, "receipts": status, "site": site,
            **assess(status, site, elapsed=minutes), "redeploy": retry}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--slot", choices=list(SLOTS.values()))
    parser.add_argument("--confirm-retry", action="store_true")
    args = parser.parse_args()
    if args.confirm_retry:
        approved = confirm_retry(os.environ)
        print("Pre-deployment retry check:", approved)
        with open(os.environ["GITHUB_OUTPUT"], "a") as out:
            print("same=" + str(approved).lower(), file=out)
        raise SystemExit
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
            print("day=" + report["day"], file=out)
            print("old_version=" + report["site"]["version"], file=out)
            print("revision=" + report["main"], file=out)
