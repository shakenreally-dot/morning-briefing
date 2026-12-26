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
