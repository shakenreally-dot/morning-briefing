import json
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

import shift_watch as watch
from shift_decision import decide, MAJOR

NOW = datetime(2026, 12, 24, 9, 50, tzinfo=watch.SHANGHAI)
START = NOW - timedelta(minutes=20)
HEAD, OLD = "a" * 40, "b" * 40


class WatchTest(unittest.TestCase):
    def test_slots_and_late_job(self):
        for cron, slot in watch.SLOTS.items():
            minute, hour = map(int, cron.split()[:2])
            at = NOW.replace(hour=hour + 8, minute=minute)
            self.assertEqual(at - watch.start_time(at, slot), timedelta(minutes=20))
        self.assertEqual(watch.start_time(NOW, "2100").day, 23)

    def test_receipts(self):
        for state in watch.STATES:
            raw = json.dumps(dict(state=state, at=START.isoformat()))
            self.assertEqual(watch.receipt(raw, START, NOW), state)
        for stamp in (START - timedelta(seconds=1), NOW + timedelta(seconds=1),
                      NOW.replace(tzinfo=None)):
            raw = json.dumps(dict(state="running", at=stamp.isoformat()))
            self.assertEqual(watch.receipt(raw, START, NOW), "invalid")
        for raw in ("not json", "null", '{"state":"running","at":null}', '{"state":"ok"}'):
            self.assertEqual(watch.receipt(raw, START, NOW), "invalid")

    def test_missed_shift_is_only_a_lead(self):
        for state, result in (("missing", "no_receipt_check_private_runs"),
                              ("unchanged", "reported"), ("running", "in_progress"),
                              ("partial", "follow_up"), ("unavailable", "follow_up")):
            info = watch.assess({"increment": state}, {"home": True, "daily": "readable"})
            self.assertEqual(info["progress"], result)
            self.assertFalse(info["check_daily"])

    def test_deploy_gate(self):
        args = dict(repo=watch.REPO, event="schedule", ref="refs/heads/main", elapsed=21,
                    head=HEAD, first=OLD, second=OLD, remote=HEAD, ancestor=True)
        self.assertTrue(watch.eligible(**args))
        for change in (dict(repo="other"), dict(event="workflow_dispatch"), dict(elapsed=60),
                       dict(ref="refs/heads/fix"), dict(remote=OLD), dict(ancestor=False),
                       dict(second=HEAD), dict(first=HEAD, second=HEAD), dict(elapsed=19),
                       dict(first="unknown", second="unknown")):
            self.assertFalse(watch.eligible(**{**args, **change}), change)

    def test_live_read_errors(self):
        with patch.object(watch, "fetch", side_effect=watch.PublicationError("offline")):
            site = watch.probe("2026-12-24")
        self.assertEqual(site, dict(version="unknown", home=False, daily="unverified"))
        with patch.object(watch, "fetch", side_effect=[HEAD.encode(), b'<div id="root"><script', b'[]']):
            self.assertEqual(watch.probe("2026-12-24")["daily"], "absent")

    def test_single_article_review(self):
        args = dict(repository=watch.REPO, issue="serious_error", elapsed=35, confirmed=True,
                    contradiction=True, reviewed=True, article_ids=["a"], evidence="source line 7")
        self.assertEqual(decide(**args)["action"], "withdraw_one")
        self.assertEqual(decide(**args, verified=True)["action"], "correct")
        for change in (dict(reviewed=False), dict(contradiction=False), dict(confirmed=False),
                       dict(article_ids=["a", "b"]), dict(evidence="")):
            self.assertEqual(decide(**{**args, **change})["action"], "review")
        with self.assertRaises(ValueError):
            decide(**{**args, "repository": "other"})
        with self.assertRaises(ValueError):
            decide(**{**args, "reviewed": "false"})

    def test_alerts(self):
        for issue in MAJOR | {"one_broker", "partial", "no_new_stories"}:
            args = dict(repository=watch.REPO, issue=issue, elapsed=90, confirmed=True)
            self.assertEqual(decide(**args)["notify"], issue in MAJOR)
            for change in (dict(elapsed=89), dict(confirmed=False), dict(notified=True),
                           dict(unresolved=False)):
                self.assertFalse(decide(**{**args, **change})["notify"])
