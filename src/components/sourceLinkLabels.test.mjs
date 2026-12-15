import assert from 'node:assert/strict';
import test from 'node:test';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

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
