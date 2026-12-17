from copy import deepcopy
from unittest import TestCase

from edition_quality import digest
from newsroom_edition import prepare
from translated_lists import translated_lists
from workbench_features import DATA, read_json


def inline(nodes):
    return ''.join(inline(node['children']) if node.get('children') else node['text'] for node in nodes)


def urls(nodes):
    return sorted(n['url'] for n in nodes if n.get('tag')=='a')


class TranslationLists(TestCase):
    def setUp(self):
        self.url = 'https://source.example/article'
        nodes = [dict(tag='strong',children=[dict(text='Details:')]),dict(text=' See the '),
                 dict(tag='a',url=self.url,children=[dict(text='developer guide')])]
        self.entry = dict(blocks=[dict(kind='paragraph',text=inline(nodes),inline=nodes)])
        self.source = [dict(kind='list',ordered=True,items=[inline(nodes)],entries=[self.entry])]
        self.zh = deepcopy(self.source)
        self.zh[0]['items'] = ['详情：参阅开发者指南']

    def test_real_flow_and_other_lists_have_visible_chinese_without_rewriting_sources(self):
        articles = read_json(DATA/'workbench/reading/2026-12-17-revision.json')['articles']
        seen = 0
        for key in ('82c960500bae17b2','cf141fdc12f8c7b1','472a13cd5b8ace52'):
            article = articles[key]
            before = deepcopy(article)
            source = article['originalBodyBlocks']
            blocks = translated_lists(source,article['bodyBlocks'])
            self.assertEqual(article,before)
            self.assertEqual(translated_lists(source,blocks),blocks)
            for n,block in enumerate(blocks):
                if block['kind']!='list':
                    self.assertEqual(block,before['bodyBlocks'][n])
                    continue
                for i,(text,entry) in enumerate(zip(block['items'],block['entries'])):
                    seen += 1
                    p = entry['blocks'][0]
                    self.assertEqual(p['text'],text)
                    self.assertIn(text,inline(p['inline']))
                    self.assertEqual(urls(p['inline']),urls(source[n]['entries'][i]['blocks'][0]['inline']))
        self.assertEqual(seen,21)

    def test_prepare_signs_new_display_blocks_and_preserves_original_and_input(self):
        entry = dict(id='1234567890abcdef',title='报道',license='授权',locator='第一段',summary='摘要',
                     reason='重要变化',translator='译员',translation=deepcopy(self.zh),reviewed=True,
                     section='A1',digest=digest(self.source),factors=[3,4,4,4])
        doc = dict(blocks=deepcopy(self.source),url=self.url,source='发布方',sourcePage=self.url,
                   byline='作者',region='海外',published='2026-12-16T10:00:00Z',topic='科技')
        _,article,_ = prepare(entry,doc,'2026-12-17',{},None)
        self.assertEqual(article['verification']['publishedDigest'],digest(article['bodyBlocks']))
        self.assertEqual(article['verification']['sourceDigest'],digest(self.source))
        self.assertEqual(article['originalBodyBlocks'],self.source)
        self.assertEqual(doc['blocks'],self.source)
        self.assertEqual(entry['translation'],self.zh)
        p = article['bodyBlocks'][0]['entries'][0]['blocks'][0]
        self.assertEqual(p['inline'][0]['tag'],'strong')
        self.assertIn('详情：参阅开发者指南',inline(p['inline']))
        self.assertEqual(urls(p['inline']),[self.url])

    def test_missing_rich_copy_restores_references_without_touching_neighbor_media(self):
        image = dict(kind='image',photo=dict(src='./media/news/photo.png'))
        self.zh[0].pop('entries')
        blocks = translated_lists([image,*self.source],[image,*self.zh])
        self.assertEqual(blocks[0],image)
        self.assertEqual(urls(blocks[1]['entries'][0]['blocks'][0]['inline']),[self.url])

    def test_ambiguous_or_incomplete_lists_stop_before_publication(self):
        for mutation in ('count','order','english','partial','target','nested','image'):
            source = deepcopy(self.source)
            zh = deepcopy(self.zh)
            p = zh[0]['entries'][0]['blocks'][0]
            if mutation=='count':
                zh[0]['items'].append('多一项')
            if mutation=='order':
                zh[0]['ordered'] = False
            if mutation=='english':
                zh[0]['items'] = source[0]['items']
            if mutation=='partial':
                p['inline'][1]['text'] = '不完整译文'
            if mutation=='target':
                p['inline'][-1]['url'] = 'https://other.example/'
            if mutation=='nested':
                for group in (source,zh):
                    group[0]['entries'][0]['blocks'].append(dict(kind='quote',text='原文注释'))
            if mutation=='image':
                for group in (source,zh):
                    group[0]['entries'][0]['blocks'][0]['inline'][-1]['children'].append(dict(tag='img'))
            with self.subTest(mutation=mutation), self.assertRaisesRegex(ValueError,'列表'):
                translated_lists(source,zh)
