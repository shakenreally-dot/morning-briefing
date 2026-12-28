"""Offline rehearsal for an empty workspace after a lost cloud connection."""
from datetime import datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from cloud_desk import key
from edition_quality import digest
import morning_review
from morning_store import morning_work
import morning_transfer as transfer
import newsroom_network as network
from workbench_features import BEIJING, atomic_json, read_json


def seed(root, cutoff):
    """Create synthetic data in a NEW, disposable store; never use the live morning directory."""
    day = cutoff.date().isoformat()
    folder = root/day/'daily'
    folder.mkdir(mode=0o700,parents=True,exist_ok=False)
    rows = []
    for i in range(9):
        url = f'https://example.org/synthetic/{i}'
        blocks = [dict(kind='paragraph',text=f'合成测试样本 {i}。'*40)]
        doc = dict(url=url,blocks=blocks,digest=digest(blocks),exact_time=True,
                   published=(cutoff-timedelta(hours=1)).isoformat(),title=f'演练 {i}',source='测试')
        rows.append(dict(id=key(url),articleDigest=digest(doc)))
        atomic_json(folder/'sources'/(key(url)+'.json'),doc,mode=0o600)
    rest = [dict(url=f'https://example.org/untouched/{i}') for i in range(3)]
    batch = dict(date=day,mode='daily',since=(cutoff-timedelta(days=1)).isoformat(),
                 cutoff=cutoff.isoformat(),candidates=rows,sources=[dict(id='test')],
                 unread=3,remainingDigest=digest(rest),failed=[dict(error='测试')],
                 originalQueueMissing=True,readLinkStops={'https://example.org/held':403})
    atomic_json(folder/'batch.json',batch,mode=0o600)
    atomic_json(folder/'remaining.json',dict(batch=digest(batch),rows=rest),mode=0o600)
    atomic_json(folder/'outcomes.json',dict(batch=digest(batch),outcomes=[
        [rows[0]['id'],'剔除','演练旧稿'],[rows[1]['id'],'待补','演练时间待确认']]),mode=0o600)
    atomic_json(folder/'holds.json',['blocked.test'],mode=0o600)
    atomic_json(folder/'access.json',dict(date=day,limits=[
        dict(scope='url',target='https://example.org/blocked',reason='拒绝',evidence='演练')]),mode=0o600)
    return rows


