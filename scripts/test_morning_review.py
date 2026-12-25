from datetime import datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import cloud_desk as desk
import morning_review as morning
from desk_brief import account_for_candidates
from edition_quality import digest
from shift_watch import assess
from workbench_features import BEIJING, atomic_json, read_json


class MorningReview(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.cut = datetime(2026, 12, 25, 9, 30, tzinfo=BEIJING)
        self.day = str(self.cut.date())
        self.folder = self.root/self.day/'daily'
        self.data = self.root/'data'
        self.enterContext(patch.object(morning, 'check_public_morning'))
        self.enterContext(patch.object(morning, 'activate_holds'))
        self.advance = self.enterContext(patch.object(morning, 'advance_queue'))
        self.next = [{'url':f'https://example.org/next/{i}'} for i in range(45)]
        self.docs = [self.original(i) for i in range(23)]
        self.rows = [dict(id=desk.key(d['url']),articleDigest=digest(d)) for d in self.docs]
        self.actions = [[r['id'],'待补','需确认原发时间'] for r in self.rows[1:6]]
        self.save()

    def original(self, i):
        blocks = [dict(kind='paragraph',text='原稿内容'*65)]
        doc = dict(url=f'https://example.org/{i}',blocks=blocks,exact_time=True,title='资料',
                   published=(self.cut-timedelta(seconds=20)).isoformat(),digest=digest(blocks),
                   byline='记者',privateCache='secret-path')
        atomic_json(self.folder/'sources'/(desk.key(doc['url'])+'.json'),doc)
        return doc

    def save(self, count=1):
        self.batch = dict(date=self.day,mode='daily',since=(self.cut-timedelta(days=1)).isoformat(),
                          cutoff=self.cut.isoformat(),candidates=self.rows,sources=[dict(id='example')],
                          unread=len(self.next),remainingDigest=digest(self.next),failed=[{}]*22)
        batch_id = digest(self.batch)
        atomic_json(self.folder/'batch.json',self.batch)
        atomic_json(self.folder/'remaining.json',dict(rows=self.next,batch=batch_id))
        atomic_json(self.folder/'outcomes.json',dict(batch=batch_id,outcomes=self.actions))
        atomic_json(self.data/'issues'/f'{self.day}.json',dict(
            date=self.day,frontPageIds=[r['id'] for r in self.rows[:count]],
            events=[dict(id=r['id'],authority=dict(url=d['url']))
                    for d,r in zip(self.docs[:count],self.rows[:count])]))

    def run_review(self, **kw):
        return morning.review(self.cut,work=self.root,data=self.data,**kw)

    def test_dec25_first_print_preserves_queue_and_originals(self):
        report = self.run_review(advance=True)
        self.assertEqual(report['counts'],dict(已刊=1,待补=5,未判=17,同题=0,剔除=0))
        self.assertEqual(report['morning'],dict(action='review',complete=False,printed=1,seats=9))
        self.assertEqual(report['unread'],45)
        self.assertEqual(len(report['packet']['included']),6)
        path = self.folder/report['packet']['file']
        self.assertEqual(path.stat().st_mode & 0o777,0o600)
        self.assertEqual(read_json(path)['originals'][0]['original']['blocks'],self.docs[6]['blocks'])
        self.assertNotIn('secret-path',path.read_text())
        self.assertNotIn('原稿内容',json.dumps(report,ensure_ascii=False))
        self.advance.assert_not_called()
        state = read_json(self.folder/'open-review.json')
        self.assertEqual(state['gap'],dict(stories=9,illustrated=0))
        self.assertFalse(state['canExtend'])
        with self.assertRaisesRegex(ValueError,'未判'):
            desk.next_pass(self.folder,self.cut,self.data)
        with self.assertRaisesRegex(ValueError,'禁止覆盖'):
            desk.collect(self.cut,work=self.root)
        rest = read_json(self.folder/'remaining.json')
        atomic_json(self.folder/'remaining.json',dict(rest,prior=digest([])))
        with patch.object(desk,'previous_urls',return_value=set()), \
                patch.object(desk,'current_features',return_value={}), patch.object(desk,'DATA',self.data), \
                patch.object(desk,'candidate') as take, self.assertRaisesRegex(ValueError,'未判'):
            desk.collect(self.cut,work=self.root,extend=True,limit=96)
        take.assert_not_called()

    def test_replacements_after_decisions_and_no_infinite_retry(self):
        self.actions.extend([r['id'],'剔除','同一旧事实'] for r in self.rows[6:])
        self.save()
        self.assertEqual(desk.next_pass(self.folder,self.cut,self.data),96)
        self.assertEqual(self.run_review()['morning']['action'],'extend')
        with self.assertRaisesRegex(ValueError,'没有缩短'):
            self.run_review(advance=True)
        def consume(cut):
            self.assertEqual(cut,self.cut)
            self.next.clear()
            doc = self.original(24)
            self.rows.append(dict(id=desk.key(doc['url']),articleDigest=digest(doc)))
            self.save()
        self.advance.side_effect = consume
        result = self.run_review(advance=True)
        self.assertEqual(result['packet']['included'],[self.rows[-1]['id']])
        self.assertEqual(result['counts']['待补'],5)

    def test_full_does_not_chase_photos(self):
        self.save(10)
        self.assertEqual(self.run_review(advance=True)['morning']['action'],'full')
        with self.assertRaisesRegex(ValueError,'续采条件'):
            desk.next_pass(self.folder,self.cut,self.data)
        self.advance.assert_not_called()

    def test_pending_and_missing_are_not_exhausted(self):
        self.next.clear()
        self.actions.extend([r['id'],'剔除','不在主题范围'] for r in self.rows[6:])
        self.save()
        self.assertEqual(self.run_review()['morning']['action'],'pending')
        self.actions = [[r['id'],'剔除','原媒体首发早于截点'] for r in self.rows]
        self.save()
        self.assertEqual(self.run_review()['morning']['action'],'exhausted')
        result = account_for_candidates(self.batch,{},dict(batch=digest(self.batch),outcomes=self.actions))
        self.assertEqual(result['morning']['action'],'missing')
        batch = dict(self.batch,unread=None,recoveryPlan='offline')
        result = account_for_candidates(batch,{},dict(batch=digest(batch),outcomes=self.actions))
        self.assertEqual(result['morning']['action'],'unknown')

    def test_bad_queue_cannot_close_or_read(self):
        atomic_json(self.folder/'remaining.json',dict(batch=digest(self.batch),rows=[]))
        with self.assertRaisesRegex(ValueError,'未读队列'):
            self.run_review(advance=True)
        self.advance.assert_not_called()

    def test_lost_first_queue_cannot_be_cleared_by_new_sample(self):
        root = self.root/'replacement'
        folder = root/self.day/'daily'
        rows = [dict(d,source='示例') for d in self.docs[:2]]
        with patch.object(desk,'load_sources',return_value=(rows,[dict(id='example')])), \
                patch.object(desk,'candidate',side_effect=lambda r,_,**kw:dict(r)), \
                patch.object(desk,'previous_urls',return_value=set()), \
                patch.object(desk,'current_features',return_value={}), patch.object(desk,'DATA',self.data):
            first = desk.collect(self.cut,limit=1,work=root)
            self.assertTrue(first['originalQueueMissing'])
            self.assertEqual(self.run_review_for(root)['morning']['action'],'extend')
            second = desk.collect(self.cut,limit=96,extend=True,work=root)
            self.assertTrue(second['originalQueueMissing'])
            self.assertEqual(second['unread'],0)
            atomic_json(folder/'outcomes.json',dict(batch=digest(second),outcomes=[
                [second['candidates'][1]['id'],'剔除','旧闻']]))
            state = self.run_review_for(root)
            self.assertEqual(state['morning']['action'],'unknown')
            self.assertFalse(state['morning']['complete'])

    def run_review_for(self, root):
        return morning.review(self.cut,work=root,data=self.data)

    def test_altered_or_held_copy_is_not_handed_to_reviewer(self):
        a,b = [r['id'] for r in self.rows[6:8]]
        atomic_json(self.folder/'sources'/(a+'.json'),dict(self.docs[6],byline='替换署名'))
        part = self.run_review(ids=[a,b])['packet']
        self.assertEqual(part['included'],[b])
        self.assertIn(a,part['missing'])
        atomic_json(self.folder/'holds.json',['example.org'])
        self.assertIsNone(self.run_review(ids=[b])['packet']['file'])
        with self.assertRaises(ValueError):
            self.run_review(ids=[self.rows[0]['id']])

    def test_separate_review_from_online_health(self):
        site = dict(daily='readable',dailyCount=1,home=True)
        self.assertTrue(assess(dict(daily='published'),site)['check_daily_review'])
        self.assertFalse(assess(dict(increment='published'),site)['check_daily'])
        site['dailyCount']=10
        self.assertTrue(assess(dict(daily='partial'),site)['check_daily_review'])
        self.assertFalse(assess(dict(daily='published'),site)['check_daily'])
