import assert from 'node:assert/strict';
import test from 'node:test';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

test('Morning briefings are readable before the paper, with one topic and an attributed source', async () => {
  const server = await createServer({
    server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom', optimizeDeps: { noDiscovery: true },
  });
  const realFetch = globalThis.fetch;
  try {
    const { BrokerMorningPanel, resolveBrokerLedger } = await server.ssrLoadModule('/src/components/BrokerMorningPanel.tsx');
    const { BrokerDetail } = await server.ssrLoadModule('/src/components/BrokerDetail.tsx');
    const { readResearchIndexSnapshot, buildMarketEditionEntries } = await server.ssrLoadModule('/src/utils/reading.ts');
    const date = '2026-12-15';
    const prior = '2026-12-14';
    const archive = {
      date, brokers: [{
        name: '华泰证券', status: 'verified', sourceType: '媒体转述', theme: '海工行业景气上行',
        sourceUrl: 'https://www.yicai.com/news/103482284.html', sourceName: '第一财经',
        publishedAt: '2026-12-15T08:29:00+08:00', meetingTitle: '券商晨会观点速递',
        judgment: '华泰证券预计海工设备需求有望增长。', reason: '部分海上油气项目重新启动。',
        accountEntryUrl: 'https://example.org/outdated-2022.pdf',
        supplementaryTopics: [{
          title: '其他行业观点', summary: '另一条核实过的判断。', sourceName: '同日转述',
          sourceUrl: 'https://www.cls.cn/detail/123', locator: '原稿的两处定位',
          publishedAt: date + 'T08:00:00+08:00',
        }],
      }],
    };
    const paths = [];
    globalThis.fetch = async url => {
      paths.push(url);
      return Response.json([prior, date, date, 'bad-date']);
    };
    const days = await readResearchIndexSnapshot();
    assert.deepEqual(days, [date, prior]);
    assert.equal(paths.length, 1);
    assert.match(paths[0], /market-dates\.json/);
    assert.deepEqual(buildMarketEditionEntries([{ id: prior, date: prior }], days).map(x => x.id), [date, prior]);
    globalThis.fetch = async url => url.includes('market-dates.json') ? new Response('', { status: 404 }) : Response.json([prior]);
    assert.deepEqual(await readResearchIndexSnapshot(), [prior]);
    const { rows } = resolveBrokerLedger(date, [], archive);
    assert.equal(rows.length, 5);
    assert.equal(resolveBrokerLedger(prior, [], archive).rows.some(r => r.status === 'verified'), false);
    const row = rows.find(r => r.status === 'verified');
    const panel = (opts = {}) => renderToStaticMarkup(createElement(BrokerMorningPanel, {
      date, editionId: date, rows, issueStories: [], updatedAt: date + 'T09:19:00+08:00', onOpenBroker() {}, ...opts,
    }));
    const html = panel();
    assert.equal(html.split(row.theme).length, 2);
    assert.match(html, /09:19 更新/);
    assert.match(html, /#broker\/2026-12-15\//);
    const story = { id: 'linked-story', section: 'A3', title: '关联稿件' };
    const linked = { ...row, storyId: story.id };
    const card = panel({ rows: [linked], issueStories: [story] });
    assert.match(card, /#broker\/2026-12-15\/htsc/);
    assert.doesNotMatch(card, /#story\//);
    const related = renderToStaticMarkup(createElement(BrokerDetail, {
      row: linked, issue: { id: date, date }, linkedStory: story, isPreEdition: false,
    }));
    assert.match(related, /打开关联日报稿件/);
    assert.match(related, /#story\/2026-12-15\/linked-story/);
    assert.doesNotMatch(panel({ loading: true }), /已核实|暂未核实/);
    assert.doesNotMatch(panel({ unavailable: true }), /已核实|暂未核实/);
    assert.doesNotMatch(panel({ updatedAt: prior + 'T09:19:00+08:00' }), /09:19 更新/);
    const detail = renderToStaticMarkup(createElement(BrokerDetail, { row, issue: { id: date, date }, isPreEdition: true }));
    assert.match(detail, /华泰证券 · 海工行业景气上行/);
    assert.ok(detail.includes(row.sourceUrl) && detail.includes(row.judgment) && detail.includes(row.reasons[0]));
    assert.doesNotMatch(detail, /outdated-2022\.pdf/);
    assert.match(detail, /原稿的两处定位/);
    assert.ok(detail.includes('https://www.cls.cn/detail/123'));
  } finally {
    globalThis.fetch = realFetch;
    await server.close();
  }
});
