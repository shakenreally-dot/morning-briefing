from datetime import date, datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock
from urllib.error import HTTPError

from edition_quality import digest
from fetch_market_and_arena import decode_quotes
from market_closes import SPECS, SHANGHAI, archive, collect, read_prices, review
from newsroom_shift import Shift
from workbench_features import atomic_json, read_json


def quote(ticker, stamp='2026-12-14 16:28:00', previous='100', change='1', pct='1', close='101'):
    parts = ['']*38
    parts[1:5] = [ticker,ticker,close,previous]
    parts[30:33] = [stamp,change,pct]
    return 'v_'+ticker+'="1'+'~'.join(parts)+'";'


def feed(**options):
    return '\n'.join(quote(t,**options.get(t,options.get(k,{})))
                     for k,(_,_,specs) in SPECS.items() for t,_,_ in specs)


def get_history(url, **kwargs):
    ticker = url.partition('param=')[2].split(',')[0]
    rows = [['2026-12-11',99,100,102,98,800],['2026-12-14',100,101,102,99,900]]
    return json.dumps({'code':0,'data':{ticker:{'day':rows}}})


class MarketCloseTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)/'data'
        self.options = dict(work=Path(folder.name)/'logs',data=self.data)
        self.day = date(2026,12,15)
        self.now = datetime(2026,12,15,9,0,tzinfo=SHANGHAI)
        self.file = self.options['work']/str(self.day)/'markets/quotes.json'
        self.destination = archive(self.data,self.day)
        self.get = Mock(return_value=feed(cn=dict(stamp='20261214150100')))

    def submit(self, batch, markets=('cn','us','hk'), **kwargs):
        return review(self.day,self.now,batch,markets,**self.options,**kwargs)

    def fetch(self):
        return collect(self.day,self.now,get=self.get,**self.options)

    def test_one_request_private_receipt_replay_and_write_once(self):
        result = self.fetch()
        self.get.assert_called_once()
        self.assertEqual(result['missing'],[])
        self.assertFalse(self.destination.exists())
        self.assertEqual(self.file.stat().st_mode & 0o077,0)
        refs = [('us','收市报道','https://example.com/markets','截至当天收盘'),
                ('NDX','历史记录','https://example.com/NDX','2026-12-14 收盘')]
        payload = self.submit(result['batch'],references=refs)
        self.assertEqual([len(m['indices']) for m in payload['markets']],[4,4,3])
        self.assertTrue(all(not m['news'] and not m['sectors'] for m in payload['markets']))
        self.assertEqual(payload['markets'][1]['indices'][3]['reference']['label'],'历史记录')
        self.assertEqual(payload['markets'][0]['indices'][0]['previousClose'],100)
        self.assertFalse(self.destination.exists())
        self.assertEqual(self.submit(result['batch'],references=refs,apply=True),payload)
        self.assertEqual(read_json(self.destination),payload)
        self.assertFalse((self.data/'market.json').exists())
        self.assertEqual(self.fetch(),dict(existing=True,missing=[]))
        self.get.assert_called_once()
        with self.assertRaisesRegex(ValueError,'不覆盖'):
            self.submit(result['batch'],apply=True)

    def test_invalid_window_batch_reference_or_edition_is_rejected(self):
        for at in (self.now-timedelta(seconds=1),self.now+timedelta(days=1),self.now.replace(tzinfo=None)):
            with self.assertRaises(ValueError):
                collect(self.day,at,get=self.get,**self.options)
        self.get.assert_not_called()
        code = self.fetch()['batch']
        for key,url in [('us','http://example.org'),('hk','https://user@example.org'),('nz','https://example.org')]:
            with self.assertRaisesRegex(ValueError,'收盘出处'):
                self.submit(code,references=[(key,'核价记录',url,'2026-12-14')])
        with self.assertRaises(ValueError):
            self.submit(code,('us','us'))
        with self.assertRaisesRegex(ValueError,'批次'):
            self.submit('old')
        paper = self.data/'issues'/f'{self.day}.json'
        atomic_json(paper,dict(date='2026-12-14'))
        with self.assertRaisesRegex(ValueError,'不覆盖'):
            self.submit(code)
        packet = read_json(self.file)
        packet['snapshot']['markets'][0]['indices'][0]['close'] = '123,456.78'
        atomic_json(self.file,packet)
        with self.assertRaisesRegex(ValueError,'批次'):
            self.submit(code)
        packet.pop('batch')
        new = digest(packet)
        atomic_json(self.file,dict(packet,batch=new))
        with self.assertRaisesRegex(ValueError,'原始行情'):
            self.submit(new)
        self.assertFalse(self.destination.exists())

    def test_closed_on_weekend_does_not_publish_friday_as_sunday(self):
        day = date(2026,12,13)
        options = {k:dict(stamp='2026-12-11 16:01:00') for k in SPECS}
        snapshot,_,_ = read_prices(day,self.now-timedelta(days=1),Mock(return_value=feed(**options)))
        self.assertEqual(len(snapshot['markets']),3)
        for market in snapshot['markets']:
            self.assertEqual(market['tradingDate'],'2026-12-11')
            self.assertEqual(market['status'],'closed')
            self.assertEqual(market['indices'],[])

    def test_hold_denial_and_do_not_probe_another_endpoint(self):
        for exc in [PermissionError('denied')] + [HTTPError('url',n,'held',{},None) for n in (401,403,429,451,503)]:
            get = Mock(side_effect=exc)
            snapshot,_,errors = read_prices(self.day-timedelta(days=1),self.now,get)
            self.assertIn('feed',errors)
            self.assertFalse(snapshot['markets'])
            get.assert_called_once()
        get = Mock(side_effect=[feed(cn=dict(stamp='20261215090500'),hk=dict(stamp='20261215090500')),
                                HTTPError('url',403,'held',{},None)])
        snapshot,_,_ = read_prices(self.day-timedelta(days=1),self.now,get)
        self.assertEqual(snapshot['missingMarkets'],['cn','hk'])
        self.assertEqual(get.call_count,2)

    def test_intraday_stale_bad_change_and_duplicate_quotes_cannot_pass(self):
        for bad in (dict(stamp='20261214155959'),dict(stamp='20261211160001'),dict(previous='inf'),
                    dict(stamp='20261214999999'),dict(pct='1.75'),dict(close='nan'),dict(change='-1')):
            self.get.return_value = feed(usNDX=bad)
            result = self.fetch()
            self.assertEqual(result['missing'],['us'])
            with self.assertRaisesRegex(ValueError,'已采集'):
                self.submit(result['batch'])
        self.assertNotIn('usNDX',decode_quotes(feed()+'\n'+quote('usNDX')))
        self.submit(result['batch'],['hk','cn'],apply=True)
        self.assertEqual(self.fetch(),dict(existing=True,missing=['us']))
        self.assertEqual(read_json(self.destination)['missingMarkets'],['us'])

    def test_rollover_fallback_and_conflicting_previous_close(self):
        for conflict in (False,True):
            quotes = feed(sh000001=dict(stamp='20261215090001'),
                          sz399001=dict(previous='99',change='2',pct='2.02') if conflict else {})
            get = Mock(side_effect=lambda url,**k: get_history(url) if 'param=' in url else quotes)
            snapshot,proof,errors = read_prices(self.day-timedelta(days=1),self.now,get)
            self.assertEqual(get.call_count,5)
            if conflict:
                self.assertIn('冲突',errors['cn'])
                self.assertEqual(snapshot['missingMarkets'],['cn'])
            else:
                self.assertEqual(proof['cn']['sz399006']['previousDate'],'2026-12-11')
                self.assertEqual(snapshot['missingMarkets'],[])

    def test_only_0900_exposes_its_private_checked_market_batch(self):
        result = self.fetch()
        run = Mock(return_value=json.dumps(result))
        shift = Shift('0900',self.now,**self.options,run=run)
        self.assertEqual(shift.markets()['action'],'review')
        run.assert_called_once_with('market_closes.py','collect')
        run.return_value = json.dumps(dict(result,batch='earlier'))
        self.assertEqual(shift.inspect('markets')['action'],'failed')
        run.return_value = json.dumps({'existing':True,'missing':['us']})
        self.assertEqual(shift.markets()['action'],'pending')
        self.assertFalse(self.destination.exists())
