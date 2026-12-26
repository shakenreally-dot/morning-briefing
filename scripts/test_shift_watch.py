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

    def test_start_receipt_requires_liveness_check_at_review_even_for_a_late_start(self):
        site = dict(home=True, daily="readable", dailyCount=10)
        for elapsed in (20, 59, 60, 90, 476):
            with self.subTest(elapsed=elapsed):
                now = START + timedelta(minutes=elapsed)
                raw = json.dumps(dict(state="running", at=(now-timedelta(minutes=1)).isoformat()))
                state = watch.receipt(raw, START, now)
                report = watch.assess(dict(daily="published", market=state, selected="unchanged"),
                                      site, elapsed=elapsed)
                self.assertEqual(report["progress"], "follow_up" if elapsed >= 60 else "in_progress")
                self.assertEqual(report["runningToVerify"], ["market"] if elapsed >= 60 else [])
                self.assertFalse(report["check_daily_review"])
        report = watch.assess(dict(daily="running", market="failed", selected="running"), site, elapsed=90)
        self.assertEqual(report["runningToVerify"], ["daily", "selected"])
        self.assertTrue(report["check_daily_review"])
        for state in ("published","unchanged","missing","unavailable","partial","failed","invalid"):
            self.assertEqual(watch.assess(dict(increment=state), site, elapsed=90)["runningToVerify"], [])

    def test_late_schedule_preserves_start_receipt_without_inferring_a_dead_worker_or_deploying(self):
        status = {"increment": "running"}
        site = dict(version=HEAD, home=True, daily="readable")
        with patch.object(watch, "datetime", wraps=datetime) as clock, \
                patch.object(watch, "git", return_value=HEAD), patch.object(watch, "read_status", return_value=status), \
                patch.object(watch, "probe", return_value=site), \
                patch.object(watch, "check_selected", return_value={"status": "complete"}):
            for slot, stamp, minutes in (("1500", "2026-12-24T22:56:07+08:00", 476),
                                         ("2100", "2026-12-25T03:35:41+08:00", 395)):
                clock.now.return_value = datetime.fromisoformat(stamp)
                report = watch.inspect(slot)
                self.assertEqual((report["day"], report["elapsedMinutes"]), ("2026-12-24", minutes))
                self.assertEqual(report["receipts"], {"increment": "running"})
                self.assertEqual(report["runningToVerify"], ["increment"])
                self.assertEqual(report["progress"], "follow_up")
                self.assertFalse(report["redeploy"])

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

    def test_preflight_rechecks_after_queue_and_blocks_reruns(self):
        from io import BytesIO
        runs = [{"id": 41, "created_at": "2026-12-24T01:50:01Z"},
                {"id": 44, "created_at": "2026-12-24T01:53:01Z"}]
        self.assertFalse(watch.first_run(runs, START, 44))
        env = dict(GITHUB_RUN_ATTEMPT="1", GITHUB_REPOSITORY=watch.REPO,
                   WATCH_DAY="2026-12-24", WATCH_SCHEDULE="50 1 * * *",
                   GITHUB_RUN_ID="41", GITHUB_EVENT_NAME="schedule",
                   GITHUB_REF="refs/heads/main", EXPECTED=HEAD, OLD_VERSION=OLD)

        def run(now=NOW, version=OLD, remote=HEAD, **change):
            with patch.object(watch, "datetime", wraps=datetime) as clock, \
                 patch.object(watch, "git", side_effect=[HEAD, remote]), \
                 patch.object(watch, "urlopen", return_value=BytesIO(
                     json.dumps(dict(workflow_runs=runs)).encode())), \
                 patch.object(watch, "fetch", return_value=version.encode()):
                clock.now.return_value = now
                return watch.confirm_retry({**env, **change})
        self.assertTrue(run())
        self.assertFalse(run(GITHUB_RUN_ATTEMPT="2"))
        self.assertFalse(run(GITHUB_RUN_ID="44"))
        self.assertFalse(run(remote=OLD))
        self.assertFalse(run(version=HEAD))
        self.assertFalse(run(now=START + timedelta(hours=1)))
        self.assertFalse(run(now=NOW + timedelta(days=1)))

    def test_reading_body_and_revision(self):
        day = "2026-12-24"
        issue = {"events": [{"id": "item"}]}
        with self.assertRaises(KeyError):
            watch.verify_readers(day, issue, lambda path: b"")
        base = b'{"articles":{"item":{"value":1}}}'
        revision = b'{"articles":{"item":{"value":2}}}'
        with patch.object(watch, "verify_article") as check:
            watch.verify_readers(day, issue, lambda path: revision if "-revision" in path else base)
            check.assert_called_once_with(issue["events"][0], {"value": 2})
