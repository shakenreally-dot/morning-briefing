"""Pre-deployment regression checks using actual published issues, never mock news."""
import unittest

from editorial_archive import DATA, check_edition, load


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


if __name__ == "__main__":
    unittest.main()
