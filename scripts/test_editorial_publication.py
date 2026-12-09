"""Pre-deployment regression checks using actual published issues, never mock news."""
import unittest

from editorial_archive import DATA, check_edition, load
from news_desk import front_page_ids, impact_key


class EditorialPublicationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = load(DATA / "issues/2026-12-07.json")
        cls.edited = load(DATA / "editorial/2026-12-07.json")

    def test_original_issue_identity_and_multisource_story(self):
        for key in ("id", "date", "issueNumber", "cutoff", "publish"):
            self.assertEqual(self.raw[key], self.edited[key])
        expected_ids = {"5a04c1dedaceb89b", "92c26ec4304d4f95"}
        references = {s["authority"]["url"] for s in self.raw["events"] if s["id"] in expected_ids}
        matches = [s for s in self.edited["events"] if expected_ids & {s["id"], *s.get("aliases", [])}]
        self.assertEqual(1, len(matches))
        event = matches[0]
        self.assertTrue(expected_ids <= {event["id"], *event.get("aliases", [])})
        self.assertTrue(references <= {src["url"] for src in event["sources"]})

    def test_citic_view_has_a_traceable_thesis_and_reason(self):
        story = next(s for s in self.edited["events"] if s["id"] == "7aeeb0eee5bed5e3")
        research = story["research"]
        self.assertEqual("媒体转述", research["evidenceType"])
        self.assertNotIn("news.google.com", research["evidenceUrl"])
        self.assertRegex(research["judgment"], "前高|此前高点|前期高点|突破")
        self.assertRegex(" ".join(research["reasons"]), "发债|供给|供给量|债务上限|财政|发行")
        self.assertNotEqual(story["summary"], next(s["summary"] for s in self.raw["events"] if s["id"] == story["id"]))

    def test_three_crash_reports_but_distinct_hearings(self):
        crashes = [s for s in self.edited["events"] if "F-16" in s["title"]]
        self.assertEqual(1, len(crashes))
        self.assertGreaterEqual(len(crashes[0]["sources"]), 3)
        earlier = load(DATA / "editorial/2026-12-02.json")
        def containing(report_id):
            return next(s for s in earlier["events"] if report_id in {s["id"], *s.get("aliases", [])})
        huang, counsel = containing("6091ae2f61cd4fdb"), containing("9caae98738520234")
        self.assertNotEqual(huang["eventId"], counsel["eventId"])
        self.assertIn("f171c9b3b361ab4d", {huang["id"], *huang.get("aliases", [])})
        self.assertIn("e75ae5fab56db5a2", {counsel["id"], *counsel.get("aliases", [])})

    def test_all_reading_editions_are_well_formed(self):
        for path in sorted((DATA / "editorial").glob("*.json")):
            with self.subTest(path=path.name):
                check_edition(load(path))

    def test_current_front_page_caps_and_keeps_archived_aliases_and_details(self):
        issue = load(DATA / "editorial/2026-12-08.json")
        front = issue["frontPageIds"]
        self.assertEqual(10, len(front))
        self.assertEqual(front, front_page_ids(reversed(issue["events"])))
        by_id = {story["id"]: story for story in issue["events"]}
        ranking = [impact_key(by_id[key]) for key in front]
        self.assertEqual(ranking, sorted(ranking, reverse=True))
        self.assertIn("4331e57472120afe", front)
        self.assertNotIn("6bc9227e24e3d41f", front)
        self.assertIn("6bc9227e24e3d41f", by_id)
        self.assertGreater(len(issue["events"]), len(front))

    def test_revised_issue_ranks_yesterday_and_keeps_original_story_links(self):
        raw = load(DATA / "issues/2026-12-09.json")
        edition = load(DATA / "editorial/2026-12-09.json")
        self.assertEqual(raw["issueNumber"], edition["issueNumber"])
        self.assertEqual(raw["cutoff"], edition["cutoff"])
        stories = {story["id"]: story for story in edition["events"]}
        self.assertTrue({story["id"] for story in raw["events"]} <= stories.keys())
        front = edition["frontPageIds"]
        self.assertEqual(front, front_page_ids(reversed(edition["events"])))
        self.assertLessEqual(len(front), 10)
        self.assertEqual(5, stories[front[0]]["importance"])
        self.assertEqual({3, 4, 5}, {stories[sid]["importance"] for sid in front})
        self.assertEqual({"2026-12-08"}, {stories[sid]["editionReview"]["eventDate"] for sid in front})
        self.assertEqual("supplement", stories["5f652b6e416eaa91"]["editionReview"]["role"])
        self.assertNotIn("5f652b6e416eaa91", front)
        lead_photo=stories[front[0]]["media"]
        self.assertEqual("small",lead_photo["editorialValue"]["placement"])
        self.assertIn("Noah Berger",lead_photo["credit"])
        self.assertIn("reuters.com",lead_photo["sourceUrl"])

    def test_preview_or_future_front_page_skips_research_without_padded_stories(self):
        research = {"id": "report", "section": "A3", "importance": 5}
        news = {"id": "news", "section": "B1", "importance": 3}
        self.assertEqual(["news"], front_page_ids([research, news]))


if __name__ == "__main__":
    unittest.main()