class TransferTests(TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.old,self.new = self.tmp/'first',self.tmp/'second'
        for p in [self.old,self.new]:
            p.mkdir(mode=0o700)
        self.data,self.local = self.tmp/'data',self.tmp/'repo/logs/newsroom'
        self.now = datetime.now(BEIJING).replace(hour=12,minute=0,second=0,microsecond=0)
        self.day = self.now.date().isoformat()
        self.baseline = network.HELD_HOSTS
        self.enterContext(patch.object(network,'HELD_HOSTS',self.baseline))
        self.enterContext(patch.object(network,'HELD_LINKS',frozenset()))
        self.enterContext(patch.dict(os.environ,NEWSROOM_MORNING_STORE=str(self.old),NEWSROOM_SHIFT_DAY=self.day))
        self.enterContext(patch.object(morning_review,'advance_queue',side_effect=AssertionError('no collection')))
        self.enterContext(patch.object(network,'build_opener',side_effect=AssertionError('offline')))
        self.rows = seed(self.old,self.now.replace(hour=9,minute=30))
        self.folder = self.old/self.day/'daily'
        morning_work(self.day,self.local)
        self.capture()

    def capture(self):
        self.state = morning_review.review(self.now,work=self.old,data=self.data,advance=True)
        self.expected = self.state['checkpoint']
        self.info = transfer.save(self.now,self.old,self.data,self.expected)
        self.copy = self.new/self.info['file']
        self.copy.write_bytes((self.old/self.info['file']).read_bytes())
        self.sha = self.info['sha256']
        self.index = self.new/'independent.json'
        self.index.write_bytes(transfer.registration(read_json(self.old/self.info['receipt']),
                                                    'file_test12345','a'*40))

    def import_copy(self):
        return transfer.restore(self.now,self.new,self.data,self.expected,self.copy,self.sha,local=self.local,
                                index=self.index,file_id='file_test12345',commit='a'*40)

    def register_args(self):
        path = self.old/'downloaded.json'
        path.write_bytes(self.copy.read_bytes())
        return SimpleNamespace(date=self.day,input=path,sha256=self.sha,checkpoint=self.expected,
                               file_id='file_test12345',commit='a'*40,registration=None,legacy_v1=False)

    def register(self,args):
        return transfer.save(self.now,self.old,self.data,self.expected,register=args)

    def test_full_digests_survive_in_an_independent_record_and_verify_in_an_empty_store(self):
        note = self.old/self.info['receipt']
        self.assertEqual(note.stat().st_mode & 0o777,0o600)
        saved = read_json(note)
        self.assertEqual(saved['sha256'],self.sha)
        self.assertEqual(saved['checkpoint'],self.expected)
        self.assertEqual((saved['originals'],saved['unread'],saved['counts']['待补']),(9,3,1))
        self.assertNotIn('files',saved)
        self.assertNotIn('example.org',note.read_text())
        args = self.register_args()
        info = self.register(args)
        self.assertFalse(info['registrationReadBack'])
        index = self.old/info['registration']
        self.assertEqual(index.stat().st_mode & 0o777,0o600)
        self.assertNotIn(str(self.old),index.read_text())
        self.assertNotIn('example.org',index.read_text())
        args.registration = self.old/'returned-record.json'
        args.registration.write_bytes(index.read_bytes())
        self.assertTrue(self.register(args)['registrationReadBack'])
        other = self.new/'registration.json'
        other.write_bytes(args.registration.read_bytes())
        self.old.rename(self.tmp/'disconnected')
        record = read_json(other)
        self.assertEqual((record['fileId'],record['commit']),(args.file_id,args.commit))
        restored = transfer.restore(self.now,self.new,self.data,record['checkpoint'],self.copy,record['sha256'],
                                    index=other,file_id=args.file_id,commit=args.commit,local=self.local)
        self.assertTrue(restored['restored'])
        self.assertEqual(transfer.check(self.now,self.new,self.data,record['checkpoint'])['unread'],3)

    def test_new_snapshot_cannot_restore_or_audit_using_the_old_arguments(self):
        self.assertEqual(read_json(self.copy)['v'],2)
        args = self.register_args()
        args.input = self.copy
        for mode in (False,True):
            args.legacy_v1 = mode
            with self.assertRaises(ValueError):
                transfer.audit(self.now+timedelta(days=1),self.new,self.data,args,local=self.local)
            with self.assertRaises(ValueError):
                transfer.restore(self.now,self.new,self.data,self.expected,self.copy,self.sha,local=self.local,
                                 file_id=args.file_id,commit=args.commit,legacy_v1=mode)
        for missing in ('index','file_id','commit'):
            values = dict(file_id=args.file_id,commit=args.commit,index=self.index)
            values.pop(missing)
            with self.assertRaises(ValueError):
                transfer.restore(self.now,self.new,self.data,self.expected,self.copy,self.sha,local=self.local,
                                 **values)
        self.assertFalse((self.new/self.day).exists())

    def test_legacy_snapshot_requires_explicit_mode_and_complete_independent_inputs(self):
        old = read_json(self.old/self.info['file'])
        old['v'] = 1
        raw = json.dumps(old,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()
        sha = sha256(raw).hexdigest()
        self.copy.write_bytes(raw)
        args = self.register_args()
        args.input,args.sha256 = self.copy,sha
        with self.assertRaisesRegex(ValueError,'版本'):
            transfer.restore(self.now,self.new,self.data,self.expected,self.copy,sha,local=self.local,
                             index=self.index,file_id=args.file_id,commit=args.commit)
        with self.assertRaises(ValueError):
            transfer.restore(self.now,self.new,self.data,self.expected,self.copy,sha,local=self.local,
                             legacy_v1=True)
        args.legacy_v1 = True
        result = transfer.audit(self.now+timedelta(days=1),self.new,self.data,args,local=self.local)
        self.assertTrue(result['audited'])
        self.assertFalse((self.new/self.day).exists())
        self.assertTrue(transfer.restore(self.now,self.new,self.data,self.expected,self.copy,sha,
                        local=self.local,legacy_v1=True,file_id=args.file_id,commit=args.commit)['restored'])

    def test_registration_requires_both_original_receipt_and_distinct_returned_bytes(self):
        args = self.register_args()
        for change in (dict(input=self.old/self.info['file']),dict(file_id='https://example.org/private'),
                       dict(commit='4754246'),dict(sha256=self.sha[:20]),dict(sha256='f'*64)):
            with self.subTest(change=change),self.assertRaises(ValueError):
                self.register(SimpleNamespace(**{**vars(args),**change}))
        args.input.write_bytes(b'{}')
        with self.assertRaises(ValueError):
            self.register(args)
        args = self.register_args()
        note = self.old/self.info['receipt']
        note.rename(self.tmp/'missing')
        with self.assertRaises(ValueError):
            self.register(args)
        self.assertFalse(note.exists())
        self.assertFalse(list(self.old.glob('morning-register-*')))

    def test_bad_readback_cannot_replace_a_record_or_authorize_a_different_edition(self):
        args = self.register_args()
        index = self.old/self.register(args)['registration']
        raw = index.read_bytes()
        args.registration = index
        with self.assertRaises(ValueError):
            self.register(args)
        args.registration = self.old/'returned-record.json'
        args.registration.write_bytes(raw+b' ')
        with self.assertRaises(ValueError):
            self.register(args)
        other = self.new/'registration.json'
        other.write_bytes(raw)
        for file_id,commit in [('file_other123',args.commit),(args.file_id,'b'*40)]:
            with self.assertRaises(ValueError):
                transfer.restore(self.now,self.new,self.data,self.expected,self.copy,self.sha,
                                 local=self.local,index=other,file_id=file_id,commit=commit)
            self.assertFalse((self.new/self.day).exists())
        self.assertEqual(index.read_bytes(),raw)

    def test_historical_audit_verifies_in_scratch_and_never_reopens_a_past_shift(self):
        args = self.register_args()
        index = self.old/self.register(args)['registration']
        args.registration = self.new/'receipt.json'
        args.registration.write_bytes(index.read_bytes())
        args.input = self.copy
        later = self.now+timedelta(days=1)
        before = {p:p.read_bytes() for p in self.new.iterdir()}
        result = transfer.audit(later,self.new,self.data,args,local=self.local)
        self.assertEqual(result,dict(audited=True,day=self.day,originals=9,missing=0,unread=3,printed=0))
        with self.assertRaises(ValueError):
            transfer.audit(self.now,self.new,self.data,args,local=self.local)
        args.sha256 = self.sha[:20]
        with self.assertRaises(ValueError):
            transfer.audit(later,self.new,self.data,args,local=self.local)
        self.assertEqual(before,{p:p.read_bytes() for p in self.new.iterdir()})

    def test_returned_receipt_is_required_even_when_the_origin_has_the_download(self):
        args = self.register_args()
        shadow = self.old/self.info['receipt']
        shadow.write_text('{}')
        with self.assertRaises(ValueError):
            self.register(args)
        with self.assertRaises(ValueError):
            transfer.save(self.now,self.old,self.data,self.expected)
        self.assertEqual(shadow.read_text(),'{}')
        self.assertFalse(list(self.old.glob('morning-register-*')))

    def modify(self, edit):
        payload = read_json(self.copy)
        edit(payload)
        atomic_json(self.copy,payload)
        self.sha = sha256(self.copy.read_bytes()).hexdigest()

    def test_restore_after_loss_and_resume_same_packet_without_network(self):
        (self.folder/'unrelated-secret').write_text('NOT-IN-BUNDLE')
        (self.folder/'sources'/'unrelated.json').write_text('NOT-IN-BUNDLE')
        self.capture()
        self.assertNotIn('NOT-IN-BUNDLE',self.copy.read_text())
        self.assertNotIn(str(self.tmp),self.copy.read_text())
        self.assertEqual((self.old/self.info['file']).stat().st_mode & 0o777,0o600)
        self.old.rename(self.tmp/'unavailable')
        network.HELD_LINKS = frozenset()
        network.HELD_HOSTS = self.baseline
        os.environ['NEWSROOM_MORNING_STORE'] = str(self.new)
        self.assertEqual(morning_work(self.day,self.local),self.new)
        restored = self.import_copy()
        self.assertEqual((restored['originals'],restored['unread']),(9,3))
        self.assertFalse(restored['morning']['complete'])
        for url in ['https://blocked.test/a','https://example.org/held','https://example.org/blocked']:
            self.assertTrue(network.held_source(url))
        self.assertFalse(network.held_source('https://example.org/ok'))
        for path in (self.new/self.day).rglob('*.json'):
            self.assertEqual(path.stat().st_mode & 0o777,0o600)
        self.assertTrue(morning_review.review(self.now,work=self.new,data=self.data,
                                             expected=self.expected)['verified'])
        again = morning_review.review(self.now,work=self.new,data=self.data,advance=True)
        self.assertEqual(again['packet'],self.state['packet'])
        self.assertEqual(again['counts'],self.state['counts'])
        self.assertTrue((self.new/self.day/'daily'/again['packet']['file']).is_file())
        with self.assertRaisesRegex(ValueError,'禁止覆盖'):
            self.import_copy()

    def test_wrong_checksum_old_checkpoint_wrong_day_and_unknown_member(self):
        expected = self.expected
        self.expected = 'a'*64
        with self.assertRaisesRegex(ValueError,'checkpoint'):
            self.import_copy()
        self.expected = expected
        self.copy.write_bytes(self.copy.read_bytes()+b' ')
        with self.assertRaisesRegex(ValueError,'校验值'):
            self.import_copy()
        self.modify(lambda value:value.update(day='2000-01-01'))
        with self.assertRaisesRegex(ValueError,'日期'):
            self.import_copy()
        self.capture()
        self.modify(lambda value:value['files'].update({'../../unexpected.json':'{}'}))
        with self.assertRaisesRegex(ValueError,'清单'):
            self.import_copy()
        self.assertFalse((self.new/self.day).exists())
        self.assertFalse((self.new/'unexpected.json').exists())

    def test_removed_decision_or_lost_original_fails_even_with_new_file_checksum(self):
        for name in ['daily/outcomes.json','daily/sources/'+self.rows[-1]['id']+'.json',
                     'daily/remaining.json','daily/access.json','daily/holds.json']:
            self.capture()
            self.modify(lambda value:value['files'].pop(name))
            with self.assertRaises(ValueError):
                self.import_copy()
            self.assertFalse((self.new/self.day).exists())

    def test_known_missing_stays_missing_and_does_not_obstruct_next_originals(self):
        (self.folder/'sources'/(self.rows[2]['id']+'.json')).unlink()
        self.capture()
        result = self.import_copy()
        self.assertEqual((result['originals'],result['missing']),(8,1))
        self.assertFalse(result['morning']['complete'])

    def test_refuse_stale_newer_edition_and_new_holds(self):
        atomic_json(self.local/self.day/'daily/holds.json',['new.test'])
        with self.assertRaisesRegex(ValueError,'另有停采'):
            self.import_copy()
        self.assertFalse((self.new/self.day).exists())
        atomic_json(self.local/self.day/'daily/holds.json',[])
        atomic_json(self.data/'issues'/(self.day+'.json'),dict(date=self.day,frontPageIds=[],events=[]))
        with patch.object(morning_review,'check_public_morning'), self.assertRaises(ValueError):
            self.import_copy()
        self.assertFalse((self.new/self.day).exists())

    def test_only_changes_to_this_morning_reader_invalidate_the_transfer(self):
        sid = self.rows[1]['id']
        folder = self.data/'workbench/reading'
        atomic_json(self.data/'issues'/(self.day+'.json'),dict(date=self.day,frontPageIds=[sid],
                    events=[dict(id=sid,authority=dict(url='https://example.org/synthetic/1'))]))
        path = folder/(self.day+'.json')
        atomic_json(path,dict(articles={sid:dict(copy='original')}))
        with patch.object(morning_review,'check_public_morning'):
            self.capture()
            atomic_json(path,dict(articles={sid:dict(copy='changed')}))
            with self.assertRaisesRegex(ValueError,'阅读稿'):
                self.import_copy()
            atomic_json(path,dict(articles={sid:dict(copy='original'),'later':dict(copy='other')}))
            self.assertTrue(self.import_copy()['restored'])

    def test_local_access_added_after_save_cannot_be_replaced_by_old_package(self):
        for scope,target in [('url','https://example.org/added'),('domain','newer.test')]:
            atomic_json(self.local/self.day/'daily/access.json',dict(date=self.day,limits=[
                dict(scope=scope,target=target,reason='拒绝',evidence='重连前新增限制')]))
            with self.assertRaisesRegex(ValueError,'另有停采'):
                self.import_copy()
            with self.assertRaisesRegex(ValueError,'另有停采'):
                morning_work(self.day,self.local,writable=True)
            self.assertFalse((self.new/self.day).exists())

    def test_no_receipt_or_sensitive_fields_in_saved_or_restored_materials(self):
        atomic_json(self.folder.parent/'collect-daily.json',dict(authorization='synthetic-private'))
        self.capture()
        self.assertNotIn('collect-daily',self.copy.read_text())
        self.assertNotIn('synthetic-private',self.copy.read_text())
        for key in ['Authorization','access_token','X-API-Key','Cookie','clientSecret']:
            with self.assertRaisesRegex(ValueError,'敏感字段'):
                transfer.checked_content(json.dumps([{'meta':{key:'dummy'}}]))
        for text in ['https://demo.test/a?api%5Fkey=fake','https://demo.test/?x=1&amp;token=fake',
                     'https://demo.test/a?key=fake','https://demo.test/?auth=fake',
                     'https://name:dummy@demo.test/path','https://demo.test/?X-Amz-Signature=dummy']:
            for obj in [[text],{text:403}]:
                with self.assertRaisesRegex(ValueError,'访问凭据'):
                    transfer.checked_content(json.dumps(obj))
        self.modify(lambda value:value['files'].update({'daily/holds.json':'{"Authorization":"synthetic"}'}))
        with self.assertRaisesRegex(ValueError,'敏感字段'):
            self.import_copy()
        self.assertFalse((self.new/self.day).exists())
        path = self.folder/'morning-progress.json'
        atomic_json(path,dict(read_json(path),extra={'Authorization':'dummy'}))
        with self.assertRaisesRegex(ValueError,'敏感字段'):
            transfer.save(self.now,self.old,self.data,self.expected)

    def test_untrusted_links_and_signals_are_not_exported(self):
        parent = self.folder.parent/'intraday'
        parent.mkdir()
        (parent/'holds.json').symlink_to(self.folder/'holds.json')
        with self.assertRaisesRegex(ValueError,'链接'):
            self.capture()
        self.copy.unlink()
        self.copy.symlink_to(self.old/self.info['file'])
        with self.assertRaisesRegex(ValueError,'独立文件'):
            self.import_copy()
