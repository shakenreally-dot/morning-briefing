import json
import unittest

from aihot_feed import ItemMarkup
from publisher_scopes import match_scope
from source_articles import blocks_for


def nodes(html):
    markup = ItemMarkup()
    markup.feed(html)
    return list(markup.root.walk())


class PublisherScopesTest(unittest.TestCase):
    def test_npr_transcript_turns_are_not_duplicated_and_audio_is_retained(self):
        html = ('<a class="audio-module-listen" href="https://ondemand.npr.org/episode.mp3">Listen</a>'
                '<div id="storytext"><p>Radio introduction.</p></div>'
                '<div class="transcript storytext"><p><p>Host: first question<p><p>Guest: answer.'
                '<p class="disclaimer">Source notice.</p></div>')
        url = 'https://www.npr.org/a'
        out = list(blocks_for(match_scope(nodes(html), url), url))
        self.assertEqual([b['text'] for b in out if b['kind'] == 'paragraph'],
                         ['Radio introduction.', 'Host: first question', 'Guest: answer.', 'Source notice.'])
        self.assertEqual(out[0]['url'], 'https://ondemand.npr.org/episode.mp3')

    def test_liveblog_introduction_does_not_qualify_as_a_complete_report(self):
        with self.assertRaisesRegex(ValueError, '完整直播'):
            match_scope(nodes('<div class="wysiwyg--all-content"><p>Live intro.</p></div>'),
                        'https://www.aljazeera.com/news/liveblog/topic')

    def test_liveblog_opening_without_a_closing_update_is_partial(self):
        html = ('<div class="wysiwyg-content"><p>This live page is now closed.</p></div>'
                '<div class="live-blog--feed"><div class="card-live">'
                '<h2>Welcome to our coverage</h2></div></div>')
        with self.assertRaisesRegex(ValueError, '收播'):
            match_scope(nodes(html), 'https://www.aljazeera.com/news/liveblog/topic')

    def test_reuters_requires_visible_numbered_paragraphs_and_matching_signoff(self):
        url = 'https://www.reuters.com/world/test/'
        state = {'result': {'canonical_url': '/world/test/', 'sign_off': 'Reporting by Example',
                            'content_elements': [{'type':'paragraph'}, {'type': 'paragraph'}]}}
        prefix = '<script id="fusion-metadata">Fusion.globalContent=' + json.dumps(state) + ';</script>'
        def article(second, signature):
            return prefix + ('<article data-testid="ArticleBody"><div data-testid="paragraph-0">First</div>'
                             '<p data-testid="promo-box">Sign up</p>' + second +
                             '<p data-testid="SignOff">' + signature + '</p></article>')
        with self.assertRaisesRegex(ValueError, '编号'):
            match_scope(nodes(article('', 'Reporting by Example')), url)
        second = '<div data-testid="paragraph-1">Second</div>'
        with self.assertRaisesRegex(ValueError, '署名'):
            match_scope(nodes(article(second, 'Different')), url)
        blocks = list(blocks_for(match_scope(nodes(article(second, 'Reporting by Example')), url), url))
        self.assertEqual([b['text'] for b in blocks], ['First','Second','Reporting by Example'])

    def test_cnbc_requires_article_specific_public_status_and_visible_ending(self):
        url = 'https://www.cnbc.com/article.html'
        body = {'id': '123', 'premium': False, 'body': {'content': []},
                'articleBodyText': 'Visible lead. Required final paragraph.'}
        page = {'id': '123', 'url': url, 'premium': False, 'layout': [
            {'columns': [{'modules': [{'data': body}]}]}]}
        def make_html(prose):
            return ('<script>window.__s_data=' + json.dumps({'page': {'page': page}}) + ';</script>'
                    '<div class="ArticleBody-articleBody"><p>' + prose + '</p></div>')
        with self.assertRaisesRegex(ValueError, '结尾'):
            match_scope(nodes(make_html('Visible lead.')), url)
        self.assertTrue(match_scope(nodes(make_html(body['articleBodyText'])), url))
        page['premium'] = True
        with self.assertRaisesRegex(ValueError, '公开状态'):
            match_scope(nodes(make_html(body['articleBodyText'])), url)
