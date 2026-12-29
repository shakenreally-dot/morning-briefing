"""Offline only. All HTTP goes to the fake opener below."""
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from email.message import Message
from io import BytesIO, StringIO
import json
import os
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import collection_pilot as pilot
import newsroom_network as network


END = datetime(2026, 12, 23, 9, 30, tzinfo=pilot.BEIJING)
START = END - timedelta(days=1)
RSS = b'''<rss><channel><item><title>Private example headline</title>
<link>https://example.org/private</link>
<pubDate>Tue, 22 Dec 2026 01:30:00 GMT</pubDate></item></channel></rss>'''


def response(raw):
    stream = BytesIO(raw)
    stream.headers = Message()
    stream.status = 200
    return stream


class PilotTests(unittest.TestCase):
    def setUp(self):
        self.opener = self.enterContext(patch('newsroom_network.build_opener')).return_value.open
        self.enterContext(patch.object(network, 'HELD_HOSTS', network.HELD_HOSTS))
        self.enterContext(patch('newsroom_handoff.day_holds', return_value=[]))
        self.enterContext(patch.dict(os.environ, {'PILOT_HOLD': ''}))
        os.environ.pop('NEWSROOM_SHIFT_DAY', None)

    def test_closed_window_in_beijing(self):
        self.assertEqual(pilot.window(END.astimezone(timezone.utc)), (START, END))
        self.assertEqual(pilot.window(END - timedelta(seconds=1)), (START - timedelta(days=1), START))

    def test_sina_uses_half_open_times_and_never_follows_links(self):
        records = [dict(title='公开报道标题', url=f'https://example.org/{i}', ctime=int(at.timestamp()))
                   for i, at in enumerate((START - timedelta(seconds=1), START,
                                           END - timedelta(seconds=1), END))]
        self.opener.return_value = response(json.dumps({'result': {'data': records}}).encode())
        report = pilot.probe('sina-finance', START, END)
        self.assertEqual(report[:3], (4, 2, 0))
        self.assertEqual(report.earliest, '2026-12-22T09:29+08:00')
        self.assertEqual(report.latest, '2026-12-23T09:30+08:00')
        self.opener.assert_called_once()

    def test_xinhua_counts_all_dated_candidates_beyond_the_preview(self):
        html = ''.join(f'<a href="/fortune/20261222/{i:032x}/c.html">财经新闻公开报道标题 {i}</a>'
                       for i in range(20))
        self.opener.return_value = response((html + html.replace('20261222', '20261221')).encode())
        self.assertEqual(pilot.probe('xinhua-fortune', START, END)[:3], (20, None, 20))
        self.opener.assert_called_once()

    def test_rss_timezone_and_missing_time(self):
        self.opener.return_value = response(RSS)
        self.assertEqual(pilot.probe('fed', START, END)[:3], (1, 1, 0))
        self.opener.return_value = response(RSS.replace(b'Tue, 22 Dec 2026 01:30:00 GMT', b'2026-12-22'))
        self.assertEqual(pilot.probe('cnbc-markets', START, END)[:3], (1, None, 1))

    def test_independent_failures_are_redacted_and_success_survives(self):
        refusal = HTTPError('private', 429, 'private response', {}, None)
        self.opener.side_effect = [refusal, pilot.Deadline(), response(RSS), response(b'<private>')]
        buf = StringIO()
        with redirect_stdout(buf):
            self.assertEqual(pilot.main(), 0)
        self.assertEqual([c.args[0].full_url for c in self.opener.call_args_list], list(pilot.LISTS.values()))
        output = buf.getvalue()
        self.assertNotIn('private', output.lower())
        self.assertNotIn('https:', output)
        for status in ('HTTP 429', '超时', '列表可读', '解析失败'):
            self.assertIn(status, output)

    def test_held_hosts_and_manual_exclusions_cannot_be_probed(self):
        with patch('newsroom_handoff.day_holds', return_value=['news.cn', 'sina.com.cn']), \
                patch.dict(os.environ, {'PILOT_HOLD': 'fed,cnbc-markets'}), redirect_stdout(StringIO()):
            self.assertEqual(pilot.main(), 2)
        self.opener.assert_not_called()
        self.assertTrue(network.CLOUD_HOLDS.issubset(network.HELD_HOSTS))

    def test_unverified_hold_input_or_handoff_fails_closed(self):
        with redirect_stdout(StringIO()):
            with patch.dict(os.environ, {'PILOT_HOLD': 'unknown-source'}):
                self.assertEqual(pilot.main(), 2)
            with patch('newsroom_handoff.day_holds', side_effect=ValueError):
                self.assertEqual(pilot.main(), 2)
        self.opener.assert_not_called()

    def test_only_one_get_even_on_retry_or_redirect(self):
        for destination in ('https://example.org/', pilot.LISTS['fed']):
            def redirect(req, timeout):
                network.NewsRedirects().redirect_request(req, None, 302, '', {}, destination)
                self.fail('A redirect was allowed')
            self.opener.side_effect = redirect
            self.assertIn('阻止', pilot.probe('fed', START, END)[3])
        self.opener.side_effect = ConnectionError
        with patch('newsroom_network.sleep'):
            self.assertIn('阻止', pilot.probe('xinhua-fortune', START, END)[3])
        self.assertEqual(self.opener.call_count, 3)

    def test_changed_configuration_cannot_expand_the_request_scope(self):
        with patch.object(pilot, 'CONFIG_PATH') as config:
            config.read_bytes.return_value = b'[{"id":"fed","kind":"rss","url":"https://example.org/"}]'
            self.assertEqual(pilot.probe('fed', START, END)[3], '配置变更')
        self.opener.assert_not_called()


if __name__ == '__main__':
    unittest.main()
