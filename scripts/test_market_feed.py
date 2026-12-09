"""Test close-date validation through the market snapshot entry point."""
from datetime import date, datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import check_publication as publication
import fetch_market_and_arena as feed


def quote(day):
    return dict(date=day, close=120, change=1, pct=0.84)


def snapshot_for_day():
    return {
        'asOfDate': '2026-12-08', 'generatedAt': '2026-12-09T09:00+08:00',
        'markets': [{'key': 'cn', 'status': 'open', 'tradingDate': '2026-12-08',
                     'indices': [{'symbol': '000001.SH', 'tradingDate': '2026-12-08'}]}],
    }


class MarketFeedTest(unittest.TestCase):
    def test_cloud_market_job_binds_verified_closes_before_the_edition_and_once(self):
        day = date(2026, 12, 9)
        now = datetime.fromisoformat('2026-12-09T01:00:00+00:00')
        snapshot = snapshot_for_day()
        with TemporaryDirectory() as directory, patch.object(feed, 'build_market_data', return_value=snapshot) as fetch:
            data = Path(directory)
            feed.archive_market_day(data, day, now)
            fetch.assert_called_once_with(date(2026, 12, 8))
            archive = data / f'{publication.MARKET_ARCHIVE}/{day}.json'
            original = archive.read_bytes()
            publication.verify_market_snapshot(archive, day.isoformat())
            self.assertEqual(json.loads(original)['editionDate'], day.isoformat())
            self.assertEqual(json.loads((data / 'market.json').read_bytes()), snapshot)

            feed.archive_market_day(data, day, now)
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(archive.read_bytes(), original)

    def test_cloud_market_job_preserves_previous_snapshot_when_early_historical_or_empty(self):
        today = date(2026, 12, 9)
        early = datetime.fromisoformat('2026-12-09T00:59:00+00:00')
        now = datetime.fromisoformat('2026-12-09T01:00:00+00:00')
        snapshot = snapshot_for_day()
        with TemporaryDirectory() as directory, patch.object(feed, 'build_market_data', return_value={**snapshot, 'markets': []}) as fetch:
            data = Path(directory)
            previous = json.dumps({**snapshot, 'asOfDate': '2026-12-07', 'generatedAt': '2026-12-08T09:00+08:00'})
            path = data / 'market.json'
            path.write_text(previous)
            feed.archive_market_day(data, today, early)
            feed.archive_market_day(data, date(2026, 12, 8), now)
            fetch.assert_not_called()
            feed.archive_market_day(data, today, now)
            fetch.assert_called_once()
            self.assertEqual(path.read_text(), previous)
            self.assertFalse((data / publication.MARKET_ARCHIVE).exists())

    def test_partial_archive_refills_only_a_share_through_the_native_job(self):
        day = date(2026, 12, 9)
        now = datetime.fromisoformat('2026-12-09T09:30:00+08:00')
        snapshot = snapshot_for_day()
        us = {**snapshot['markets'][0], 'key': 'us', 'indices': [{'symbol': 'IXIC'}]}
        hk = {**snapshot['markets'][0], 'key': 'hk', 'indices': [{'symbol': 'HSI'}]}
        partial = {**snapshot, 'editionDate': day.isoformat(), 'markets': [us, hk], 'missingMarkets': ['cn']}
        bars = [['2026-12-07', '99', '100', '101', '98', '10'],
                ['2026-12-08', '102', '101.5', '103', '100', '10']]

        def history(url, **kwargs):
            code = url.split('param=')[1].split(',')[0]
            return json.dumps({'code': 0, 'data': {code: {'day': bars}}})

        with (TemporaryDirectory() as directory, patch.object(feed, 'fetch_text', side_effect=history) as fetch,
              patch.object(feed, 'parse_tencent_quotes') as live):
            data = Path(directory)
            fallback = data / 'market.json'
            fallback.write_bytes(b'unchanged fallback')
            archive = data / f'{publication.MARKET_ARCHIVE}/{day}.json'
            archive.parent.mkdir(parents=True)
            archive.write_text(json.dumps(partial))
            feed.archive_market_day(data, day, now)
            publication.verify_market_snapshot(archive, day.isoformat())
            first_result = archive.read_bytes()
            actual = json.loads(first_result)
            self.assertEqual(actual['markets'][1:], [us, hk])
            self.assertEqual(actual['missingMarkets'], [])
            self.assertEqual((actual['generatedAt'], fallback.read_bytes()),
                             (partial['generatedAt'], b'unchanged fallback'))
            cn = actual['markets'][0]
            self.assertEqual((cn['key'], cn['tradingDate'], cn['sourceNote']),
                             ('cn', '2026-12-08', feed.A_SHARE_HISTORY_SOURCE))
            self.assertEqual([index['symbol'] for index in cn['indices']],
                             ['000001.SH', '399001.SZ', '399006.SZ', '000688.SH'])
            self.assertEqual([(row['close'], row['change'], row['pct']) for row in cn['indices']],
                             [('101.50', '+1.50', 1.5)] * 4)

            feed.archive_market_day(data, day, now)
            self.assertEqual(archive.read_bytes(), first_result)
            self.assertEqual(fetch.call_count, 4)
            live.assert_not_called()

    def test_partial_archive_ignores_missing_invalid_or_mismatched_a_share_history(self):
        day = date(2026, 12, 9)
        now = datetime.fromisoformat('2026-12-09T09:30:00+08:00')
        snapshot = snapshot_for_day()
        us = {**snapshot['markets'][0], 'key': 'us', 'indices': [{'symbol': 'IXIC'}]}
        partial = {**snapshot, 'editionDate': day.isoformat(), 'markets': [us], 'missingMarkets': ['cn', 'hk']}
        prior = ['2026-12-07', '99', '100', '101', '98', '10']
        target = ['2026-12-08', '102', '101.5', '103', '100', '10']
        cases = {
            'missing index bars': [],
            'stale or closed session': [prior],
            'future date': [prior, ['2026-12-09', *target[1:]]],
            'zero-volume bar': [prior, [*target[:-1], '0']],
            'duplicate date': [prior, target, target],
            'inconsistent previous session': [['2026-12-04', *prior[1:]], target],
            'adjusted only': None,
        }
        with TemporaryDirectory() as directory:
            data = Path(directory)
            archive = data / f'{publication.MARKET_ARCHIVE}/{day}.json'
            archive.parent.mkdir(parents=True)
            archive.write_text(json.dumps(partial))
            original = archive.read_bytes()
            for label, star_bars in cases.items():
                with self.subTest(label=label):
                    def history(url, **kwargs):
                        code = url.split('param=')[1].split(',')[0]
                        bars = star_bars if code == 'sh000688' else [prior, target]
                        dataset = {'day': bars} if bars is not None else {'qfqday': [prior, target]}
                        return json.dumps({'code': 0, 'data': {code: dataset}})

                    with patch.object(feed, 'fetch_text', side_effect=history):
                        feed.archive_market_day(data, day, now)
                    self.assertEqual(archive.read_bytes(), original)

            with patch.object(feed, 'fetch_text') as fetch:
                self.assertEqual(feed.fetch_a_share_history(date(2026, 12, 6), now), {})
                self.assertEqual(feed.fetch_a_share_history(day, now), {})
                archive.write_bytes(b'[]')
                feed.archive_market_day(data, day, now)
                self.assertEqual(archive.read_bytes(), b'[]')
                fetch.assert_not_called()

    def test_pages_verification_requires_same_day_market_archive_even_before_the_edition(self):
        with TemporaryDirectory() as directory:
            data = Path(directory)
            market = data / publication.MARKET_ARCHIVE / '2026-12-09.json'
            market.parent.mkdir(parents=True)
            market.write_text(json.dumps({**snapshot_for_day(), 'editionDate': '2026-12-09'}))
            feature = data / publication.FEATURES_PATH
            feature.write_text('{}')
            previous = {'2026-12-08': {'date': '2026-12-08', 'issueNumber': '第 012 期', 'storyCount': 26}}
            public = {'deploy-version.txt': b'revision', '': b'<title>Shaken Workbench',
                      f'data/{publication.FEATURES_PATH}': b'{}'}
            with (patch.object(publication, 'ARCHIVE', data), patch.object(publication, 'load_archive', return_value=previous),
                  patch.object(publication, 'fetch_index', return_value=previous),
                  patch.object(publication, 'verify_public_issues', return_value=[]),
                  patch.object(publication, 'fetch', side_effect=lambda _, path: public.get(path))):
                with self.assertRaisesRegex(publication.PublicationError, 'workbench/markets/2026-12-09.json'):
                    publication.verify_site('public', '', 'revision')
                public[f'data/{publication.MARKET_ARCHIVE}/2026-12-09.json'] = market.read_bytes()
                self.assertIn('版本 revision', publication.verify_site('public', '', 'revision'))

    def test_partial_markets_exclude_wrong_day_indices_and_sectors(self):
        target = date(2026, 12, 3)
        quotes = {
            'sh000001': quote('2026-12-04'), 'sz399001': quote('2026-12-03'),
            'usIXIC': quote('2026-12-03'), 'usNDX': quote('2026-12-02'),
            'usXLK': quote('2026-12-03'), 'usSMH': quote('2026-12-04'),
            'hkHSI': quote('2026-12-03'), 'hkHSTECH': quote('2026-12-04'),
        }
        eastmoney_rows = json.dumps({'data': {'diff': [
            dict(f2=3200, f3=0.4, f4=12, f124=datetime(2026, 12, 4, 16, 5, tzinfo=feed.SHANGHAI).timestamp()),
            dict(f2=3190, f3=0.3, f4=9, f124=datetime(2026, 12, 3, 12, 5, tzinfo=feed.SHANGHAI).timestamp()),
            dict(f2=3180, f3=0.1, f4=3, f124=datetime(2026, 12, 3, 16, 2, tzinfo=feed.SHANGHAI).timestamp()),
        ]}})
        with (patch.object(feed, 'parse_tencent_quotes', return_value=quotes),
              patch.object(feed, 'fetch_text', return_value=eastmoney_rows),
              patch.object(feed, 'fetch_a_share_sectors', return_value=[]),
              patch.object(feed, 'fetch_hk_sectors', return_value=[]),
              patch.object(feed, 'fetch_auto_session_news', return_value=[])):
            snapshot = feed.build_market_data(target)
        markets = {market['key']: market for market in snapshot['markets']}
        self.assertEqual([row['symbol'] for row in markets['cn']['indices']], ['399001.SZ'])
        self.assertIn('上证指数', markets['cn']['missingIndices'])
        self.assertEqual([row['symbol'] for row in markets['us']['indices']], ['IXIC'])
        self.assertEqual([row['code'] for row in markets['us']['sectors']], ['XLK'])
        self.assertEqual([(row['symbol'], row['close']) for row in markets['hk']['indices']],
                         [('HSI', '120.00'), ('HSCI', '3,180.00')])
        self.assertEqual(markets['cn']['sessionNote'], '正常交易日')
        self.assertEqual(markets['hk']['sessionNote'], '正常交易日')

    def test_missing_weekday_is_not_classified_as_an_exchange_closure(self):
        quotes = {'usIXIC': quote('2026-12-04'), 'hkHSI': quote('2026-12-04')}
        with (patch.object(feed, 'parse_tencent_quotes', return_value=quotes),
              patch.object(feed, 'fetch_a_share_history', return_value={})):
            weekday = feed.build_market_data(date(2026, 12, 3))
            weekend = feed.build_market_data(date(2026, 12, 6))
        self.assertEqual(weekday['markets'], [])
        self.assertCountEqual(weekday['missingMarkets'], ['cn', 'hk', 'us'])
        self.assertEqual(weekend['missingMarkets'], ['cn'])
        self.assertTrue(all(row['status'] == 'closed' and not row['indices'] for row in weekend['markets']))

    def test_market_news_use_exchange_local_date_and_require_source_timestamp(self):
        def report(title, day, hour):
            stamp = datetime(2026, 12, day, hour, tzinfo=feed.SHANGHAI)
            return dict(title=title, ctime=int(stamp.timestamp()), url='https://finance.sina.com.cn/article')

        rows = [report('美股未来的新闻', 4, 14), report('美股上一日新闻', 3, 9),
                report('美股当期收盘', 4, 5), {'title': '美股无日期', 'url': 'https://finance.sina.com.cn/missing'}]
        with patch.object(feed, 'fetch_text', return_value=json.dumps({'result': {'data': rows}})):
            picked = feed.fetch_auto_session_news('us', date(2026, 12, 3))
        self.assertEqual([row['title'] for row in picked], ['美股当期收盘'])

    def test_missing_public_snapshot_redeploys_only_if_the_issue_has_a_local_snapshot(self):
        edition_id = '2026-12-03'
        body = (feed.DATA_OUT / f'issues/{edition_id}.json').read_bytes()
        market_path = f'{publication.MARKET_ARCHIVE}/{edition_id}.json'
        snapshot = (feed.DATA_OUT / market_path).read_bytes()
        meta = {edition_id: {key: json.loads(body)[key] for key in publication.METADATA}}
        with TemporaryDirectory() as directory:
            archive = Path(directory)
            issue_path = archive / f'issues/{edition_id}.json'
            issue_path.parent.mkdir()
            issue_path.write_bytes(body)
            archived_market = archive / market_path
            archived_market.parent.mkdir(parents=True)
            archived_market.write_bytes(snapshot)
            public_files = {f'data/issues/{edition_id}.json': body}
            with (patch.object(publication, 'ARCHIVE', archive),
                  patch.object(publication, 'fetch_index', return_value=meta),
                  patch.object(publication, 'fetch', side_effect=lambda _, path: public_files.get(path))):
                self.assertEqual(publication.decide('public', meta, edition_id)[0], 'deploy')
                public_files[f'data/{market_path}'] = snapshot
                self.assertEqual(publication.decide('public', meta, edition_id)[0], 'live')
                archived_market.unlink()
                public_files.pop(f'data/{market_path}')
                self.assertEqual(publication.decide('public', meta, edition_id)[0], 'live')

    def test_publication_rejects_cross_date_snapshot_or_quote(self):
        original = feed.DATA_OUT / f'{publication.MARKET_ARCHIVE}/2026-12-03.json'
        publication.verify_market_snapshot(original, '2026-12-03')
        with TemporaryDirectory() as directory:
            archive = Path(directory) / original.name
            old = json.loads(original.read_bytes())
            old['markets'][0]['indices'][0]['tradingDate'] = '2026-12-01'
            archive.write_text(json.dumps(old))
            with self.assertRaises(publication.PublicationError):
                publication.verify_market_snapshot(archive, '2026-12-03')
            with self.assertRaises(publication.PublicationError):
                publication.verify_market_snapshot(original, '2026-12-04')


if __name__ == '__main__':
    unittest.main()
