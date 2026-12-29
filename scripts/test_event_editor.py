"""Replay the archived articles and exercise the live semantic editorial path."""

from datetime import datetime
from hashlib import sha256
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch

import daily_pipeline
from event_editor import edit_events, match_story, merge_stories, read_recent_updates

DATA = Path(__file__).resolve().parents[1] / "public/data/issues"
DAYS = ("2026-12-02", "2026-12-05", "2026-12-06", "2026-12-07")


def mentions_id(event, article_id):
    return event["id"].startswith(article_id) or any(
        value.startswith(article_id) for value in event.get("aliases", ())
    )


class EvidenceLocatorTest(unittest.TestCase):
    def setUp(self):
        def item(sid,title,locator,stamp):
            return dict(id=sid,eventId=sid,useEditionReader=True,title=title,summary='',section='A2',
                        published='2026-12-28T'+stamp+'+08:00',issueDate='2026-12-29',
                        authority=dict(label='示例社',url='https://example.org/'+sid,
                                       keyword='正文首段「某报社北京电 '+locator+'」'))
        self.a = item('rates','部分进口商品关税税率调整','部门发布关税调整公告','18:05:46')
        self.b = item('motor','机动车强制性国家标准出台','监管机构发布车辆标准','12:13:33')
        self.c = item('size','拟修订中小企业划型办法','省厅发布征求意见稿','19:26:18')

    def test_source_locator_cannot_join_unrelated_policies(self):
        from itertools import permutations
        from editorial_archive import rank_reviewed_edition
        stories = [self.a,self.b,self.c]
        for left,right in permutations(stories,2):
            self.assertEqual(match_story(left,[right])['relation'],'independent')
        edition = dict(id='offline',date='2026-12-29',cutoff='2026-12-29T09:30:00+08:00')
        review = {x['id']:dict(role='front',factors=dict(reach=4,change=4,relevance=4,evidence=4),
                  reason='示例',eventDate='2026-12-28',sourcePublished=x['published']) for x in stories}
        locators = {r['id']:r['authority']['keyword'] for r in stories}
        ranked = rank_reviewed_edition(edition,stories,review)
        self.assertEqual(len(ranked),3)
        self.assertEqual(locators,{r['id']:r['authority']['keyword'] for r in ranked})

    def test_citation_does_not_become_a_reported_headline(self):
        from event_editor import _article_record, _profile
        self.assertNotIn('正文首段',_profile(self.a).headline)
        self.assertEqual(_article_record(self.a)['originalHeadline'],'')
        record = dict(self.a,_articleEvidence=dict(headline='原刊的明确标题',excerpt='原刊正文'))
        self.assertEqual(_article_record(record)['originalHeadline'],'原刊的明确标题')
        self.assertIn('原刊的明确标题',_profile(record).headline)

    def test_only_legacy_records_may_supply_the_headline_via_keyword(self):
        from event_editor import _source_headline
        legacy = dict(title='译题',issueDate='2026-12-21',authority=dict(keyword='Original headline'))
        self.assertEqual(_source_headline(legacy),'Original headline')
        for row in (dict(legacy,issueDate='2026-12-22'),dict(legacy,issueDate=''),
                    dict(legacy,useEditionReader=True),dict(legacy,editionReview=dict(role='front')),
                    dict(legacy,authority=dict(legacy['authority'],publishedAt=self.a['published']))):
            with self.subTest(row=row):
                self.assertEqual(_source_headline(row),'')

    def test_same_source_id_or_title_still_prevents_duplicate(self):
        from news_desk import front_page_ids
        for repeated in (dict(self.b,eventId=self.a['eventId']),dict(self.b,title=self.a['title']),
                         dict(self.b,authority=dict(self.b['authority'],url=self.a['authority']['url']))):
            self.assertEqual(match_story(repeated,[self.a])['relation'],'same')
            self.assertEqual(len(front_page_ids([self.a,repeated])),1)


class ArchiveReplayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snapshots = {day: (DATA / (day + ".json")).read_bytes() for day in DAYS}
        cls.raw = {
            day: [dict(story, issueDate=day) for story in json.loads(raw)["events"]]
            for day, raw in cls.snapshots.items()
        }
        cls.edited = {}
        history = []
        for day in DAYS:
            cls.edited[day] = edit_events(cls.raw[day], history, issue_date=day)
            history.extend(cls.edited[day])

    def find(self, article_id):
        return next(story for rows in self.edited.values() for story in rows if mentions_id(story, article_id))

    def original(self, article_id):
        return next(story for rows in self.raw.values() for story in rows if story["id"].startswith(article_id))

    def assert_relation(self, left, right, expected):
        result = match_story(self.original(left), [self.original(right)])
        self.assertEqual(result["relation"], expected, result["reason"])

    def test_distinguishes_house_senate_witnesses_and_transcript(self):
        testimony = self.find("6091ae2f")
        counsel = self.find("9caae987")
        self.assertIn("9a079e9d07cc25e0", testimony["aliases"])
        self.assertIn("e75ae5fab56db5a2", counsel["aliases"])
        self.assertNotEqual(testimony["eventId"], counsel["eventId"])
        self.assertNotEqual(self.find("f537cc4c")["eventId"], testimony["eventId"])
        self.assert_relation("af219399", "6091ae2f", "progress")
        self.assert_relation("d713d88d", "a3c9e596", "same")
        self.assert_relation("208b3a1d", "6091ae2f", "independent")
        self.assert_relation("80d15a7d", "ae02abae", "progress")
        self.assert_relation("a3c9e596", "e75ae5fa", "independent")

    def test_f16_sources_progress_roundup_and_aliases(self):
        incident, roundup = self.find("ac8a8111"), self.find("ba4332bc")
        inquiry, conclusion = self.find("99857b68"), self.find("fe3b55af")
        self.assertEqual(len(incident["sources"]), 3)
        self.assertNotIn("F-16", roundup["title"] + roundup["summary"])
        self.assertIn("胡塞", roundup["title"])
        self.assertIn("霍尔木兹海峡", next(ref["angle"] for ref in incident["sources"] if "aljazeera.com" in ref["url"]))
        self.assertEqual(len(conclusion["sources"]), 3)
        self.assertTrue(mentions_id(conclusion, "c31cd27e"))
        self.assertTrue(mentions_id(conclusion, "ce9fc054"))
        excerpt = next(ref["angle"] for ref in conclusion["sources"] if "aljazeera.com" in ref["url"])
        self.assertIn("错误瞄准", excerpt)
        self.assertNotIn("卡塔尔", excerpt)
        self.assertIn({"id": inquiry["id"], "title": inquiry["title"], "date": "2026-12-06"}, conclusion["relatedEvents"])
        self.assertEqual(len({incident["eventId"], inquiry["eventId"], conclusion["eventId"]}), 3)

    def test_statement_is_qualified_and_schumer_reports_merge(self):
        statement = self.find("5a04c1de")
        self.assertTrue(mentions_id(statement, "92c26ec4"))
        self.assertEqual(len(statement["sources"]), 2)
        self.assertIn("未发现", statement["summary"])
        self.assertIn("调查", statement["summary"])
        self.assertNotIn("目前未违反", statement["summary"])
        schumer = self.find("c06af998")
        self.assertTrue(mentions_id(schumer, "db344cb0"))
        self.assertEqual(len(schumer["sources"]), 2)
        self.assertFalse(schumer["relatedEvents"])

    def test_replay_keeps_editions_while_production_removes_previous_repeats(self):
        day = "2026-12-06"
        history = self.edited["2026-12-05"]
        production = edit_events(self.raw[day], history, issue_date=day, suppress_history=True)
        self.assertTrue(any(mentions_id(item, "40c9529c") for item in self.edited[day]))
        self.assertFalse(any(mentions_id(item, "40c9529c") for item in production))
        self.assertFalse(any(mentions_id(item, "d713d88d") for item in production))
        self.assertTrue(any(mentions_id(item, "99857b68") for item in production))
        for date, snapshot in self.snapshots.items():
            self.assertEqual((DATA / (date + ".json")).read_bytes(), snapshot)

    def test_different_research_institutions_are_protected(self):
        raw = {
            "title": "机构研究团队观察美国政策变化",
            "summary": "美国政策变化可能影响明年全球贸易。",
            "authority": {"label": "研究室", "url": "https://policy.example/report"},
            "published": "2026-12-07T00:00:00+08:00",
            "section": "A3",
        }
        left = dict(raw, id="research-a", researchMeta={"institution": "甲"})
        right = dict(raw, id="research-b", researchMeta={"institution": "乙"})
        self.assertEqual(match_story(left, [right])["relation"], "independent")
        self.assertEqual(len(edit_events([left, right], issue_date="2026-12-07")), 2)
        with self.assertRaises(ValueError):
            merge_stories([left, right])


