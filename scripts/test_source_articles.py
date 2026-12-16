from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from source_articles import archive_load, archive_save, extract, translate, with_source, needs_translation, rss_bodies, single_record, fill_same_original

ORIGINAL = 'https://example.org/press/release'


class SourceArticles(unittest.TestCase):
    def test_google_lead_video_and_fallback_are_not_a_second_article_image(self):
        base = 'https://storage.googleapis.com/gweb-uniblog-publish-prod/'
        clip, poster = base+'original_videos/intro.mp4', base+'images/intro.webp'
        url = 'https://blog.google/news/story/'
        html = f'''<body><section class="uni-article-hero">
          <div class="uni-article-hero__meta-wrapper"><p>{'Introductory text. '*9}</p></div>
          <div class="uni-article-hero__media-slot">
          <uni-video-player video-provider="self-hosted" video-url="{clip}"
            poster-image-url="{poster}" aria-label="Music clip"></uni-video-player>
          <img class="uni-article-hero__image" src="/fallback.png"></div></section>
          <div class="article-container__content"><p>{'Original article text. '*12}</p>
          <uni-youtube-player-article video-id="Abcdefg_123"></uni-youtube-player-article>
          <uni-quote-media-carousel quote="Quoted material" author-name="Author"></uni-quote-media-carousel>
          </div><p class="uni-footnotes__text" id="fn-1">Sample size.</p></body>'''
        rows = extract(html.encode(), url)
        self.assertEqual([r['kind'] for r in rows], ['paragraph','video','paragraph','video','quote','paragraph'])
        self.assertEqual(rows[1], {'kind':'video','embed':False,'sourceUrl':url,'url':clip,
                                   'poster':poster,'text':'Music clip'})
        self.assertEqual(rows[-1]['id'], 'fn-1')
        self.assertEqual(rows[3]['url'], 'https://www.youtube.com/embed/Abcdefg_123')
        without = html.replace('uni-video-player','span')
        self.assertEqual(extract(without.encode(),url)[1]['photo']['src'], 'https://blog.google/fallback.png')
        remote = html.replace(poster, 'https://example.org/unrelated.webp')
        self.assertNotIn('poster', extract(remote.encode(), url)[1])
        for other in ['http://example.org/a.mp4', base+'original_videos/../a.mp4',
                      'https://storage.googleapis.com/unrelated/original_videos/lead.mp4', '']:
            with self.assertRaisesRegex(ValueError,'题头视频'):
                extract(html.replace(clip,other).encode(),url)

    def test_source_order_and_relative_media(self):
        raw = b'''<html><body><main><article><p>An original publication. This is an introduction
          to the source with sufficient text to establish the document scope.</p><figure>
          <img src="/fig.jpg"><figcaption>Original caption</figcaption></figure>
          <iframe src="/demos/1" title="Demo"></iframe><p>One<img src="/inline.png">Two</p>
          <video poster="/poster.png"><source src="/movie.mp4"></video>
          <table><tr><th>Name</th></tr><tr><td>Value</td></tr></table></article></main></body></html>'''
        blocks = extract(raw, ORIGINAL)
        self.assertEqual([b['kind'] for b in blocks],
                         ['paragraph','image','video','paragraph','image','paragraph','video','table'])
        self.assertEqual(blocks[1]['photo']['caption'],'Original caption')
        self.assertEqual(blocks[2]['url'],'https://example.org/demos/1')
        self.assertEqual(blocks[6]['poster'],'https://example.org/poster.png')
        self.assertEqual(blocks[7]['rows'],[['Value']])

    def test_restricted_source_is_not_a_complete_article(self):
        with self.assertRaisesRegex(ValueError,'订阅'):
            extract(b'<html><head><script type="application/ld+json">{"isAccessibleForFree":false}</script></head>'
                    b'<body><article>Teaser</article></body></html>', ORIGINAL)

    def test_long_teaser_with_subscription_wall(self):
        raw = b'<html><body><article><p>'+ b'Preview text. '*40 + b'</p><div class="paywall">Subscribe for the rest</div></article></body></html>'
        with self.assertRaisesRegex(ValueError,'订阅'):
            extract(raw,ORIGINAL)

    def test_mixed_text_list_table_and_code(self):
        raw = b'''<html><body><article><div>Before heading<h2>Heading</h2>After heading</div>
          <p>This is a fully accessible source article with enough introductory explanatory text for the source scope detector.</p>
          <ol start="3"><li value="5">First <em>part</em><ul><li>Nested</li></ul></li></ol>
          <table><tr><td colspan="2"><a href="/link"><img src="/image.png">Click</a></td></tr></table>
          <pre>if true:\n    keep spaces</pre></article></body></html>'''
        b=extract(raw,ORIGINAL)
        self.assertEqual([x['text'] for x in b[:3]],['Before heading','Heading','After heading'])
        ol=next(x for x in b if x['kind']=='list')
        self.assertEqual((ol['ordered'],ol['start'],ol['entries'][0]['value']),(True,3,5))
        self.assertEqual(ol['entries'][0]['blocks'][-1]['kind'],'list')
        cell=next(x for x in b if x['kind']=='table')['tableRows'][0]['cells'][0]
        self.assertEqual(cell['colspan'],2)
        self.assertEqual(cell['inline'][0]['url'],'https://example.org/link')
        self.assertEqual(cell['inline'][0]['children'][0]['photo']['src'],'https://example.org/image.png')
        self.assertEqual(b[-1]['text'],'if true:\n    keep spaces')

    def test_existing_body_keeps_upstream_section_order(self):
        sections = [{'kind':'guide'}, {'kind':'reason'}, {'kind':'body','heading':'正文 · AI 翻译',
                     'blocks':[{'kind':'paragraph','text':'正文'}]}, {'kind':'gallery'}]
        reading = {'fullTextStatus':'complete','originalUrl':ORIGINAL,'bodyBlocks':sections[2]['blocks'],
                   'aihotPage':{'sections':sections}}
        result = with_source({'sourceUrl':'https://aihot.news/items/test','originalUrl':ORIGINAL},reading)
        self.assertEqual(result['aihotPage']['sections'],sections)

    def test_additional_body_is_attached_to_guide(self):
        record = {'sourceUrl':'https://aihot.news/items/abc','originalUrl':ORIGINAL,
                  'aihotPage':{'sections':[{'kind':'guide'},{'kind':'reason'}]}}
        reading = {'originalUrl':ORIGINAL,'fullTextStatus':'complete','bodyBlocks':[{'kind':'paragraph','text':'全文'}]}
        result = with_source(record,reading)
        self.assertEqual([s['kind'] for s in result['aihotPage']['sections']],['guide','body','reason'])
        self.assertEqual(len(record['aihotPage']['sections']),2)

    def test_translation_keeps_source_media_code_and_links(self):
        source = [{'kind':'paragraph','text':'Read details','inline':[{'tag':'a','url':ORIGINAL,
                   'children':[{'text':'Read details'}]}]}, {'kind':'image','photo':{'src':ORIGINAL,'caption':'Figure caption'}},
                  {'kind':'table','headers':['Location'],'rows':[['London']]},{'kind':'code','text':'print(text)'}]
        translated = translate(source, lambda rows:['中文'+r for r in rows])
        self.assertEqual(translated[0]['inline'][0]['url'],ORIGINAL)
        self.assertEqual(translated[0]['inline'][0]['children'][0]['text'],'中文Read details')
        self.assertEqual(translated[1]['photo']['caption'],'中文Figure caption')
        self.assertEqual(translated[2]['rows'],[['中文London']])
        self.assertEqual(translated[3],source[3])
        self.assertEqual(source[0]['text'],'Read details')
        with self.assertRaisesRegex(ValueError,'不完整'):
            translate(source,lambda rows:[])

    def test_upstream_language_flag_cannot_hide_nested_english(self):
        body=[{'kind':'list','entries':[{'blocks':[{'kind':'paragraph','inline':[{'text':
              'The original speaker explains this entire paragraph in English.'}]}]}]}]
        self.assertTrue(needs_translation(body))
        self.assertFalse(needs_translation([{'kind':'paragraph','text':'这篇报告介绍了 Gemini Live。'}]))

    def test_withdrawn_reader_stays_withdrawn(self):
        record={'id':'aihot-item-abc','readerWithdrawn':True}
        self.assertEqual(with_source(record,{'fullTextStatus':'complete','bodyBlocks':[{}]}),record)

    def test_withdrawn_files_are_removed_and_changed_revision_is_not_reused(self):
        import json
        from feature_readers import publish_readers
        with TemporaryDirectory() as tmp:
            root=Path(tmp); desk=root/'public/data/workbench'; details=desk/'feature-details'
            details.mkdir(parents=True)
            sid='aihot-item-withdrawn'
            (details/(sid+'.json')).write_text('{"old":true}')
            (desk/'features.json').write_text(json.dumps({'events':[{'id':sid,'readerWithdrawn':True,
                                            'bodyBlocks':[{'kind':'paragraph','text':'old'}]}]}))
            archive=root/'source.gz'
            archive_save({sid:{'id':sid,'fullTextStatus':'complete','originalUrl':ORIGINAL,'bodyBlocks':[{}]}},archive)
            publish_readers(desk,archive)
            self.assertFalse((details/(sid+'.json')).exists())
            self.assertNotIn('hasReaderFile',json.loads((desk/'feature-cards.json').read_text())['events'][0])
        rec={'originalUrl':ORIGINAL,'readerSourceVersion':'new'}
        old={'originalUrl':ORIGINAL,'readerSourceVersion':'old','bodyBlocks':[{}],'fullTextStatus':'complete'}
        self.assertNotIn('bodyBlocks',with_source(rec,old))

    def test_rss_guide_and_link_are_not_full_text(self):
        xml="""<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>
        <item><guid>a</guid><description>&lt;p&gt;摘要&lt;/p&gt;</description><content:encoded><![CDATA[<p>摘要</p><p>阅读原文</p>]]></content:encoded></item>
        <item><guid>b</guid><description>brief</description><content:encoded><![CDATA[<p>阅读原文</p>]]></content:encoded></item>
        <item><guid>c</guid><description>brief</description><content:encoded><![CDATA[<p>原作者实际发布的完整短帖。</p>]]></content:encoded></item>
        <item><guid>d</guid><description>brief</description><content:encoded>原出版方完整的纯文本短帖。</content:encoded></item>
        </channel></rss>"""
        self.assertEqual(set(rss_bodies(xml)),{'aihot-item-c','aihot-item-d'})

    def test_live_snapshot_reuses_matching_full_source_on_network_failure(self):
        from unittest.mock import patch
        blocks=[{'kind':'paragraph','text':'本轮核实的来源正文。'}]
        item='https://aihot.news/items/abc'
        record={'id':'aihot-item-abc','sourceUrl':item,'detailUrl':item,'originalUrl':ORIGINAL,
                'sourceName':'原出版方','readerSourceVersion':'current','bodyLanguage':'zh','bodyBlocks':blocks,
                'aihotPage':{'sections':[{'kind':'body','blocks':blocks}]}}
        with patch('source_articles.cached',side_effect=TimeoutError()) as network:
            result=single_record(record,{}, {},None,online=True)
        network.assert_not_called()
        self.assertEqual(result['fullTextStatus'],'complete')
        self.assertEqual(result['bodyBlocks'],blocks)

    def test_current_empty_body_cannot_resurrect_an_old_item(self):
        from unittest.mock import patch
        item='https://aihot.news/items/abc'
        record={'id':'aihot-item-abc','sourceUrl':item,'detailUrl':item,'originalUrl':ORIGINAL,
                'readerSourceVersion':'new','aihotPage':{'sections':[{'kind':'guide'}]},'bodyBlocks':[]}
        seed={record['id']:{**record,'readerSourceVersion':'old','bodyBlocks':[{'kind':'paragraph','text':'旧稿'}]}}
        with patch('source_articles.cached',side_effect=TimeoutError('timed out')) as network:
            result=single_record(record,seed,{},None,online=True)
        self.assertEqual(result['fullTextStatus'],'unavailable')
        self.assertFalse(result['sourceTemporarilyUnavailable'])
        network.assert_called_once_with(ORIGINAL)

    def test_audio_keeps_original_document_position(self):
        raw=b'<html><body><article><p>'+b'First source paragraph. '*8+b'</p><audio><source src="/episode.mp3"></audio><p>Transcript.</p></article></body></html>'
        blocks=extract(raw,ORIGINAL)
        self.assertEqual([b['kind'] for b in blocks],['paragraph','audio','paragraph'])
        self.assertEqual(blocks[1]['url'],'https://example.org/episode.mp3')

    def test_cross_reader_requires_exact_original_and_keeps_distinct_identity(self):
        other=ORIGINAL+'-other'
        rows={'a':{'id':'a','sourceUrl':'https://aihot.news/items/one','originalUrl':ORIGINAL,
                  'fullTextStatus':'complete','bodyBlocks':[{'kind':'paragraph','text':'正文'}]},
              'b':{'id':'b','sourceUrl':ORIGINAL,'originalUrl':ORIGINAL,'fullTextStatus':'unavailable'},
              'c':{'id':'c','sourceUrl':other,'originalUrl':other,'fullTextStatus':'unavailable'}}
        fill_same_original(rows,rows)
        self.assertEqual((rows['b']['id'],rows['b']['fullTextStatus']),('b','complete'))
        self.assertEqual(rows['b']['fullTextVia'],'https://aihot.news/items/one')
        self.assertEqual(rows['c']['fullTextStatus'],'unavailable')

    def test_publisher_report_uses_confirmed_pdf_attachment(self):
        import hashlib
        from unittest.mock import patch
        url='https://data.eastmoney.com/report/report1.html'
        doc='https://pdf.dfcfw.com/example.pdf'
        source={'id':'d','sourceUrl':url,'sourceName':'东方金诚'}
        body=[{'kind':'paragraph','text':'报告正文'}]
        with TemporaryDirectory() as temp, patch('source_articles.CACHE',Path(temp)):
            def local(link):
                return Path(temp)/(hashlib.sha256(link.encode()).hexdigest()+'.html')
            local(url).write_text('<a href="'+doc+'">查看PDF原文</a>')
            missing=single_record(source,{},{},None)
            self.assertEqual(missing['fullTextStatus'],'unavailable')
            local(doc).write_bytes(b'%PDF-1.7')
            with patch('source_pdf.extract_pdf',return_value=body) as extract_pdf:
                result=single_record(source,{},{},None)
            extract_pdf.assert_called_once_with(b'%PDF-1.7',doc)
            self.assertEqual(result['originalUrl'],url)
            self.assertEqual(result['licenseEvidenceUrl'],doc)
            self.assertEqual(result['bodyBlocks'],body)

    def test_archive_deterministic_round_trip(self):
        with TemporaryDirectory() as tmp:
            p=Path(tmp)/'a.gz'
            archive_save({'b':1,'a':'文章'},p)
            first=p.read_bytes()
            archive_save({'a':'文章','b':1},p)
            self.assertEqual(first,p.read_bytes())
            self.assertEqual(archive_load(p),{'a':'文章','b':1})


if __name__ == '__main__':
    unittest.main()
