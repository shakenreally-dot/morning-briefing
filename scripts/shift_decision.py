"""Offline policy check for cloud editors. No network, writes or credentials."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from shift_watch import REPO

MAJOR = {"missed_shift", "missing_daily", "unreadable", "serious_error"}


def decide(*, repository, issue, elapsed, confirmed=False, unresolved=True,
           notified=False, reviewed=False, contradiction=False, verified=False,
           article_ids=None, evidence=None):
    if repository != REPO:
        raise ValueError("wrong repository")
    if type(elapsed) is not int or elapsed < 0:
        raise ValueError("invalid elapsed time")
    if any(type(flag) is not bool for flag in
           (confirmed, unresolved, notified, reviewed, contradiction, verified)):
        raise ValueError("expected boolean flags")
    action = "follow_up" if unresolved else "done"
    if issue == "serious_error" and unresolved:
        action = "review"
        if (confirmed and reviewed and contradiction and isinstance(evidence, str)
                and evidence.strip() and isinstance(article_ids, list) and len(article_ids) == 1
                and isinstance(article_ids[0], str) and article_ids[0].strip()):
            action = "correct" if verified else "withdraw_one"
    return {"action": action, "notify": bool(issue in MAJOR and confirmed and unresolved
                                            and elapsed >= 90 and not notified)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("record", type=Path)
    args = parser.parse_args()
    print(json.dumps(decide(**json.loads(args.record.read_text()))))
