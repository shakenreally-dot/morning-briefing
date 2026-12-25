"""The five reader-facing JSON files are a complete morning publication input."""
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from cloud_desk import key
from edition_quality import check_public_morning, digest
from editorial_archive import rebuild
from newsroom_edition import make_edition
from review_media import image_size
from workbench_features import DATA, atomic_json, read_json


class PublicMorning(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root/'public/data'
        self.work = self.root/'logs/newsroom'
        self.day = '2026-12-22'
        self.folder = self.work/self.day/'daily'
        self.index = self.data/'issues.json'
        self.issue = self.data/'issues'/f'{self.day}.json'
        self.editorial = self.data/'editorial'/f'{self.day}.json'
        self.base = self.data/'workbench/reading'/f'{self.day}.json'
        self.revision = self.base.with_name(self.day+'-revision.json')
        self.paths = (self.index,self.issue,self.editorial,self.base,self.revision)
        self.url = 'https://example.org/public-article'
        self.sid = key(self.url)
        self.cut = datetime.fromisoformat(self.day+'T09:30:00+08:00')
        atomic_json(self.index,[dict(id='2026-12-18',issueNumber='第 022 期')])
        atomic_json(self.base,dict(date=self.day,articles={'close':dict(guide='其他任务已核实的原文')}))
        for target in ('daily_pipeline.init_db','newsroom_edition.archive_load',
                       'newsroom_edition.archive_save','source_articles.fetch'):
            self.enterContext(patch(target,side_effect=AssertionError('unexpected private dependency '+target)))

    def publish(self,photo=False):
        blocks = [dict(kind='paragraph',text='本期晨报公开原件测试，保留新闻正文、作者、刊发时间与审稿依据。'*12)]
        doc = dict(title='测试机构发布季度数据',region='国内',topic='财经',
                   url=self.url,sourcePage=self.url,byline='测试署名',source='测试机构',
                   published=(self.cut-timedelta(minutes=1)).isoformat(),exact_time=True,blocks=blocks)
        entry = dict(id=self.sid,title=doc['title'],section='A2',factors=[4,5,4,5],
                     summary='本次发布包括四个季度的市场数据和年度变动，具体统计口径与发布时间均可在原始材料中查阅。',
                     reason='季度数据发生重要变化',reviewed=True,license='离线测试',locator='正文首段')
        if photo:
            source = next(p for p in (DATA.parent/'media/news').glob('*.jpg') if p.stat().st_size>1024)
            raw = source.read_bytes()
            width,height = image_size(raw)
            src = './media/news/'+sha256(raw).hexdigest()[:24]+'.jpg'
            self.enterContext(patch('newsroom_edition.payload',return_value=(raw,src)))
            blocks.append(dict(kind='image',photo=dict(src=self.url+'.jpg')))
            entry.update(pictures=[dict(caption='测试媒体',credit='测试机构',locator='第一幅图',width=width,height=height)])
        entry['digest']=doc['digest']=digest(blocks)
        atomic_json(self.folder/'sources'/(self.sid+'.json'),doc)
        atomic_json(self.folder/'batch.json',dict(date=self.day,mode='daily',
                    since=(self.cut-timedelta(days=1)).isoformat(),cutoff=self.cut.isoformat(),
                    candidates=[dict(id=self.sid,articleDigest=digest(doc))],
                    sources=[dict(id='offline-recovery',status='采集中断，覆盖未核实')]))
        return make_edition(dict(date=self.day,stories=[entry]),apply=True,data=self.data,work=self.work)

    def test_public_only_apply_check_and_replay(self):
        self.publish()
        self.assertFalse((self.root/'data').exists())
        self.assertEqual(set(self.data.rglob('*.json')),set(self.paths))
        self.assertIn('close',read_json(self.base)['articles'])
        self.assertNotIn('close',read_json(self.revision)['articles'])
        before = [p.read_bytes() for p in self.paths]
        self.assertEqual(check_public_morning(self.data,self.day)['full'],1)
        rebuild(self.data,from_date=self.day)
        self.assertEqual([p.read_bytes() for p in self.paths],before)
        self.assertEqual(read_json(self.issue)['sources'][0]['status'],'采集中断，覆盖未核实')

    def test_rebuilt_queue_never_exports_new_or_changed_collection_records(self):
        first = self.publish()
        url = 'https://example.org/new-report'
        sid = key(url)
        doc = read_json(self.folder/'sources'/(self.sid+'.json'))
        doc.update(url=url,sourcePage=url,title='示例机构公布出口数据',
                   blocks=[dict(kind='paragraph',text='出口产品分类与销售地区统计，保留原文和完整时间信息。'*15)])
        doc['digest'] = digest(doc['blocks'])
        atomic_json(self.folder/'sources'/(sid+'.json'),doc)
        batch = read_json(self.folder/'batch.json')
        batch.update(originalQueueMissing=True,candidates=[dict(id=sid,articleDigest=digest(doc))],
                     sources=[dict(id='offline-recovery',status='停采'),dict(id='new-private',status='采集失败')])
        atomic_json(self.folder/'batch.json',batch)
        entry = dict(id=sid,digest=doc['digest'],title=doc['title'],section='A2',factors=[4,4,4,5],
                     summary='本次出口数据分产品和地区披露，分类统计采用同一口径，并对照此前的同期数据，列明各个地区和不同产品的同比变化。',
                     reason='出口结构变化',reviewed=True,license='离线测试',locator='正文首段')
        amended = make_edition(dict(date=self.day,stories=[entry],amend=True),
                               apply=True,data=self.data,work=self.work)
        self.assertEqual(amended['sources'],first['sources'])
        self.assertEqual(check_public_morning(self.data,self.day)['full'],2)
        self.assertEqual(read_json(self.base)['articles'][sid]['sourceUrl'],url)
        for path in self.paths:
            self.assertNotIn('new-private',path.read_text())

    def test_required_inputs_and_index_must_agree(self):
        self.publish()
        for path in self.paths:
            with self.subTest(file=path.name):
                saved = path.read_bytes()
                path.unlink()
                with self.assertRaisesRegex(ValueError,'缺少'):
                    check_public_morning(self.data,self.day)
                path.write_bytes(saved)
        data = read_json(self.index)
        data[0]['storyCount'] = 2
        atomic_json(self.index,data)
        with self.assertRaisesRegex(ValueError,'目录'):
            check_public_morning(self.data,self.day)

    def test_tampering_is_rejected_before_rebuild_can_overwrite(self):
        self.publish()
        issue = read_json(self.issue)
        issue['events'][0]['editionReview']['score'] += 1
        atomic_json(self.issue,issue)
        with self.assertRaisesRegex(ValueError,'编订版'):
            rebuild(self.data,from_date=self.day)
        atomic_json(self.editorial,issue)
        with self.assertRaisesRegex(ValueError,'分数'):
            check_public_morning(self.data,self.day)

    def test_reader_evidence_is_required_even_if_both_readers_agree(self):
        self.publish()
        for path in (self.base,self.revision):
            packet = read_json(path)
            packet['articles'][self.sid]['bodyBlocks'][0]['text'] += '新增未审文字。'
            atomic_json(path,packet)
            with self.assertRaisesRegex(ValueError,'阅读稿' if path==self.base else '核验记录'):
                check_public_morning(self.data,self.day)

    def test_photo_bytes_and_missing_media_fail(self):
        edition = self.publish(photo=True)
        src = self.data.parent/edition['events'][0]['media']['src']
        self.assertEqual(check_public_morning(self.data,self.day)['images'],1)
        src.write_bytes(src.read_bytes()+b' ')
        with self.assertRaisesRegex(ValueError,'图片'):
            check_public_morning(self.data,self.day)
        src.unlink()
        with self.assertRaisesRegex(ValueError,'图片'):
            check_public_morning(self.data,self.day)
