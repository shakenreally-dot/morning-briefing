from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from edition_quality import digest
import intraday_packet
from newsroom_shift import Shift, SLOTS, assignment, editor_request, load, run_script
from workbench_features import atomic_json, BEIJING


class ShiftTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.now = datetime(2026,12,15,17,55,tzinfo=BEIJING)
        self.data = self.base / 'public/data'
        self.run = Mock()

    def make(self, slot='1000', now=None):
        return Shift(slot, now or self.now, data=self.data, work=self.base/'work', run=self.run)

    def test_first_window_precedes_both_workers_and_survives_interruption(self):
        import newsroom_network as net
        start = self.now.replace(hour=10,minute=0,second=13,microsecond=897193)
        shift = self.make(now=start)
        folder = shift.base/'daily'
        path = folder/'window.json'
        atomic_json(shift.base/'intraday/holds.json',['earlier.example'])
        shift.held_domains = ['explicit.example']
        seen = {}
        def stop(name,*args):
            seen[name] = load(path) if path.exists() else None
            raise KeyboardInterrupt
        self.run.side_effect = stop
        with patch.object(net,'HELD_HOSTS',net.HELD_HOSTS), self.assertRaises(KeyboardInterrupt):
            shift.dispatch()
        self.assertEqual(set(seen),{'broker_desk.py','cloud_desk.py'})
        self.assertIsNotNone(seen['broker_desk.py'])
        window = load(path)
        self.assertTrue(all(record==window for record in seen.values()))
        self.assertEqual(path.stat().st_mode & 0o777,0o600)
        self.assertEqual(window.pop('checksum'),digest(window))
        self.assertEqual(window['since'],'2026-12-14T00:00:00+08:00')
        self.assertEqual(window['cutoff'],start.isoformat())
        self.assertEqual(window['slot'],'1000')
        self.assertEqual(window['heldDomains'],net.checked_holds([*net.HELD_HOSTS,'earlier.example','explicit.example']))
        self.assertFalse(window['retryAuthorized'])
        self.assertNotIn('batch',window)
        self.assertFalse((folder/'batch.json').exists())
        self.assertEqual(shift.saved_only()['desks']['daily']['action'],'failed')
        self.assertTrue(any(c.args[:4]==('cloud_desk.py','daily','--cutoff',start.isoformat())
                            for c in self.run.call_args_list))
        self.run.reset_mock()
        before = path.read_bytes()
        with patch.object(net,'HELD_HOSTS',net.HELD_HOSTS):
            self._assert_daily_isolated(self.make(),'平台拒绝')
        self.assertEqual(path.read_bytes(),before)

    def test_no_silent_window_on_unverified_late_shift_or_partial_receipt(self):
        late = self.make('1247')
        path = late.base/'daily/window.json'
        with self.assertRaisesRegex(ValueError,'跨班无原批'):
            late.daily()
        self.assertFalse(path.exists())
        early = self.make()
        atomic_json(early.out/'daily.ready.json',dict(task=dict(action='failed')))
        with self.assertRaisesRegex(ValueError,'原截点'):
            early.daily()
        self.run.assert_not_called()
        self.assertFalse(path.exists())

    def test_authorized_first_daily_cannot_replace_a_partial_window(self):
        shift = Shift('1247',self.now,work=self.base/'work',data=self.data,run=self.run,first_daily=True)
        path = shift.base/'daily/window.json'
        self.run.side_effect = RuntimeError('interrupted')
        with self.assertRaisesRegex(RuntimeError,'interrupted'):
            shift.daily()
        self.assertEqual(load(path)['cutoff'],self.now.isoformat())
        atomic_json(path,dict(slot='1247'))
        with self.assertRaisesRegex(ValueError,'平台拒绝'):
            shift.daily()
        self.assertEqual(load(path),dict(slot='1247'))
        self.run.assert_called_once()

    def test_legacy_failed_receipt_does_not_supply_a_new_cutoff(self):
        shift = self.make()
        # A complete old assignment can contain a failed desk with no original timestamp.
        shift.out.mkdir(parents=True)
        (shift.out/'desk.txt').write_text('fixture')
        result = dict(slot='1000',scheduled=shift.at.isoformat(),materials=digest('fixture'),
                      desks={key:assignment('failed','interrupted') for key in SLOTS['1000']})
        atomic_json(shift.out/'assignments.json',dict(result,signature=digest(result)))
        daily = shift.dispatch('daily')['desks']['daily']
        self.assertEqual(daily['action'],'failed')
        self.assertIn('原截点',daily['note'])
        self.assertEqual(shift.saved_only()['desks']['daily'],daily)
        self.run.assert_not_called()
        self.assertFalse((shift.base/'daily/window.json').exists())

    def _assert_daily_isolated(self, shift, reason):
        others = [key for key in SLOTS[shift.slot] if key!='daily']
        order = []
        def finish(key):
            order.append(key)
            return assignment('unchanged','checked')
        for key in others:
            setattr(shift,key,Mock(side_effect=lambda key=key: finish(key)))
        desks = shift.dispatch()['desks']
        self.assertEqual(order,others)
        self.assertTrue(all(desks[key]['action']=='unchanged' for key in others))
        self.assertEqual(desks['daily']['action'],'failed')
        self.assertIn(reason,desks['daily']['note'])
        self.assertEqual(shift.saved_only()['desks'],desks)
        self.run.assert_not_called()

    def test_window_write_failure_isolated_before_independent_desks(self):
        shift = Shift('1247',self.now,work=self.base/'work',data=self.data,run=self.run,first_daily=True)
        path = shift.base/'daily/window.json'
        writes = []
        def save(dest,*args,**kwargs):
            if dest==path:
                writes.append(dest)
                self.assertFalse(shift.brokers.called)
                raise OSError('window unavailable')
            return atomic_json(dest,*args,**kwargs)
        with patch('newsroom_shift.atomic_json',side_effect=save):
            self._assert_daily_isolated(shift,'window unavailable')
        self.assertEqual(writes,[path])
        self.assertFalse(path.exists())

    def test_existing_window_blocks_only_daily(self):
        shift = self.make()
        path = shift.base/'daily/window.json'
        atomic_json(path,dict(slot='1000',status='window-only'),mode=0o600)
        before = path.read_bytes()
        self._assert_daily_isolated(shift,'平台拒绝')
        self.assertEqual(path.read_bytes(),before)
        with self.assertRaisesRegex(ValueError,'平台拒绝'):
            self.make().daily()
        self.run.assert_not_called()

    def test_saved_ordinary_batch_keeps_its_window(self):
        shift = self.make('1247')
        stamp = self.now.replace(hour=10,minute=0,microsecond=937122).isoformat()
        folder = shift.base/'daily'
        path = folder/'window.json'
        atomic_json(path,dict(slot='1000',cutoff=stamp,status='window-only'),mode=0o600)
        atomic_json(folder/'batch.json',dict(mode='daily',date=shift.day,cutoff=stamp,unread=0,
                    candidates=[dict(id=f'{i:016x}',pictures=1) for i in range(15)],failed=[],
                    sources=[dict(id='aihot-daily',generatedAt='2026-12-15T00:00:00Z')]))
        (folder/'brief.txt').write_text('fixture')
        before = path.read_bytes()
        for key in SLOTS[shift.slot]:
            if key!='daily':
                setattr(shift,key,Mock(return_value=assignment('unchanged','checked')))
        daily = shift.dispatch()['desks']['daily']
        self.assertTrue(daily['counts']['resumed'])
        self.assertEqual(daily['counts']['cutoff'],stamp)
        self.assertEqual(path.read_bytes(),before)
        with self.assertRaisesRegex(ValueError,'原截点'):
            self.make().daily()
        self.run.assert_not_called()

    def test_window_interruption_is_not_a_desk_failure(self):
        shift = self.make()
        with patch('newsroom_shift.atomic_json',side_effect=KeyboardInterrupt), \
                patch('newsroom_shift.ThreadPoolExecutor') as workers, self.assertRaises(KeyboardInterrupt):
            shift.dispatch()
        workers.assert_not_called()
        self.run.assert_not_called()

    def test_beijing_boundary_and_two_independent_five_pm_shifts(self):
        early = datetime(2026,12,15,8,59,59,tzinfo=timezone.utc)
        for name in ('1700-feed','1700-news','1753'):
            with self.assertRaisesRegex(ValueError,'尚未到'):
                self.make(name,early)
        with self.assertRaisesRegex(ValueError,'时区'):
            self.make('1000',self.now.replace(tzinfo=None))
        self.assertEqual(SLOTS['1700-news'], ('intraday',))
        self.assertEqual(SLOTS['1700-feed'], ('feed',))
        self.assertNotIn('daily', SLOTS['0900'])
        self.assertEqual(SLOTS['1247'], SLOTS['1753'])

    def test_editor_request_is_explicit_and_distinct_from_runtime(self):
        for slot in SLOTS:
            request = editor_request(slot)
            self.assertEqual(request['model'],'GPT-6.3 Astra')
            self.assertEqual(request['modelId'],'gpt-6.3-astra')
            self.assertTrue(request['delegateIfUnverified'])
            self.assertEqual(request['allowedEfforts'],['medium','high'])
            self.assertEqual(request['defaultEffort'],'high' if slot in ('1000','1700-news') else 'medium')
        shift = self.make('1200')
        shift.feed = Mock(return_value=assignment('unchanged','无变化'))
        packet = shift.dispatch()
        self.assertEqual(packet['editorRequest'],editor_request('1200'))
        self.assertNotIn('actualModel',packet)
        self.assertIn('未核实',(shift.out/'desk.txt').read_text())

    def test_isolate_failures_resume_without_network_and_retry_only_one_desk(self):
        shift = self.make('1247')
        shift.brokers = Mock(side_effect=OSError('受限'))
        shift.daily = Mock(return_value=assignment('review','审全文'))
        shift.feed = Mock(return_value=assignment('review','核热榜'))
        first = shift.dispatch()
        self.assertEqual(first['desks']['brokers']['action'], 'failed')
        self.assertEqual(first['desks']['daily']['action'], 'review')
        self.assertEqual(shift.dispatch(), first)
        shift.brokers = Mock(return_value=assignment('review','补查'))
        second = shift.dispatch('brokers')
        self.assertEqual(second['desks']['brokers']['action'],'review')
        for fn in (shift.brokers,shift.daily,shift.feed):
            fn.assert_called_once()
        with self.assertRaises(ValueError):
            shift.dispatch('daily')
        with self.assertRaises(ValueError):
            shift.dispatch('intraday')
        (shift.out/'desk.txt').write_text('外部修改')
        with self.assertRaises(ValueError):
            shift.dispatch()

    def published(self, shift, total=14, pictured=10):
        rows = [dict(id=str(i), media={'src':str(i)} if i < pictured else None,
                     authority=dict(url='https://example.org/'+str(i))) for i in range(total)]
        paper = dict(date=shift.day,id=shift.day,frontPageIds=[r['id'] for r in rows],events=rows,
                     cutoff=shift.day+'T10:01:01.123456+08:00',since='2026-12-14T00:00:00+08:00',
                     issueNumber='第 019 期')
        atomic_json(self.data / 'editorial/2026-12-15.json',paper)
        atomic_json(self.data / 'issues/2026-12-15.json',paper)
        atomic_json(self.data / 'workbench/reading/2026-12-15-revision.json',dict(date=shift.day,articles={}))
        return paper

    def test_live_issue_skips_rescoring_but_still_checks_brokers_and_heat(self):
        shift = self.make('1753')
        self.published(shift)
        shift.brokers = Mock(return_value=assignment('pending','晚到原件'))
        shift.feed = Mock(return_value=assignment('review','名次变化'))
        shift.markets = Mock(return_value=assignment('unchanged','三地已齐'))
        shift.research = Mock(return_value=assignment('empty','无新增'))
        shift.panels = Mock(return_value=assignment('review','核榜'))
        with patch('newsroom_shift.check_edition_payload',return_value={'full':14}), \
                patch('newsroom_shift.check_release',side_effect=ValueError('时间轴缺正文')):
            result = shift.dispatch()
        self.assertIn('时间轴',result['archive']['error'])
        self.assertEqual(result['desks']['daily']['action'],'unchanged')
        shift.brokers.assert_called_once()
        shift.feed.assert_called_once()
        shift.markets.assert_called_once()
        shift.research.assert_called_once()
        shift.panels.assert_called_once()
        self.run.assert_not_called()

    def test_live_under_target_is_an_explicit_followup_not_an_automatic_recrawl(self):
        for total,pics in ((10,5),(12,7),(14,9),(13,10)):
            shift = self.make('1247')
            paper = self.published(shift,total,pics)
            with patch('newsroom_shift.check_edition_payload',return_value=dict(full=total,images=42)):
                task = shift.daily()
            self.assertEqual(task['action'],'review')
            self.assertTrue(task['counts']['published'])
            self.assertEqual(task['counts']['ordinary'],'未核')
            self.assertEqual(task['counts']['gap'],dict(stories=14-total,illustrated=10-pics))
            self.assertIn(paper['cutoff'],task['note'])
            self.assertIn('只查漏',task['note'])
        self.run.assert_not_called()

    def test_authorized_published_recovery_keeps_the_exact_window_and_holds_once(self):
        paper = self.published(self.make('1247'),15,5)
        at = datetime.fromisoformat(paper['cutoff'])
        opts = dict(data=self.data,work=self.base/'work',run=self.run,resume_published=True)
        with self.assertRaisesRegex(ValueError,'原截点'):
            Shift('1247',self.now,**opts)
        with patch('newsroom_shift.check_edition_payload',return_value=dict(full=15)):
            with self.assertRaisesRegex(ValueError,'原始截点'):
                Shift('1247',self.now,daily_cutoff=self.now,**opts).daily()
            self.run.assert_not_called()
            shift = Shift('1247',self.now,daily_cutoff=at,held_domains=['held.example'],**opts)
            batch = dict(mode='daily',date=shift.day,cutoff=paper['cutoff'],since=paper['since'],failed=[],unread=0,
                         sources=[dict(id='aihot-daily',generatedAt='2026-12-15T00:08:00Z')],
                         candidates=[dict(id='0000000000000001',preview=True)],heldDomains=['held.example'])
            self.run.side_effect=lambda *args:atomic_json(shift.base/'daily/batch.json',batch)
            task = shift.daily()
            self.assertTrue(task['counts']['reconstructed'])
            self.assertEqual(task['counts']['openPictures'],1)
            self.assertEqual(shift.daily()['counts']['ordinary'],'已清点')
            self.run.assert_called_once_with('cloud_desk.py','daily','--cutoff',at.isoformat(),
                                             '--hold-domain','held.example')
            self.assertEqual(load(self.data/'issues/2026-12-15.json'),paper)

    def test_even_an_illustrated_edition_cannot_hide_unreviewed_items_or_use_a_targeted_batch(self):
        shift = self.make('1753')
        paper = self.published(shift)
        path = shift.base/'daily/batch.json'
        batch = dict(mode='daily',date=shift.day,cutoff=paper['cutoff'],since=paper['since'],failed=[],unread=0,
                     candidates=[dict(id='0000000000000001',preview=True)])
        atomic_json(path,batch)
        shift.brokers = shift.feed = Mock(return_value=assignment('unchanged','已核'))
        shift.markets = shift.research = shift.panels = Mock(return_value=assignment('unchanged','已核'))
        with patch('newsroom_shift.check_edition_payload',return_value=dict(full=14)), \
                patch('newsroom_shift.check_release',return_value={'full':14}) as archive:
            task = shift.dispatch()['desks']['daily']
            self.assertEqual(task['action'],'review')
            self.assertEqual(task['counts']['openPictures'],1)
            archive.assert_called_once()
            for change in (dict(fromDaily=True),dict(fromFeatured=True),dict(cutoff=self.now.isoformat())):
                atomic_json(path,{**batch,**change})
                with self.assertRaisesRegex(ValueError,'普通批'):
                    shift.daily()
        self.run.assert_not_called()

    def test_extension_tracks_illustrated_stories_and_keeps_a_short_recovery_packet(self):
        for first, photos, after, expected in [(10,3,15,'review'),(16,9,18,'review'),(7,5,9,'review'),(1,0,1,'review'),(0,0,0,'pending')]:
            shift = self.make()
            folder = shift.base/'daily'
            def write(*args):
                extended = '--extend' in args
                count = after if extended else first
                candidates = [dict(id=str(i),pictures=8 if i < (12 if extended else photos) else 0)
                              for i in range(count)]
                source = dict(id='aihot-daily',generatedAt='2026-12-15T00:08:00Z')
                atomic_json(folder/'batch.json',dict(mode='daily',date=shift.day,cutoff=self.now.isoformat(),
                            sources=[source],candidates=candidates,unread=3))
                (folder/'brief.txt').write_text('续采' if extended else '首批')
            self.run.reset_mock()
            self.run.side_effect = write
            task = shift.daily()
            self.assertEqual(task['action'],expected)
            self.assertTrue(task['counts']['extended'])
            self.assertEqual(task['counts']['distinctTexts'],after)
            self.assertEqual(self.run.call_count,2)
            self.assertEqual(self.run.call_args.args[-3:],('--extend','--limit','96'))

    def test_ready_review_precedes_optional_extension(self):
        shift = self.make('1247')
        folder = shift.base/'daily'
        atomic_json(folder/'batch.json',dict(mode='daily',date=shift.day,
                    cutoff=self.now.replace(hour=10).isoformat(),unread=4,failed=[],
                    sources=[dict(id='aihot-daily',generatedAt='2026-12-15T00:08:00Z')],
                    candidates=[dict(id='b'*16,pictures=0)]))
        (folder/'brief.txt').write_text('首批')
        atomic_json(folder/'review.json',{'stories':[{'id':'b'*16}]})
        job = shift.daily()
        self.assertEqual(job['action'],'review')
        self.assertFalse(job['counts']['extended'])
        self.run.assert_not_called()

    def test_no_replacement_if_only_original_survived(self):
        shift = self.make()
        atomic_json(self.data / 'issues/2026-12-15.json', {'date':shift.day})
        self.assertEqual(shift.inspect('daily')['action'],'failed')
        self.run.assert_not_called()

    def test_broker_assignment_uses_bound_batch_and_keeps_private_copy(self):
        shift = self.make('0900')
        folder = shift.base/'brokers'
        packet = dict(date=shift.day,asOf=shift.now.isoformat(),candidates=[{'name':'中金公司'}])
        atomic_json(folder/'packet.json',packet)
        atomic_json(folder/'receipt.json',dict(date=shift.day,asOf=packet['asOf'],toReview=['中金公司'],
                                              pending=['华泰证券'],covered=[],checked=3,errors=0))
        atomic_json(folder/'review-template.json',dict(packet=digest(packet)))
        (folder/'shortlist.txt').write_text('初始批次')
        shift.research = Mock(return_value=assignment('failed','待核'))
        shift.markets = Mock(return_value=assignment('pending','收盘数据未齐'))
        result = shift.dispatch()
        self.assertEqual(result['desks']['brokers']['counts']['pending'],['华泰证券'])
        (folder/'shortlist.txt').write_text('其他批次')
        shift.research = Mock(return_value=assignment('empty','本轮无新增'))
        shift.dispatch('research')
        material = shift.out/'desk.txt'
        self.assertIn('初始批次',material.read_text())
        self.assertNotIn('其他批次',material.read_text())
        self.assertEqual(material.stat().st_mode & 0o077,0)
        atomic_json(folder/'review-template.json',dict(packet='old'))
        with self.assertRaisesRegex(ValueError,'批次不一致'):
            shift.brokers()

    def test_automatic_extension_appends_only_new_shortlist_and_checks_clock(self):
        shift = self.make()
        folder = shift.base/'daily'
        def write(*args):
            extended = '--extend' in args
            candidates = [dict(id=str(i),pictures=1) for i in range(14 if extended else 8)]
            source = dict(id='aihot-daily',generatedAt='2026-12-15T00:08:00Z')
            atomic_json(folder/'batch.json',dict(mode='daily',date=shift.day,cutoff=self.now.isoformat(),
                                                 sources=[source],candidates=candidates,unread=12))
            (folder/'brief.txt').write_text('新增稿' if extended else '首批')
            if not extended:
                raise RuntimeError('候选不足或 AIHOT 日报未就绪')
        self.run.side_effect = write
        task = shift.daily()
        self.assertEqual(task['action'],'review')
        self.assertEqual(task['counts']['distinctTexts'],14)
        self.assertEqual(task['counts']['dailySource'],'official-daily-api')
        self.assertEqual((shift.out/'news.txt').read_text(),'首批\n\n新增稿')
        self.assertEqual(self.run.call_count,2)
        self.run.side_effect = None
        batch = load(folder/'batch.json')
        batch['sources'][0].update(retrievedVia='official-daily-page',apiError='HTTP 522',
                                   page='https://aihot.news/daily/'+shift.day)
        atomic_json(folder/'batch.json',batch)
        repaired = shift.daily()
        self.assertEqual(repaired['counts']['dailySource'],'official-daily-page')
        self.assertIn('HTTP 522',repaired['note'])
        self.assertIn('daily/'+shift.day,repaired['note'])
        for time in ('2026-12-14T04:00:00Z','2026-12-15T11:00:00Z',None):
            batch = load(folder/'batch.json')
            batch['sources'][0]['generatedAt'] = time
            atomic_json(folder/'batch.json',batch)
            with self.assertRaisesRegex(ValueError,'AIHOT'):
                shift.daily()

    def test_missed_edition_prefers_the_bound_morning_packet_never_the_noon_clock(self):
        shift = self.make('1247')
        early = self.now.replace(hour=10,minute=0,second=0,microsecond=897193)
        folder = shift.base/'daily'
        packet = dict(mode='daily',date=shift.day,cutoff=early.isoformat(),unread=44,
                      candidates=[dict(id=f'{i:016x}',pictures=1) for i in range(58)],
                      failed=[dict(error='正文不足')]*38,
                      sources=[dict(id='aihot-daily',generatedAt='2026-12-15T00:00:00Z')])
        atomic_json(folder/'batch.json',packet)
        (folder/'brief.txt').write_text('旧班仍有原件')
        first = shift.daily()
        self.assertTrue(first['counts']['resumed'])
        self.run.assert_not_called()
        decisions = [[r['id'],'待补','待整期预检'] for r in packet['candidates']]
        atomic_json(folder/'outcomes.json',dict(batch=digest(packet),outcomes=decisions))
        result = shift.daily()
        self.run.assert_called_once_with('cloud_desk.py','daily','--cutoff',early.isoformat(),'--extend','--limit','120')
        self.assertEqual(result['counts']['cutoff'],early.isoformat())
        self.assertFalse(result['counts']['published'])
        shift.daily_cutoff = self.now
        with self.assertRaisesRegex(ValueError,'原始截点'):
            shift.daily()

    def test_isolated_noon_shift_rebuilds_only_as_of_verified_earlier_cutoff(self):
        stamp = self.now.replace(hour=10,minute=0,second=0,microsecond=897193)
        shift = Shift('1247',self.now,data=self.data,work=self.base/'work',run=self.run,
                      daily_cutoff=stamp,held_domains=['held.example'])
        folder = shift.base/'daily'
        def save(*args):
            atomic_json(folder/'batch.json',dict(mode='daily',date=shift.day,cutoff=stamp.isoformat(),unread=0,
                candidates=[dict(id=f'{i:016x}',pictures=1) for i in range(15)],
                sources=[dict(id='aihot-daily',generatedAt='2026-12-15T00:00:00Z')]))
            (folder/'brief.txt').write_text('重建')
        self.run.side_effect = save
        result = shift.daily()
        self.assertFalse(result['counts']['resumed'])
        self.run.assert_called_once_with('cloud_desk.py','daily','--cutoff',stamp.isoformat(),
                                        '--hold-domain','held.example')
        for invalid in (stamp.replace(day=14),stamp.replace(hour=18),stamp.replace(tzinfo=None)):
            shift.daily_cutoff = invalid
            self.assertEqual(shift.inspect('daily')['action'],'failed')
        self.assertEqual(self.run.call_count,1)

    def test_intraday_cutoff_is_fixed_and_export_only(self):
        shift = self.make('1700-news')
        atomic_json(self.data / 'issues/2026-12-15.json', dict(id=shift.day))
        def write(*args):
            self.assertIn('--export-review',args)
            self.assertNotIn('--review',args)
            self.assertEqual(args[2], '2026-12-15T17:00:00+08:00')
            intraday_packet.write(args[-1],shift.at,[],[], '初审','复核')
        self.run.side_effect = write
        result = shift.dispatch()
        self.assertEqual(result['desks']['intraday']['action'],'empty')
        self.run.assert_called_once()

    def test_research_is_standalone_and_does_not_regrade_brokers(self):
        shift = self.make('0900')
        self.run.return_value = '核验到 0 个有正文的候选'
        self.assertEqual(shift.research()['action'],'empty')
        self.assertIn('--show-sources',self.run.call_args.args)
        self.assertNotIn('--apply',self.run.call_args.args)

    def test_interrupted_intraday_uses_only_finished_groups_and_recovers_offline(self):
        shift = self.make('1700-news')
        atomic_json(self.data / 'issues/2026-12-15.json', dict(id=shift.day))
        path = shift.base/'intraday/scan.json'
        coverage = dict(ok=['nbs'],held=['held'],remaining=['科技'],failed={},withheldLinks=0)
        candidate = dict(i=0,title='经济数据',source='国家统计局',published=shift.at.isoformat())
        def write(*args):
            intraday_packet.write(path,shift.at,[],[candidate],'一','二',coverage=coverage)
            raise RuntimeError('采集被中断')
        self.run.side_effect = write
        partial = shift.intraday()
        self.assertEqual(partial['action'],'review')
        self.assertIn('部分覆盖',partial['note'])
        saved = path.read_bytes()
        path.with_suffix('.brief.txt').write_text('旧批次')
        second = shift.dispatch()['desks']['intraday']
        self.assertEqual(second['counts']['candidates'],1)
        self.assertEqual(second['counts']['batch'],partial['counts']['batch'])
        self.assertEqual(path.read_bytes(),saved)
        self.assertIn('经济数据',(shift.out/'desk.txt').read_text())
        self.run.assert_called_once()
        intraday_packet.write(path,shift.at,[],[],'一','二',coverage={**coverage,'ok':[]})
        with self.assertRaisesRegex(ValueError,'有效栏目'):
            shift.intraday()
        self.run.assert_called_once()

    def test_failures_do_not_launch_alternate_models(self):
        with patch('newsroom_shift.subprocess.run') as sub:
            sub.return_value = Mock(returncode=1,stdout='',stderr='Error: blocked')
            with self.assertRaisesRegex(RuntimeError,'blocked'):
                run_script('cloud_desk.py','daily')
            self.assertEqual(sub.call_args.kwargs['env']['NEWSROOM_EDITOR'],'dots')
            self.assertNotIn('shell',sub.call_args.kwargs)
