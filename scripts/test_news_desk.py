"""Regressions for evidence-based mixed news, cutoff replay and edition-bound market closes."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import daily_pipeline as pipeline
from editorial_archive import DATA, load
from market_archive import bind_market
from news_desk import confirm_release_times, dated_background, finalize_impact, impact_key, judgment
from news_photos import image_evaluation


class NewsDeskTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.release = load(DATA.parent.parent / 'data/verified-news-replay.json')['entries'][0]

    def test_multiple_publishers_minor_release_prediction_and_reseller(self):
        fixtures = (
            ('https://openai.com/news/test','Introducing GPT-7',True),
            ('https://www.anthropic.com/news/test','Introducing Claude Opus 7',True),
            ('https://z.ai/blog/test','Introducing GLM-7',True),
            ('https://www.kimi.com/blog/test','Introducing Kimi K4',True),
            ('https://blog.google/models/test','Introducing Gemini 7',True),
            ('https://x.com/xai/status/1234','Introducing Grok 6',True),
            ('https://www.anthropic.com/news/test','Introducing GPT-7',False),
            ('https://example.org/test','Introducing Claude Opus 7',False),
            ('https://openai.com/news/test','Introducing GPT-7 Mini',False),
            ('https://www.minimax.io/blog/test','MiniMax M4 is now available on OpenRouter',False),
            ('https://openai.com/news/test','Rumor: Introducing GPT-7',False),
        )
        for url, title, expected in fixtures:
            with self.subTest(title=title,url=url):
                result = judgment(dict(self.release,url=url,title=title,snippet='Our new flagship model.'))
                self.assertEqual(result['required'],expected)

    def test_release_survives_low_model_rating_and_repeated_candidates(self):
        row = self.release
        base = pipeline._build_base_story(row, False)
        result = pipeline._apply_news_llm_result(base, {'importance':1,'topic':'政治'},False)
        self.assertEqual(result['section'],'B1')
        self.assertGreaterEqual(result['importance'],4)
        self.assertEqual(pipeline.deduplicate_and_quota([row,row],set()), [row])

    def test_date_only_official_note_needs_an_in_window_publication(self):
        official = dict(self.release, published="2026-12-03T00:00+08:00",exact_time=False)
        cutoff = datetime.fromisoformat("2026-12-03T23:00+08:00")
        self.assertEqual(confirm_release_times([official],cutoff),([],[official]))
        article = dict(self.release, url="https://press.example/release", source="现场报道")
        kept,_ = confirm_release_times([official,article],cutoff)
        self.assertEqual(kept[0]["timestampSource"]["url"],article["url"])
        self.assertEqual(kept[0]["published"],article["published"])

    def test_historical_replay_dates_and_distinct_milestones(self):
        lengths = []
        for day in ('04','05','06','07'):
            official = load(DATA / 'issues' / f'2026-12-{day}.json')
            reviewed = load(DATA / 'editorial' / f'2026-12-{day}.json')
            self.assertFalse(any(r.get('replay') for r in official['events']))
            replay = [r for r in reviewed['events'] if r.get('replay')]
            lengths.append([len(r['evidenceTimeline']) for r in replay])
            for r in replay:
                self.assertTrue(all(n['locator'] and n['url'].startswith('https://') for n in r['evidenceTimeline']))
                stamp = datetime.fromisoformat(r['published'])
                self.assertTrue(datetime.fromisoformat(official['since']) <= stamp <= datetime.fromisoformat(official['cutoff']))
        self.assertEqual(lengths,[[1],[2],[],[3]])

    def test_confirmed_turn_can_lead_and_history_needs_a_dated_quote(self):
        lead = pipeline._build_base_story(self.release,False)
        geo = dict(self.release,title='两国签署和平协议',topic='政治',source_id='official',url='https://example.gov/statement',
                   role='机构发布',snippet='两国代表签署和平协议。')
        event = pipeline._build_base_story(geo,False)
        finalize_impact(event)
        self.assertGreater(impact_key(event),impact_key(lead))
        quotes=['2018年5月2日，双方签署停火协议。','双方此前已经签署协议。']
        nodes=dated_background(quotes,'2026-12-03','https://example.gov/statement')
        self.assertEqual([n['locator'] for n in nodes],quotes[:1])

    def test_photo_score_cannot_launder_unlicensed_or_thumbnail(self):
        media = {'caption':'发布会现场展示季度营收图表', 'alt':'季度营收图表', 'preview':True, 'sourceLocator':'图一', 'credit':'记者', 'sourceUrl':'https://publisher.example/results'}
        self.assertEqual(image_evaluation(media,'发布会现场展示季度营收',width=1200)['placement'],'large')
        self.assertEqual(image_evaluation(media,'发布会现场展示季度营收',width=100)['placement'],'omit')
        self.assertEqual(image_evaluation({**media,'preview':False},'季度营收',width=1200)['placement'],'omit')

    def test_market_archive_does_not_replace_replay_or_store_future_quotes(self):
        issue=load(DATA / 'issues/2026-12-07.json')
        snapshot=load(DATA / 'workbench/markets/2026-12-07.json')
        with TemporaryDirectory() as temp:
            path=Path(temp)
            self.assertTrue(bind_market(path,issue,snapshot,'fixture',historic=True))
            self.assertFalse(bind_market(path,issue,{**snapshot,'markets':[]},'retry',historic=True))
            self.assertEqual(load(path/'workbench/markets/2026-12-07.json')['archivedFrom'],'fixture')
        with TemporaryDirectory() as temp:
            self.assertFalse(bind_market(Path(temp),issue,{**snapshot,'asOfDate':'2026-12-07'},'later',historic=True))
            self.assertFalse(bind_market(Path(temp),issue,{**snapshot,'generatedAt':'2026-12-07T11:00+08:00'},'later',historic=True))

    def test_same_day_assessment_is_timed_from_original_before_source_quota(self):
        from unittest.mock import patch
        source = dict(id="independent",name="评测机构",section="评测",topic="AI",region="海外",
                      kind="rss",url="https://press.example/feed",role="独立评测",maxPerIssue=1)
        item = "https://artificialanalysis.ai/news/evaluation"
        feed = f"""<rss><channel><item><title>MiniMax M4 independent evaluation scores 47</title>
        <link>{item}</link><pubDate>2026-12-07</pubDate></item></channel></rss>"""
        start = datetime.fromisoformat("2026-12-06T20:00:00+08:00")
        cutoff = datetime.fromisoformat("2026-12-07T08:42:00+08:00")
        for timestamp, expected in [("2026-12-07T00:41:59Z",True),("2026-12-07T00:42:01Z",False),
                                    ("2026-12-07",False),("2026-12-07T03:00:00",False)]:
            with self.subTest(timestamp=timestamp):
                detail = f"""<script type="application/ld+json">{{"@type":"NewsArticle","url":"{item}",
                "datePublished":"{timestamp}","dateModified":"2026-12-07T05:00:00+08:00"}}</script>"""
                with patch.object(pipeline,"http_get",side_effect=lambda url,**kwargs: feed if url==source["url"] else detail):
                    rows,status=pipeline.fetch_source(source,start,cutoff)
                    self.assertEqual(status["status"],"正常")
                    eligible,_=confirm_release_times(rows,cutoff)
                self.assertEqual(bool(eligible),expected)
                if eligible:
                    self.assertTrue(eligible[0]["exact_time"])
                    self.assertEqual(eligible[0]["newsJudgment"]["kind"],"model-evaluation")
