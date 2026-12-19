"""Adversarial shift replays. No network and no changes to the published archive."""
from datetime import datetime, timedelta
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from desk_brief import account_for_candidates, published_progress
from newsroom_shift import SLOTS, Shift, assignment
from workbench_audit import (assess_chart, audit, current_packet, digest, editorial_gaps,
                             edition_facts, BEIJING, DATA, persist)
from workbench_features import atomic_json, read_json


class QualityAudit(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.now = datetime(2026,12,17,15,0,tzinfo=BEIJING)
        self.folder = self.root/'data/workbench'
        self.work = self.root/'logs/newsroom'

    def test_both_reference_editions_pass_without_new_publication(self):
        for day,count,pictures in [('14',15,5),('15',14,10)]:
            stats = edition_facts(DATA,'2026-12-'+day)
            self.assertGreaterEqual(stats['full'],count)
            self.assertGreaterEqual(stats['bodyPictures'],pictures)
            self.assertGreaterEqual(stats['distinctCovers'],10)
            self.assertEqual(editorial_gaps(stats),[])

    def test_high_quantity_cannot_hide_an_illustration_shortfall(self):
        result = editorial_gaps(dict(full=14,distinctCovers=4,illustratedStories=4,bodyPictures=2,
                                     sameDay=5,publishers={'example':8}))
        self.assertIn('差 6 张',result[0])
        self.assertEqual(len(result),4)
        issue = dict(frontPageIds=list(range(14)),events=[dict(id=n,media={'src':'same'}) for n in range(14)])
        self.assertEqual(published_progress(issue)['gap'],dict(stories=0,illustrated=9))

    def test_all_scored_does_not_hide_the_unfinished_photo(self):
        key = 'ab'*8
        batch = dict(mode='daily',date='2026-12-17',cutoff=self.now.isoformat(),
                     candidates=[dict(id=key,preview=True)],failed=[],unread=0)
        r = account_for_candidates(batch,{},dict(batch=digest(batch),outcomes=[[key,'待补','图注未核']]))
        self.assertEqual((r['openPictures'],r['pendingPictures'],r['pictureFollowup']),(0,1,[key]))

    def test_old_chart_requires_a_real_unchanged_probe_and_separate_timeline_clock(self):
        old = (self.now-timedelta(days=2)).isoformat()
        keys = list('abcdefghij')
        sync = dict(checkedAt=old,ranked=keys,primary={k:'r'+k for k in keys},selected=['a'])
        feed = dict(sync=sync,events=[dict(id='a',timelineAt=old)],
                    hotEvents=[dict(id=k,hotRank=i,heat=10-i) for i,k in enumerate(keys,1)])
        path = self.folder/'features.json'
        atomic_json(path,feed)
        task = dict(action='unchanged',counts={'checkedAt':old})
        def check():
            return assess_chart(self.root/'data',task,self.now-timedelta(minutes=1),self.now,
                                dict(checkedAt=self.now.isoformat(),primary=7,heatCount=10))
        self.assertTrue(all(gaps for _,gaps in check()))
        task['counts']['checkedAt'] = self.now.isoformat()
        self.assertFalse(any(gaps for _,gaps in check()))
        task['action']='review'
        sync['timelineCheckedAt']=self.now.isoformat()
        atomic_json(path,feed)
        (chart,hot),(timeline,independent) = check()
        self.assertEqual((chart['primaryFetched'],timeline['count']),(7,1))
        self.assertTrue(hot)
        self.assertFalse(independent)

    def test_index_only_review_keeps_a_complete_unchanged_chart_probe(self):
        old = (self.now-timedelta(days=2)).isoformat()
        at = self.now.replace(hour=17,minute=53).isoformat()
        keys = list('abcdefghij')
        atomic_json(self.folder/'features.json',dict(events=[dict(id='a',timelineAt=old)],
                    sync=dict(checkedAt=old,ranked=keys,primary={k:'r'+k for k in keys},selected=['a']),
                    hotEvents=[dict(id=k,hotRank=i,heat=10-i) for i,k in enumerate(keys,1)]))
        task = assignment('review','',checkedAt=at,ranks=0,heat=0,items=0,removed=0,order=False,
                          selectedIndex=dict(changed=True,applied=False,checkedAt=at))
        def check():
            return self.intraday_audit('1753',dict(feed=task))
        result = check()
        self.assertIn('selectedIndex',result['followup'])
        for name in ('hot','timeline'):
            self.assertNotIn(name,result['followup'])
            self.assertIn('verifiedUnchangedAt',result['sections'][name])
        for delta in (dict(checkedAt=old),dict(ranks=1),dict(items=None),dict(chartProblem={})):
            with self.subTest(delta=delta),patch.dict(task['counts'],delta):
                self.assertTrue({'hot','timeline'}<=check()['followup'].keys())

    def test_selected_index_requires_the_applied_file_not_the_preview(self):
        at = self.now.replace(hour=17,minute=53).isoformat()
        old = (self.now-timedelta(days=2)).isoformat()
        path = self.folder/'selected-index.json'
        rows = [dict(id='one',timelineAt=old,label='谷歌 · 发布'),dict(id='two',timelineAt=old)]
        snapshot = dict(checkedAt=at,items=rows)
        preview = dict(checkedAt=at,changed=True,applied=False,count=2,visible=1,
                       display=dict(title=0,label=1,localVersion=0))
        task = assignment('review','',checkedAt=at,selectedIndex=preview)
        def check():
            return self.intraday_audit('1753',dict(feed=task))
        self.assertIn('selectedIndex',check()['followup'])
        for bad in (None,dict(snapshot,checkedAt=old),dict(snapshot,checkedAt='2026-12-17T18:00:00+08:00'),
                    dict(snapshot,items=rows[:1]),dict(snapshot,items=[rows[0],rows[0]]),
                    dict(snapshot,items=[dict(id='one',timelineAt=old,title='谷歌发布大模型'),rows[1]])):
            with self.subTest(bad=bad):
                atomic_json(path,bad)
                self.assertIn('selectedIndex',check()['followup'])
        atomic_json(path,snapshot)
        before = path.read_bytes()
        for action in ('review','failed'):
            task['action'] = action
            result = check()
            self.assertIn('hot',result['followup'])
            self.assertIn('timeline',result['followup'])
            self.assertNotIn('selectedIndex',result['followup'])
            info = result['sections']['selectedIndex']
            self.assertTrue(info['archiveMatched'])
            self.assertEqual((info['count'],info['visible'],info['timeOnly']),(2,1,1))
            self.assertFalse(result['liveVerified'])
        for invalid in (None,dict(changed=None,error='ValueError'),dict(preview,checkedAt=old)):
            task['counts']['selectedIndex'] = invalid
            self.assertIn('selectedIndex',check()['followup'])
        self.assertEqual(path.read_bytes(),before)

    def test_unchanged_index_needs_its_own_current_probe_and_keeps_old_clock(self):
        at = self.now.replace(hour=17,minute=53).isoformat()
        old = (self.now-timedelta(days=2)).isoformat()
        path = self.folder/'selected-index.json'
        atomic_json(path,dict(checkedAt=old,items=[dict(id='one',timelineAt=old,label='谷歌 · 发布')]))
        preview = dict(checkedAt=at,changed=False,applied=False,count=1,visible=1,
                       display=dict(title=0,label=1,localVersion=0))
        task = assignment('review','',checkedAt=at,ranks=10,selectedIndex=preview)
        def check():
            return self.intraday_audit('1753',dict(feed=task))
        result = check()
        self.assertNotIn('selectedIndex',result['followup'])
        info = result['sections']['selectedIndex']
        self.assertEqual(info['sample'],old)
        self.assertIn('verifiedUnchangedAt',info)
        self.assertNotIn('archiveMatched',info)
        preview['checkedAt'] = old
        self.assertIn('selectedIndex',check()['followup'])
        del task['counts']['selectedIndex']
        self.assertIn('selectedIndex',check()['followup'])

    def test_invalid_shift_never_hides_partial_results(self):
        result = audit(self.root/'data',self.work,self.now,'1247',close=True)
        self.assertIn('shift',result['followup'])
        self.assertIn('daily',result['followup'])
        self.assertIn('boards',result['followup'])
        self.assertEqual(result['sections']['intraday']['state'],'未到时')
        self.assertFalse(result['liveVerified'])
        persist(result,self.work,self.now)
        path = self.work/'2026-12-17/shifts/1247/followup.json'
        self.assertEqual(path.stat().st_mode&0o777,0o600)
        self.assertEqual(read_json(path),result)

    def test_real_receipt_is_bound_to_its_shift_and_materials(self):
        shift = Shift('1200',self.now,work=self.work,data=self.root/'data')
        shift.feed=Mock(return_value=assignment('unchanged','核对',checkedAt=self.now.isoformat()))
        shift.dispatch()
        self.assertEqual(current_packet(shift.out,'1200',self.now)['slot'],'1200')
        with self.assertRaises(ValueError):
            current_packet(shift.out,'1200',self.now+timedelta(days=1))
        (shift.out/'desk.txt').write_text('替换')
        with self.assertRaises(ValueError):
            current_packet(shift.out,'1200',self.now)

    def intraday_audit(self, slot, desks, close=True):
        now = self.now.replace(hour=17,minute=53)
        packet = dict(started=now.isoformat(),desks=desks)
        with patch('workbench_audit.current_packet',return_value=packet):
            return audit(self.root/'data',self.work,now,slot,close=close)

    def test_missing_issue_is_blocked_before_fetch_even_with_saved_updates(self):
        run = Mock()
        shift = Shift('1700-news',self.now.replace(hour=17),work=self.work,data=self.root/'data',run=run)
        task = shift.inspect('intraday')
        run.assert_not_called()
        self.assertEqual(task['action'],'failed')
        updates = self.root/'data/updates/2026-12-17.json'
        for close in (False,True):
            if close:
                atomic_json(updates,dict(events=[dict(id='saved')]))
                before = updates.read_bytes()
            result = self.intraday_audit('1700-news',dict(intraday=task),close)
            self.assertEqual(result['followup']['intraday'],['缺正刊，取件前暂缓，候选数未核'])
            self.assertEqual(result['sections']['intraday'],dict(state='待核',candidates=None,
                             published=int(close),blockedBy='missing_issue',fetchStarted=False))
            if close:
                self.assertEqual(updates.read_bytes(),before)

    def test_failed_scan_and_partial_scan_are_distinct(self):
        task = assignment('failed','RuntimeError 取件中断')
        failed = self.intraday_audit('1700-news',dict(intraday=task))
        self.assertNotIn('blockedBy',failed['sections']['intraday'])
        self.assertNotIn('部分覆盖',str(failed['followup']['intraday']))
        task = assignment('pending','',candidates=0,coverage=dict(ok=['a'],held=['b']))
        partial = self.intraday_audit('1700-news',dict(intraday=task))
        self.assertIn('部分覆盖',str(partial['followup']['intraday']))
        self.assertEqual(partial['sections']['intraday']['candidates'],0)

    def test_late_audit_does_not_assume_an_intraday_scan(self):
        self.assertNotIn('intraday',SLOTS['1753'])
        desks = {key:assignment('unchanged','') for key in SLOTS['1753']}
        result = self.intraday_audit('1753',desks)
        self.assertEqual(result['sections']['intraday'],dict(state='待核',published=0,candidates=None))
        self.assertIn('不能凭空白认定无新增',str(result['followup']['intraday']))
        atomic_json(self.root/'data/updates/2026-12-17.json',dict(events=[dict(id='saved')]))
        self.assertEqual(self.intraday_audit('1753',desks)['sections']['intraday'],
                         dict(state='仅档案',published=1,candidates=None))