class SemanticEditorialTest(unittest.TestCase):
    @staticmethod
    def newsroom_article(identifier, title, excerpt, *, topic="政治"):
        return {
            "id": identifier, "title": title, "snippet": excerpt, "published": "2026-12-08T00:10:00+08:00",
            "exact_time": True, "topic": topic, "region": "国内", "role": "媒体报道",
            "source": f"信源 {identifier}", "section_name": "地方",
            "weight": 3, "source_id": identifier, "url": f"https://source.example/{identifier}",
        }

    def setUp(self):
        self.left = self.newsroom_article("library", "州图书馆归还一批民间稿本", "徐氏手稿今日归还原收藏者。州图书馆与家属在馆内清点稿本。")
        self.right = self.newsroom_article("family", "私人藏家收回家族文稿", "徐氏手稿已送达家属。家属确认交接已经办妥。", topic="金融")
        self.unrelated = self.newsroom_article("hours", "州图书馆延长周末开放", "州图书馆将延长周末阅览室开放时段。")
        self.previous = {
            "id": "older", "title": "一批家传手稿转入州立机构保管", "summary": "徐氏手稿此前转入州图书馆临时保管。",
            "published": "2026-12-07T02:00:00+08:00", "section": "C1",
            "authority": {"label": "旧闻原件", "url": "https://source.example/older"},
        }

    def editorial_reply(self, system, prompt):
        self.assertIn("主体、动作、对象", system)
        data = json.loads(prompt)
        supplied = data["current"]
        self.assertEqual(len(supplied), 3)
        self.assertEqual([item["id"] for item in data["availableHistory"]], ["older"])
        supplied_by_url = {item["sources"][0]["url"]: item for item in supplied}

        def member(article, quote):
            item = supplied_by_url[article["url"]]
            self.assertIn(quote, item["excerpt"])
            return {"id": item["id"], "date": item["date"], "quote": quote}

        left = member(self.left, "徐氏手稿今日归还原收藏者")
        right = member(self.right, "徐氏手稿已送达家属")
        other = member(self.unrelated, "州图书馆将延长周末阅览室开放时段")
        return {
            "groups": [
                {"members": [left, right], "title": "州图书馆将徐氏家传手稿归还家属",
                 "summary": "徐氏手稿已由州图书馆归还原收藏者。图书馆与家属在馆内清点文稿，家属确认交接已经完成。"},
                {"members": [left, dict(other, date="2026-12-10")], "title": "日期冲突不生效",
                 "summary": "无效组合故意提交错误日期和相互无关的活动。"},
            ],
            "relations": [
                {"current": left, "target": {"id": "older", "date": "2026-12-07", "quote": "徐氏手稿此前转入州图书馆临时保管"},
                 "relation": "progress", "reason": "从临时保管到完成归还。"},
                {"current": other, "target": right, "relation": "independent", "reason": "另一条是阅览室开放安排。"},
            ],
        }

    def test_full_pipeline_merges_new_semantics_before_section_caps(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            directory = data / "issues"
            directory.mkdir()
            (directory / "2026-12-07.json").write_text(
                json.dumps({"events": [self.previous]}), encoding="utf-8"
            )
            config = data / "sources.json"
            config.write_text('[{"id":"test","url":"https://example.invalid/feed"}]', encoding="utf-8")

            def enrich(cfg, item, is_lead):
                return daily_pipeline._build_base_story(item, is_lead)

            cutoff = datetime.fromisoformat("2026-12-08T06:00:00+08:00")
            with (
                patch.multiple(daily_pipeline, CONFIG_PATH=config, DATA_DIR=data / "db", PUBLIC_DATA=data, ISSUES_DIR=directory),
                patch.object(daily_pipeline, "load_dotenv"),
                patch.object(daily_pipeline, "fetch_source", return_value=(
                    [self.left, self.right, self.unrelated], {"status": "正常"},
                )),
                patch.object(daily_pipeline, "fetch_article_detail", side_effect=lambda item: item),
                patch.object(daily_pipeline, "detect_llm_config", return_value=("https://local.invalid", "test", "fixture")),
                patch.object(daily_pipeline, "call_llm_json", side_effect=lambda config, system, prompt, **kwargs: self.editorial_reply(system, prompt)),
                patch.object(daily_pipeline, "enrich_story_with_llm", side_effect=enrich),
                patch.dict("os.environ", {"LLM_BATCH_SIZE": "1", "LLM_RPM_DELAY": "0"}),
            ):
                daily_pipeline.run_pipeline(False, 24, False, explicit_date=cutoff.date(), explicit_cutoff=cutoff)

            published = json.loads((directory / "2026-12-08.json").read_text(encoding="utf-8"))
            self.assertEqual(published["storyCount"], 2)
            merged = next(item for item in published["events"] if item["title"] == "州图书馆将徐氏家传手稿归还家属")
            self.assertIn("清点文稿", merged["summary"])
            self.assertEqual(len(merged["sources"]), 2)
            self.assertEqual(len(merged["aliases"]), 1)
            self.assertEqual(merged["relatedEvents"][0]["id"], "older")
            self.assertNotIn("_articleEvidence", merged)
            self.assertNotIn("日期冲突不生效", str(published))
            for article in (self.left, self.right):
                self.assertIn(article["url"], {ref["url"] for ref in merged["sources"]})
            self.assertEqual(json.loads((directory / "2026-12-07.json").read_text())["events"], [self.previous])

    def test_previous_live_only_items_remain_morning_candidates(self):
        with tempfile.TemporaryDirectory() as tmp:
            update = {
                **self.previous, "id": "live-only", "updateKind": "breaking",
                "published": "2026-12-07T18:00:00+08:00",
            }
            Path(tmp, "2026-12-07.json").write_text(json.dumps({"events": [update]}))
            since = datetime.fromisoformat("2026-12-07T06:00:00+08:00")
            cutoff = datetime.fromisoformat("2026-12-08T06:00:00+08:00")
            items = read_recent_updates(Path(tmp), "2026-12-08", since, cutoff)
            self.assertEqual([item["id"] for item in items], ["live-only"])
            self.assertNotIn("updateKind", items[0])
            kept = edit_events(items, issue_date="2026-12-08", suppress_history=True)
            self.assertEqual([item["id"] for item in kept], ["live-only"])


if __name__ == "__main__":
    unittest.main()
