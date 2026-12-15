import assert from 'node:assert/strict';
import test from 'node:test';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

test('one complete independent development opens directly and does not duplicate the main article', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom', optimizeDeps:{ noDiscovery:true } });
  try {
    const { AihotStoryReader } = await server.ssrLoadModule('/src/components/AihotStoryReader.tsx');
    const report = { id: 'progress', title: '独立的更新', source: {name:'发布方'} };
    const view = (primaryArticleId, ready=true) => renderToStaticMarkup(createElement(AihotStoryReader, {
      story: {
        publicId: 'example', title: '专题', timeline: [], officialReports: [], related: [], topics: [], heat: [],
        developments: [{factId:'one', firstReportAt:'2026-12-15T00:00:00Z', title:'专题', representative:report}],
      },
      originalUrl:'https://aihot.news/story/example', primaryArticleId,
      reportArticleMap: new Map(ready ? [['progress','aihot-item-progress']] : []),
      allEvents:[], onOpenFeature:()=>{},
    }));
    const html = view('aihot-item-main');
    assert.match(html,/class="aihot-dev-list"/);
    assert.match(html,/href="#feature\/aihot-item-progress"[^>]*>独立的更新<\/a>/);
    assert.doesNotMatch(html,/wb-dev-toggle-btn|事件进展排序/);
    assert.doesNotMatch(view('aihot-item-progress'),/id="event-developments"/);
    assert.doesNotMatch(view('aihot-item-main', false),/id="event-developments"/);
  } finally {
    await server.close();
  }
});

test('AIHOT reader labels describe their actual link destinations', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom', optimizeDeps:{ noDiscovery:true } });
  try {
    const { FeatureDetail } = await server.ssrLoadModule('/src/components/FeatureDetail.tsx');
    const { AihotStoryReader } = await server.ssrLoadModule('/src/components/AihotStoryReader.tsx');
    const publisher = 'https://www.ithome.com/1/040/972.htm';
    const entry = 'https://aihot.news/items/example';
    const topic = 'https://aihot.news/story/example';
    const noop = () => {};
    const feature = (originalUrl) => renderToStaticMarkup(createElement(FeatureDetail, {
      event: { id: 'aihot-item-example', origin: 'aihot', title: '测试报道', sourceUrl: originalUrl === topic ? topic : entry, originalUrl },
      allEvents: [], saved: false, onBack: noop, onHome: noop, onToggleSave: noop,
      onCopyLink: noop, onOpenFeature: noop, onOpenCanonicalStory: noop,
    }));
    const story = (originalUrl) => renderToStaticMarkup(createElement(AihotStoryReader, {
      story: {
        publicId: 'example', title: '测试专题', timeline: [], developments: [],
        officialReports: [], related: [], topics: [], heat: [],
      },
      originalUrl, allEvents: [], onOpenFeature: noop,
    }));
    const labels = (markup, href) => [...markup.matchAll(/<a\b([^>]+)>([\s\S]*?)<\/a>/g)]
      .filter(([, attrs]) => attrs.includes('href="' + href + '"'))
      .map(([,, inner]) => inner.replace(/<[^>]+>/g, '').trim());

    assert.deepEqual(labels(feature(publisher), publisher), ['阅读原文', '查看原文', '原文']);
    assert.deepEqual(labels(feature(topic), topic), ['打开 AIHOT 专题', '前往 AIHOT 查看原条目', 'AIHOT']);
    assert.ok(labels(story(publisher), publisher).includes('查看原文'));
    assert.ok(labels(story(topic), topic).includes('AIHOT 原专题'));
  } finally {
    await server.close();
  }
});
