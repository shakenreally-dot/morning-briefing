"""Offline fixtures for editorial figures and parser-version changes."""
import json
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import selected_sync as sync
from aihot_feed import ITEM_DETAIL_VERSION, current_item_schema, detail_block_text, published_detail
from workbench_features import AihotCache, read_published_item


def article(body):
    return (
        '<script type="application/ld+json">{"@type":"NewsArticle","url":"https://aihot.news/items/i"}</script>'
        '<article><h1>样例</h1><section><span>正文 · AI 翻译</span><p>部分内容保留原文。</p>'
        '<div class="prose">' + body + '</div></section></article>'
    ).encode()


class EditorialFigureTest(unittest.TestCase):
    @staticmethod
    def updates(count=1, link="/items/b"):
        rows = (f'<li><time dateTime="2026-12-24T08:30:12Z">16:30</time>'
                f'<a href="{link}">另一篇报道</a><span>媒体甲</span></li>')
        if count == 2:
            rows += '<li><time datetime="2026-12-24T08:40:12Z">16:40</time><a href="/items/c">后续</a><span>媒体乙</span></li>'
        header = (f'<div><div><button aria-expanded="false">{count} 条进展</button>'
                  f'<div inert=""><ul>{rows}</ul></div><button>另外 1 家也报道了</button></div>'
                  f'<button aria-haspopup="dialog">{count} 条进展 · 另外 1 家也报道了</button></div>')
        tail = ('<section><h2>事件后续 · 1</h2><ul><li><a href="/items/d">文末事件</a></li></ul></section>')
        return article('<p>正文</p>').replace(b'</h1>', b'</h1>' + header.encode()).replace(
            b'</article>', tail.encode() + b'</article>')

    @staticmethod
    def counted_tail(story=True):
        header = '<a href="/story/demo-event">查看完整事件</a>' if story else ''
        panel = ('<div><a class="chip" href="/topics/demo">话题</a></div>'
                 '<section class="mt-10 border-t border-line pt-5">'
                 '<div class="mb-2 flex items-center justify-between">'
                 '<h2 class="text-ui-body-sm font-semibold text-ink">相关报道'
                 '<span class="num font-normal text-ink-4"> · 1</span></h2>' + header + '</div>'
                 '<ul class="divide-y divide-line-soft">'
                 '<li><a class="group flex" href="/items/demo-item">'
                 '<span class="min-w-0 flex-1">虚构标题</span>'
                 '<span class="shrink-0 text-ui-caption text-ink-4">虚构媒体 · 2026-01-01</span>'
                 '</a></li></ul></section>')
        return article('<p>正文</p>').replace(
            b'</h1>', '</h1><div><button>另外 1 家也报道了</button></div>'.encode()
        ).replace(b'</article>', panel.encode()+b'</article>')

    def test_numbered_related_reports_follow_topics_without_counting_the_story_link(self):
        raw = self.counted_tail()
        detail = published_detail(raw)
        page = sync.reader(raw, 'items', 'i')['aihotPage']
        self.assertEqual([s['kind'] for s in page['sections']], ['related-reports', 'body', 'topics', 'related-reports'])
        self.assertEqual(page['sections'][0]['heading'], '另外 1 家也报道了')
        panel = page['sections'][-1]
        self.assertEqual(panel['heading'], '相关报道 · 1')
        story, item = panel['links']
        self.assertEqual(story, dict(text='查看完整事件', url='https://aihot.news/story/demo-event'))
        self.assertEqual(item, dict(text='虚构标题', url='https://aihot.news/items/demo-item'))
        self.assertEqual(detail['relatedReports'], [dict(title=item['text'], url=item['url'])])
        self.assertFalse(page['publishedAt'])
        listing, = panel['blocks']
        self.assertEqual(listing['items'], ['虚构标题\n虚构媒体 · 2026-01-01'])
        entry, = listing['entries']
        link, = entry['blocks'][0]['inline']
        self.assertEqual(link, dict(tag='a', url=item['url'], children=[
            dict(text='虚构标题'), dict(tag='br'), dict(text='虚构媒体 · 2026-01-01')]))
        self.assertNotIn('timelineAt', json.dumps(panel))
        self.assertFalse(current_item_schema(dict(parserVersion=7)))

    def test_report_list_without_a_counter_still_separates_the_story_link(self):
        raw = self.counted_tail().replace('<span class="num font-normal text-ink-4"> · 1</span>'.encode(), b'')
        detail = published_detail(raw)
        self.assertEqual(detail['relatedReports'], [dict(title='虚构标题', url='https://aihot.news/items/demo-item')])
        self.assertEqual(detail['aihotPage']['sections'][-1]['heading'], '相关报道')

    def test_event_shortcut_allows_only_a_textless_decorative_arrow(self):
        arrow = '<svg aria-hidden="true"><path d="M0 1"></path></svg>'
        raw = self.counted_tail().decode().replace('查看完整事件</a>', '查看完整事件'+arrow+'</a>')
        raw = raw.replace('虚构标题', '<strong>虚构</strong>标题')
        panel = sync.reader(raw.encode(), 'items', 'i')['aihotPage']['sections'][-1]
        self.assertEqual([r['text'] for r in panel['links']], ['查看完整事件', '虚构标题'])
        self.assertEqual(panel['blocks'][0]['items'], ['虚构标题\n虚构媒体 · 2026-01-01'])
        wrong = [raw.replace('查看完整事件', ''), raw.replace('aria-hidden="true"', ''),
                 raw.replace('</svg>', '<text>别的标题</text></svg>'),
                 raw.replace('</path>', '隐藏文字</path>'),
                 raw.replace('虚构媒体', '虚构媒体<span hidden>隐藏文字</span>'),
                 raw.replace('<strong>', '<a href="/items/b">').replace('</strong>', '</a>')]
        for i, candidate in enumerate(wrong):
            with self.subTest(index=i), self.assertRaises(ValueError):
                sync.reader(candidate.encode(), 'items', 'i')

    def test_numbered_reports_keep_multiple_rows_without_faking_an_event_link(self):
        raw = self.counted_tail(False).decode()
        second = ('<li><a href="/items/demo-other"><span>第二篇</span>'
                  '<span>乙报 · 2026-01-02</span></a></li>')
        result = published_detail(raw.replace(' · 1', '·2').replace('</ul>', second+'</ul>').encode())
        self.assertEqual([r['title'] for r in result['relatedReports']], ['虚构标题', '第二篇'])
        tail = result['aihotPage']['sections'][-1]
        self.assertFalse(tail.get('links'))
        rows = tail['blocks'][0]['entries']
        self.assertEqual([r['blocks'][0]['inline'][0]['url'] for r in rows],
                         ['https://aihot.news/items/demo-item', 'https://aihot.news/items/demo-other'])

    def test_incomplete_numbered_reports_cannot_silently_pass_as_complete(self):
        raw = self.counted_tail().decode()
        wrong = [raw.replace(' · 1', ' · 2'), raw.replace('/story/', 'https://example.org/story/'),
                 raw.replace('/items/demo-item', 'https://example.org/items/some'),
                 raw.replace('虚构媒体 · 2026-01-01', ''), raw.replace('虚构标题', ''),
                 raw.replace('虚构标题', '<span hidden>隐藏文字</span>'),
                 raw.replace('/items/demo-item', '/items/i'), raw.replace(' · 1', ' · ?'),
                 raw.replace('/items/demo-item', '/items/demo-item?query=other'),
                 raw.replace('<li>', '<li hidden>'), raw.replace('<ul ', '<ul aria-hidden="true" '),
                 raw.replace(' · 1', ' · 2').replace('</ul>', raw[raw.index('<li>'):raw.index('</ul>')]+'</ul>')]
        for i, candidate in enumerate(wrong):
            with self.subTest(index=i), self.assertRaises(ValueError):
                sync.reader(candidate.encode(), 'items', 'i')

    def test_inline_progress_is_independent_of_reports_and_later_events(self):
        for count in (1, 2):
            page = sync.reader(self.updates(count), 'items', 'i')['aihotPage']
            self.assertFalse(page.get('publishedAt'))
            group, other, body, later = page['sections']
            self.assertEqual([s['kind'] for s in page['sections']],
                             ['item-progress', 'related-reports', 'body', 'related-reports'])
            self.assertEqual(group['heading'], f'{count} 条进展')
            self.assertEqual([r['id'] for r in group['reports']], ['b', 'c'][:count])
            self.assertEqual(group['reports'][0], dict(id='b', title='另一篇报道', sourceName='媒体甲',
                timeText='16:30', timelineAt='2026-12-24T08:30:12Z', url='https://aihot.news/items/b'))
            self.assertEqual(other['heading'], '另外 1 家也报道了')
            self.assertEqual(body['blocks'][0]['text'], '正文')
            self.assertEqual(later['links'][0]['text'], '文末事件')
        self.assertFalse(current_item_schema({'parserVersion': 5}))

    def test_item_progress_source_must_be_separate_from_title_and_clock(self):
        raw = self.updates().replace('>另一篇报道</a>'.encode(), '><span>另一篇报道</span></a>'.encode())
        raw = raw.replace(b'>16:30</time>', b'><span>16:30</span></time>')
        raw = raw.replace(b'<li>', b'<li><span>01</span>')
        source = '<span>媒体甲</span>'.encode()
        group = sync.reader(raw, 'items', 'i')['aihotPage']['sections'][0]
        self.assertEqual(group['reports'][0]['sourceName'], '媒体甲')
        for missing in (b'', b'<span aria-hidden="true">hidden</span>',
                        b'<span><a href="/items/c">title</a></span>', b'<span>one</span><span>two</span>'):
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                sync.reader(raw.replace(source, missing), 'items', 'i')

    def test_report_group_can_precede_progress(self):
        button = '<button>另外 1 家也报道了</button>'.encode()
        raw = self.updates().replace(button, b'').replace(b'<button aria-expanded', button+b'<button aria-expanded')
        page = sync.reader(raw, 'items', 'i')['aihotPage']
        self.assertEqual([s['kind'] for s in page['sections']],
                         ['related-reports', 'item-progress', 'body', 'related-reports'])
        self.assertEqual(page['sections'][1]['reports'][0]['sourceName'], '媒体甲')

    def test_incomplete_or_offsite_progress_cannot_pass_as_a_complete_copy(self):
        for raw in (self.updates(3), self.updates(link='https://example.org/items/b'),
                    self.updates(link='javascript:bad'), self.updates(2).replace(b'/items/c', b'/items/b')):
            with self.assertRaises(ValueError):
                sync.reader(raw, 'items', 'i')

    def test_leading_caption_nested_transcript_and_table_in_order(self):
        raw = article(
            '<figure><figcaption>片段 <code>copy.wav</code></figcaption>'
            '<blockquote><p>先说 <mark>甲</mark></p><p>再说乙</p></blockquote>'
            '<figure><table><caption>计数</caption><thead><tr><th scope="col" colspan="2">总数</th></tr></thead>'
            '<tbody><tr><td rowspan="2">丙</td><td>1</td></tr><tr><td>2</td></tr></tbody></table>'
            '<figcaption>表注</figcaption></figure><p>结束</p></figure>'
        )
        page = sync.reader(raw, 'items', 'i')['aihotPage']
        body = next(section for section in page['sections'] if section['kind'] == 'body')
        self.assertEqual(body['notices'][0]['text'], '部分内容保留原文。')
        group, = body['blocks']
        self.assertEqual(group['kind'], 'figure')
        self.assertTrue(sync.visible_block(group))
        self.assertEqual([b['kind'] for b in group['blocks']], ['figcaption', 'quote', 'figure', 'paragraph'])
        caption, quote, nested, _ = group['blocks']
        self.assertEqual(caption['blocks'][0]['text'], '片段 copy.wav')
        self.assertEqual([p['text'] for p in quote['blocks']], ['先说 甲', '再说乙'])
        self.assertEqual(quote['blocks'][0]['inline'][1]['tag'], 'mark')
        table, note = nested['blocks']
        self.assertEqual(table['captionInline'], [{'text': '计数'}])
        header = table['tableRows'][0]['cells'][0]
        self.assertEqual((header['scope'], header['colspan']), ('col', 2))
        self.assertEqual(table['tableRows'][1]['cells'][0]['rowspan'], 2)
        self.assertEqual((note['kind'], detail_block_text(note)), ('figcaption', '表注'))
        self.assertIn('丙 ｜ 1', detail_block_text(group))
        self.assertNotIn('"audio"', json.dumps(group))

    def test_examples_keep_links_images_lists_and_caption_without_a_photo(self):
        raw = article(
            '<figure>导语<a href="/items/abc">出处</a><p>例子 1</p>'
            '<ol><li>例子 2</li><li><strong>例子 3</strong></li></ol>'
            '<figcaption><em>说明</em></figcaption></figure>'
            '<figure><a href="/items/x"><img src="/one.png"></a><p>中间段</p>'
            '<img src="/two.png"><figcaption>组图</figcaption></figure>'
        )
        a, b = published_detail(raw)['bodyBlocks']
        self.assertEqual([x['kind'] for x in a['blocks']], ['paragraph', 'paragraph', 'list', 'figcaption'])
        self.assertEqual(a['blocks'][0]['inline'][1]['url'], 'https://aihot.news/items/abc')
        self.assertEqual(a['blocks'][2]['items'], ['例子 2', '例子 3'])
        self.assertEqual([x['kind'] for x in b['blocks']], ['image', 'paragraph', 'image', 'figcaption'])
        self.assertEqual([i['photo']['src'] for i in b['blocks'] if i['kind'] == 'image'],
                         ['https://aihot.news/one.png', 'https://aihot.news/two.png'])

    def test_simple_photo_and_real_media_stay_compatible(self):
        raw = article(
            '<figure><picture><img src="/one.png" alt="图"></picture><figcaption>图注</figcaption></figure>'
            '<figure><audio><source src="/sample.wav"></audio><figcaption>音频说明</figcaption></figure>'
            '<figure><figcaption>图前注</figcaption><img src="/two.png"></figure>'
        )
        photo, audio, group = published_detail(raw)['bodyBlocks']
        self.assertEqual((photo['kind'], photo['photo']['caption']), ('image', '图注'))
        self.assertEqual((audio['kind'], audio['url']), ('audio', 'https://aihot.news/sample.wav'))
        self.assertEqual(audio['captionBlocks'][0]['text'], '音频说明')
        self.assertEqual([x['kind'] for x in group['blocks']], ['figcaption', 'image'])

    def quoted_media(self, markup):
        raw = article('<figure><figcaption>图前注</figcaption><blockquote>' + markup
                      + '</blockquote><p>尾段</p></figure>')
        page = sync.reader(raw, 'items', 'i')['aihotPage']
        group, = next(section['blocks'] for section in page['sections'] if section['kind'] == 'body')
        self.assertEqual([b['kind'] for b in group['blocks']], ['figcaption', 'quote', 'paragraph'])
        quote = group['blocks'][1]
        self.assertTrue(sync.visible_block(quote))
        return quote['blocks']

    def test_quoted_photo_without_text_is_still_visible(self):
        for image in ('<img src="/one.png">', '<p><img src="/one.png"></p>'):
            with self.subTest(image=image):
                photo, = self.quoted_media(image)
                self.assertEqual(photo['photo']['src'], 'https://aihot.news/one.png')

    def test_quoted_player_needs_no_text_and_keeps_its_position(self):
        sample = '<audio controls><source src="/sample.wav"></audio>'
        for player in (sample, '<p>' + sample + '</p>', '<p><span>' + sample + '</span></p>'):
            with self.subTest(player=player):
                audio, = self.quoted_media(player)
                self.assertEqual((audio['kind'], audio['url']), ('audio', 'https://aihot.news/sample.wav'))
        blocks = self.quoted_media('<p>开始' + sample + '结束</p>')
        self.assertEqual([b['kind'] for b in blocks], ['paragraph', 'audio', 'paragraph'])
        self.assertEqual([b['text'] for b in blocks[::2]], ['开始', '结束'])
        video, = self.quoted_media('<p><span><video src="/clip.mp4"></video></span></p>')
        self.assertEqual((video['kind'], video['url']), ('video', 'https://aihot.news/clip.mp4'))

    def test_hidden_media_in_empty_quotes_is_not_content(self):
        for hidden in ('<img aria-hidden="true" src="/private.png">',
                       '<p><span aria-hidden="true"><img src="/private.png"></span></p>',
                       '<figure><img aria-hidden="true" src="/private.png"></figure>',
                       '<audio src="javascript:bad()"></audio>'):
            with self.subTest(hidden=hidden), self.assertRaises(ValueError):
                sync.reader(article('<figure><blockquote>' + hidden + '</blockquote></figure>'), 'items', 'i')

    def test_empty_hidden_and_unsafe_markup_do_not_create_a_reader(self):
        raw = article(
            '<figure><script>secret</script><figcaption aria-hidden="true">hidden</figcaption>'
            '<audio src="javascript:bad()"></audio><hr><img src="https://user:pwd@invalid.example/"></figure>'
        )
        with self.assertRaises(ValueError):
            sync.reader(raw, 'items', 'i')
        result = published_detail(article(
            '<figure><img src="javascript:bad()"><figcaption><a href="javascript:bad()">说明</a></figcaption></figure>'
        ))['bodyBlocks']
        self.assertEqual(detail_block_text(result[0]), '说明')
        self.assertNotIn('javascript', json.dumps(result))

    def test_trailing_zoom_photos_stay_inside_the_body_in_source_order(self):
        gallery = ('<div class="grid gap-3 grid-cols-2">'
                   '<button class="cursor-zoom-in rounded"><img src="/api/img-proxy?u=https%3A%2F%2Fstatic.example%2F1.png" '
                   'alt="图一" width="1280" height="960" data-credit="署名"></button>'
                   '<button class="cursor-zoom-in"><img data-src="/2.png" alt="图二"></button></div>')
        raw = article('<p>末段</p>').replace(b'</section>', (gallery+'</section><p>来源：原文</p>').encode())
        detail = published_detail(raw)
        body, source = detail['aihotPage']['sections']
        self.assertEqual([body['kind'],source['kind']],['body','source'])
        self.assertEqual(body['blocks'],detail['bodyBlocks'])
        self.assertEqual([b['kind'] for b in body['blocks']], ['paragraph','image','image'])
        first, second = [b['photo'] for b in body['blocks'][1:]]
        self.assertEqual((first['src'],first['alt'],first['credit'],first['width'],first['height']),
                         ('https://static.example/1.png','图一','署名',1280,960))
        self.assertEqual(second['src'],'https://aihot.news/2.png')
        self.assertEqual(second['rightsUrl'],'https://aihot.news/items/i')
        self.assertFalse(current_item_schema({'parserVersion':6}))

    def test_zoom_grid_after_whole_body_section_is_a_separate_gallery(self):
        from cloud_desk import article_and_gallery
        grid = ('<div class="mt-4 grid grid-cols-1 gap-2">'
                '<button class="block cursor-zoom-in"><img src="/photo.png" width="1280" height="960" '
                'alt="架构图" data-author="供图方"></button>'
                '<button><img src="/icon.png"></button><button class="cursor-zoom-in" hidden>'
                '<img src="/hidden.png"></button></div>')
        base = article('<p>正文末段</p>').decode()
        markup = base.replace('</section>', '</section>'+grid+'<p>来源：某媒体</p>')
        detail = published_detail(markup.encode())
        self.assertEqual([p['kind'] for p in detail['aihotPage']['sections']],['body','gallery','source'])
        self.assertEqual(len(detail['bodyBlocks']),1)
        text,picture = article_and_gallery(detail)
        self.assertEqual(text['text'],'正文末段')
        self.assertEqual(picture['photo']['src'],'https://aihot.news/photo.png')
        self.assertEqual(picture['photo']['credit'],'供图方')
        self.assertEqual(picture['photo']['width'],1280)
        self.assertEqual(picture['photo']['height'],960)
        for hidden in [grid.replace('<div','<div aria-hidden="true"'),grid.replace('<div','<div inert'),
                       grid.replace('<div','<div hidden'),'<p>来源：某媒体</p>'+grid]:
            other = published_detail(base.replace('</article>',hidden+'</article>').encode())
            self.assertEqual(len(article_and_gallery(other)),1)

    def test_hidden_zoom_grids_do_not_mask_following_visible_photos(self):
        zoom = '<div class="grid"><button class="cursor-zoom-in"><img src="/single.png"></button></div>'
        invisible = [zoom.replace('<div','<div style="display:none"'),
                     zoom.replace('<button','<button style="color:red; display: None !important;"'),
                     zoom.replace('<img','<img style="visibility:hidden"'),
                     zoom.replace('<img','<img style="VISIBILITY: hidden /**/ !important"'),
                     zoom.replace('<button','<button aria-hidden="TRUE"'),
                     zoom.replace('<div','<div hidden')]
        base = article('<p>原文</p>').decode()
        for ending in ('</section>','</article>'):
            for hidden in invisible:
                raw = base.replace(ending,hidden+zoom.replace('/single','/visible')+ending)
                page = published_detail(raw.encode())['aihotPage']
                images = [b['photo']['src'] for s in page['sections'] for b in s.get('blocks',[]) if b['kind']=='image']
                self.assertEqual(images,['https://aihot.news/visible.png'])

    def test_trailing_gallery_does_not_capture_controls_or_unrelated_sections(self):
        button = '<button class="cursor-zoom-in"><img src="/sample.png"></button>'
        for snippet in ['<div class="grid"><button><img src="/icon.png"></button></div>',
                        '<div class="grid">'+button.replace('<img','<img hidden')+'</div>',
                        '<div class="grid" aria-hidden="true">'+button+'</div>',
                        '<div class="grid">'+button.replace('<button','<button hidden')+'</div>',
                        '<div class="grid">'+button.replace('/sample.png','javascript:bad()')+'</div>',
                        '<div class="grid">'+button.replace('/sample.png','https://user:pwd@invalid.example/')+'</div>',
                        '<nav>'+button+'</nav>','<span>来源</span><div class="grid">'+button+'</div>']:
            raw = article('<p>末段</p>').replace(b'</section>', snippet.encode()+b'</section>')
            self.assertEqual([b['kind'] for b in published_detail(raw)['bodyBlocks']], ['paragraph'])

    def test_shared_parser_refresh_cannot_end_a_failure_backoff(self):
        now = datetime(2026, 12, 25, 8, tzinfo=timezone.utc)
        url = 'https://aihot.news/items/i'
        with TemporaryDirectory(dir=sync.ROOT) as directory:
            def unexpected(*args, **kwargs):
                self.fail('parser update issued a request during backoff')
            cache = AihotCache(Path(directory) / 'http.json', now=now, opener=unexpected)
            until = cache.now + 300
            cache.entries['/items/i'] = dict(payload=dict(detailUrl=url, parserVersion=4),
                                              verified=cache.now-60, checkAfter=until, failures=1, etag='v4')
            self.assertEqual(read_published_item(cache, url), {})
            self.assertEqual(cache.entries['/items/i']['checkAfter'], until)
            self.assertFalse(cache.entries['/items/i'].get('etag'))

    def test_cache_upgrade_preserves_stops_and_does_not_refresh_other_routes(self):
        self.assertFalse(current_item_schema({'parserVersion': 4}))
        self.assertTrue(current_item_schema(published_detail(article('<p>示例</p>'))))
        now = datetime(2026, 12, 25, 8, tzinfo=timezone.utc)
        later = now.timestamp() + 1800
        with TemporaryDirectory(dir=sync.ROOT) as directory, patch.object(sync, 'open_news') as request:
            path = Path(directory) / 'cache.json'
            old = dict(payload={'partial': True}, etag='old', verified=now.timestamp(), checkAfter=later)
            sync.atomic_json(path, dict(entries={'/items/i': old, '/story/s': old, '/': old,
                                                 '/items/g': dict(gone=True, checkAfter=later)},
                                        restrictedRoutes=['/items/held'], pauseUntil=later, unscopedDenial=True))
            with patch.object(sync, 'HTTP_STATE', path):
                fetch = sync.Fetch(now)
                self.assertEqual(fetch.cache.entries['/items/i'], dict(verified=now.timestamp(), checkAfter=later))
                for path_key in ('/', '/story/s'):
                    self.assertEqual(fetch.cache.entries[path_key], old)
                self.assertTrue(fetch.revoked('/items/held'))
                self.assertTrue(fetch.revoked('/items/g'))
                self.assertEqual(fetch.cache.state['pauseUntil'], later)
                self.assertTrue(fetch.cache.state['unscopedDenial'])
                fetch.cache.entries['/items/i'].update(payload={'new': True}, etag='new')
                fetch.save()
                restored = sync.Fetch(now)
                self.assertEqual(restored.cache.state['selectedItemVersion'], ITEM_DETAIL_VERSION)
                self.assertEqual(restored.cache.entries['/items/i']['etag'], 'new')
                self.assertEqual(restored.cache.entries['/items/i']['payload'], {'new': True})
                request.assert_not_called()
