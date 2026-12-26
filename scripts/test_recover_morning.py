"""Local, network-free interrupted morning collection fixtures."""
from datetime import datetime, timedelta
from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from cloud_desk import key, publisher_row, scaffold
from edition_quality import digest
from recover_morning import recover
from workbench_features import atomic_json, read_json


class InterruptedMorning(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.work = self.root/'logs/newsroom'
        self.data = self.root/'public/data'
        self.cache = self.root/'logs/article-sources'
        self.cache.mkdir(parents=True)
        self.day = '2026-12-22'
        self.base = self.work/self.day
        self.folder = self.base/'daily'
        self.cut = datetime.fromisoformat(self.day+'T09:30:00+08:00')
        self.start = self.cut+timedelta(minutes=14)
        self.end = self.start+timedelta(minutes=3)
        self.receipt = self.base/'collect-daily.json'
        self.run = dict(slot='daily',replay=False,cutoff=self.cut.isoformat(),
                        started=self.start.isoformat(),ended=self.end.isoformat(),
                        collection=[dict(script='cloud_desk.py',exit=2)])
        atomic_json(self.receipt,self.run)
        self.url = 'https://www.federalreserve.gov/news/frozen'
        self.path,self.original = self.add(self.url)
        self.enterContext(patch('urllib.request.OpenerDirector.open',side_effect=AssertionError('network')))
        self.enterContext(patch('socket.getaddrinfo',side_effect=AssertionError('dns')))
        self.enterContext(patch('source_articles.fetch',side_effect=AssertionError('fetch')))

    def add(self,url,channel='fed',stamp=None,**kwargs):
        stamp = stamp or self.cut-timedelta(days=1)
        raw = ('<html><head><meta property="article:published_time" content="'+stamp.isoformat()+'">'
               '<meta name="author" content="测试署名"></head><body><article><p>'+
               '本稿用于离线恢复测试，保留对应的发布方正文。'*18+'</p></article></body></html>').encode()
        row = dict(url=url,title='原件标题',source='美联储',topic='金融',region='海外',
                   source_id=channel,_publisherOnly=True,**kwargs)
        doc = publisher_row(row,raw)
        doc['digest']=digest(doc['blocks'])
        path = self.folder/'sources'/(key(url)+'.json')
        original = self.cache/(sha256(url.encode()).hexdigest()+'.html')
        original.write_bytes(raw)
        atomic_json(path,doc,mode=0o600)
        for idx,file in enumerate((original,path)):
            t = self.start.timestamp()+idx+1
            os.utime(file,(t,t))
        return path,original

    def replay(self,**opts):
        return recover(self.day,work=self.work,data=self.data,cache=self.cache,
                       now=self.end+timedelta(seconds=1),**opts)

    def test_default_recovery_reads_legacy_or_dated_originals_without_mixing(self):
        def recovered():
            packet = recover(self.day,work=self.work,data=self.data,now=self.end+timedelta(seconds=1))
            return [r['id'] for r in packet['candidates']]
        self.assertEqual(recovered(),[self.path.stem])
        dated = self.base/'article-sources'
        self.cache.rename(dated)
        self.assertEqual(recovered(),[self.path.stem])
        self.cache.mkdir()
        (dated/self.original.name).rename(self.original)
        self.assertEqual(recovered(),[])
        with self.assertRaisesRegex(ValueError,'没有可恢复'):
            recover(self.day,work=self.work,data=self.data,now=self.end+timedelta(seconds=1),apply=True)
        self.assertFalse((self.folder/'batch.json').exists())

    def test_dry_run_and_exclusive_first_apply_no_approvals(self):
        raw = self.path.read_bytes()
        packet = self.replay()
        self.assertEqual(packet['candidates'][0]['id'],self.path.stem)
        self.assertIsNone(packet['unread'])
        self.assertFalse(packet['offlineRecovery']['coverageComplete'])
        self.assertIn('openrouter.ai',packet['heldDomains'])
        self.assertFalse((self.folder/'batch.json').exists())
        self.assertEqual(self.replay(apply=True),packet)
        self.assertEqual(read_json(self.folder/'open-review.json')['counts']['未判'],1)
        self.assertEqual(self.path.read_bytes(),raw)
        self.assertFalse(self.data.exists())
        self.assertEqual((self.folder/'batch.json').stat().st_mode&0o777,0o600)
        with self.assertRaisesRegex(ValueError,'覆盖'):
            self.replay(apply=True)
        review = read_json(scaffold(self.folder,self.day,[self.path.stem]))
        self.assertEqual(review['recoveryBatch'],digest(packet))
        self.assertFalse(review['stories'][0]['reviewed'])

    def test_bad_url_time_channel_blocked_host_missing_cache_and_stale_files(self):
        self.add(self.url+'late',stamp=self.cut)
        self.add(self.url+'early',stamp=self.cut-timedelta(days=1,seconds=1))
        self.add('https://openrouter.ai/blocked','aihot-originals')
        self.add('https://www.ft.com/held','ft-markets')
        self.add('https://example.org/forged','fed')
        self.add(self.url+'missing')[1].unlink()
        self.add(self.url+'other')[1].write_bytes(b'<html></html>')
        stale,_ = self.add(self.url+'stale')
        os.utime(stale,(1,1))
        self.add(self.url+'alias')[0].rename(self.folder/'sources'/'invalid.json')
        atomic_json(self.folder/'holds.json',['ft.com'])
        packet = self.replay()
        self.assertEqual([r['id'] for r in packet['candidates']],[key(self.url)])
        self.assertEqual(len(packet['failed']),9)
        self.assertIn('ft.com',packet['heldDomains'])

    def test_inconsistent_or_missing_receipt_and_manual_interruption(self):
        for change in (dict(slot='2100'),dict(replay=True),dict(cutoff=self.end.isoformat()),
                       dict(collection=[dict(script='cloud_desk.py',exit=0)])):
            atomic_json(self.receipt,dict(self.run,**change))
            with self.assertRaises(ValueError):
                self.replay()
        self.receipt.unlink()
        with self.assertRaises(ValueError):
            self.replay()
        result = self.replay(started=self.run['started'],ended=self.run['ended'])
        self.assertTrue(result['offlineRecovery']['receiptMissing'])

    def test_end_unknown_bounded_by_actual_last_source(self):
        opts = dict(started=self.run['started'],through_last_file=True)
        with self.assertRaises(ValueError):
            self.replay(**opts)
        self.receipt.unlink()
        with self.assertRaises(ValueError):
            self.replay(**opts,ended=self.run['ended'])
        tick = self.path.stat().st_mtime_ns+456
        os.utime(self.path,ns=(tick,tick))
        packet = self.replay(**opts)
        self.assertEqual(len(packet['candidates']),1)
        proof = packet['offlineRecovery']
        self.assertIsNone(proof['ended'])
        self.assertTrue(proof['endUnknown'])
        self.assertEqual(proof['lastSavedNs'],self.path.stat().st_mtime_ns)

    def test_edited_originals_are_rejected_even_if_digest_is_recomputed(self):
        saved = read_json(self.path)
        for item in (dict(saved,digest='0'*64),dict(saved,byline='别名'),
                     dict(saved,sourcePage='https://example.org/other'),
                     dict(saved,published=(self.cut-timedelta(seconds=1)).isoformat()),
                     dict(saved,exact_time=False),dict(saved,blocks=[dict(kind='paragraph',text='重写'*200)])):
            if item['blocks']!=saved['blocks']:
                item['digest']=digest(item['blocks'])
            atomic_json(self.path,item)
            os.utime(self.path,(self.start.timestamp()+3,)*2)
            self.assertFalse(self.replay()['candidates'])
            with self.assertRaisesRegex(ValueError,'没有可恢复'):
                self.replay(apply=True)
        self.assertFalse((self.folder/'batch.json').exists())

    def test_daily_requires_a_real_dated_receipt_and_matching_source(self):
        detail = 'https://aihot.news/items/test'
        url = 'https://example.org/source'
        self.add(url,'aihot-daily',detailUrl=detail)
        self.assertEqual(len(self.replay()['candidates']),1)
        item = dict(title='原件标题',links=dict(aihot=detail,original=url))
        report = dict(date=self.day,generatedAt=self.cut.isoformat(),sections=[dict(items=[item])])
        record = dict(payload=report,verified=self.start.timestamp(),failures=0)
        def save():
            atomic_json(self.work/'aihot.json',dict(entries={'/api/v1/dailies/'+self.day:record}))
        save()
        batch = self.replay()
        self.assertEqual(len(batch['candidates']),2)
        self.assertEqual(batch['sources'][-1]['generatedAt'],report['generatedAt'])
        record['restricted']=True
        save()
        self.assertEqual(len(self.replay()['candidates']),1)
