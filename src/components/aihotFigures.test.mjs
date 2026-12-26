import assert from 'node:assert/strict';
import test from 'node:test';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

test('AIHOT figure text, quotes, lists and merged cells render once in source order', async () => {
  const server = await createServer({
    server: { middlewareMode: true, hmr: false, ws: false },
    appType: 'custom', optimizeDeps: { noDiscovery: true },
  });
  try {
    const { OrderedBodyBlocks } = await server.ssrLoadModule('/src/components/AihotPageReader.tsx');
    const note = text => ({ kind: 'figcaption', blocks: [{ kind: 'paragraph', text }] });
    const blocks = [{ kind: 'figure', blocks: [
      note('copy.wav'),
      { kind: 'quote', text: '摘要', blocks: [{ kind: 'paragraph', inline: [
        { tag: 'mark', children: [{ text: '甲' }] }, { text: '<例>' },
      ] }] },
      { kind: 'figure', blocks: [
        { kind: 'list', items: ['乙'], entries: [{ blocks: [{ kind: 'paragraph', text: '乙' }] }] },
        { kind: 'table', captionInline: [{ text: '表名' }], tableRows: [
          { group: 'thead', cells: [{ tag: 'th', scope: 'colgroup', colspan: 2, text: '类别' }] },
          { group: 'tbody', cells: [{ tag: 'td', rowspan: 2, text: '丙' }, { tag: 'td', text: '1' }] },
          { group: 'tbody', cells: [{ tag: 'td', text: '2' }] },
        ] },
        note('表注'),
      ] },
      { kind: 'paragraph', text: '尾段' },
    ] }];
    const html = renderToStaticMarkup(createElement(OrderedBodyBlocks, { blocks }));
    assert.equal(html.replace(/<[^>]+>/g, ''), 'copy.wav甲&lt;例&gt;乙表名类别丙12表注尾段');
    assert.match(html, /<blockquote><p><mark>甲<\/mark>/);
    assert.match(html, /<caption>表名<\/caption>/);
    assert.match(html, /<th colSpan="2" scope="colgroup">类别<\/th>/i);
    assert.match(html, /<td rowSpan="2">丙<\/td>/i);
    assert.equal((html.match(/<figcaption>/g) || []).length, 2);
    assert.doesNotMatch(html, /<audio|<video|<img|<iframe/);
    const media = renderToStaticMarkup(createElement(OrderedBodyBlocks, { blocks: [
      { kind: 'figure', blocks: [
        note('图前注'),
        { kind: 'quote', blocks: [{ kind: 'image', photo: { src: 'https://aihot.news/one.png' } }] },
        { kind: 'quote', blocks: [{ kind: 'audio', url: 'https://aihot.news/sample.wav' }] },
        { kind: 'paragraph', text: '尾段' },
      ] },
    ] }));
    assert.match(media, /图前注.*<blockquote>.*<img .*one\.png.*<\/blockquote>.*<blockquote>.*<audio .*sample\.wav.*<\/blockquote>.*尾段/s);
    assert.equal((media.match(/<audio /g) || []).length, 1);
    assert.equal((media.match(/<img /g) || []).length, 1);
  } finally {
    await server.close();
  }
});

test('AIHOT item progress is a separate disclosure before the article and its later events', async () => {
  const server = await createServer({
    server: { middlewareMode: true, hmr: false, ws: false },
    appType: 'custom', optimizeDeps: { noDiscovery: true },
  });
  try {
    const { AihotPageReader } = await server.ssrLoadModule('/src/components/AihotPageReader.tsx');
    const entry = { id: 'b', title: '进展标题', sourceName: '媒体甲', url: 'https://aihot.news/items/b',
      timelineAt: '2026-12-24T08:30:12Z', timeText: '16:30' };
    const page = { title: '样稿', sections: [
      { kind: 'item-progress', heading: '1 条进展', reports: [entry] },
      { kind: 'related-reports', heading: '另外 1 家也报道了', fallbackUrl: 'https://aihot.news/items/a' },
      { kind: 'body', blocks: [{ kind: 'paragraph', text: '文章主文' }] },
      { kind: 'related-reports', heading: '事件后续 · 1', blocks: [{ kind: 'paragraph', text: '后续报道' }] },
    ] };
    const html = renderToStaticMarkup(createElement(AihotPageReader, {
      page, allEvents: [], fullTextStatus: 'aihot-page', onOpenFeature: () => {},
    }));
    assert.match(html, /<details[^>]*><summary>1 条进展<\/summary>.*<time dateTime="2026-12-24T08:30:12Z">16:30<\/time>.*href="https:\/\/aihot\.news\/items\/b".*进展标题.*媒体甲.*<\/details>.*另外 1 家也报道了.*文章主文.*事件后续.*后续报道/is);
    assert.equal((html.match(/进展标题/g) || []).length, 1);
    assert.doesNotMatch(html, /<details[^>]* open/);
  } finally {
    await server.close();
  }
});
