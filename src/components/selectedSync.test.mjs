import test from 'node:test';
import assert from 'node:assert/strict';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

test('AIHOT source order, title links, pending details and mixed finance updates', async () => {
  const server = await createServer({server:{middlewareMode:true,hmr:false,ws:false},
    appType:'custom', optimizeDeps:{noDiscovery:true}});
  try {
    const {WorkbenchHome} = await server.ssrLoadModule('/src/components/WorkbenchHome.tsx');
    const {mergeSelection,validSelection} = await server.ssrLoadModule('/src/utils/selected.ts');
    const at = '2026-12-22T02:00:00Z';
    const ready = {hasReaderFile:true,readerSourceVersion:'a'.repeat(64)};
    const article = {id:'aihot-item-a',title:'模型，发布！',summary:'完整导语',sourceName:'厂商',
      timelineAt:at,category:'模型',format:'article',origin:'aihot',sourceUrl:'https://aihot.news/items/a',...ready};
    const hot = {id:'aihot-b',title:'热点',hotRank:1,heat:312,origin:'aihot',format:'event',
      sourceUrl:'https://aihot.news/story/b',...ready};
    const manifest = {checkedAt:at,hotEvents:[hot,{...hot,id:'aihot-d',sourceUrl:'https://aihot.news/story/d',
      hotRank:2,heat:100,hasReaderFile:false,title:'待补事件'}],timelineComplete:true,
      events:[article,{...article,id:'aihot-item-c',title:'待补单篇',timelineAt:'2026-12-22T01:00:00Z',
        hasReaderFile:false,sourceUrl:'https://aihot.news/items/c'}]};
    assert.equal(validSelection(manifest),true);
    assert.equal(validSelection({...manifest,hotEvents:[{...hot,sourceUrl:'https://other.example/'}]}),false);
    const archive = {events:[{id:'briefing-article-f',title:'财经',origin:'briefing',
      intraday:true,format:'article',fullTextStatus:'complete',hasReaderFile:true,
      timelineAt:'2026-12-22T01:30:00Z',canonical:{kind:'update',date:'2026-12-22',id:'f'}}]};
    const render = selection => renderToStaticMarkup(createElement(WorkbenchHome,{
      data:mergeSelection(selection,archive), filters:{category:'',query:'',collapsedDays:[]},
      savedFeatureIds:new Set(), onToggleSaveFeature:()=>{}}));
    const html = render(manifest);
    assert.match(html,/#event\/aihot-b.*热点.*312 热度.*https:\/\/aihot.news\/story\/d.*详情待补/);
    assert.match(html,/厂商.*模型.*收藏.*#feature\/aihot-item-a.*模型，发布！.*完整导语.*财经.*https:\/\/aihot.news\/items\/c.*详情待补/);
    assert.doesNotMatch(html,/仅显示收录时间|#feature\/aihot-item-c|#event\/aihot-d/);
    assert.match(html,/热榜同步于北京时间 2026-12-22 10:00/);
    assert.match(html,/精选时间轴 12\/22 10:00 同步/);

    const cardAt = { ...article, timeBasis:'timeline', timelineAt:'2026-12-28T13:21:04.288Z',
      publishedAt:'2026-12-28T14:19:09.000Z', itemTimelineAt:'2026-12-28T14:34:05.816Z' };
    const above = { ...manifest.events[1], timeBasis:'timeline', timelineAt:'2026-12-28T13:38:00Z',
      itemTimelineAt:'2026-12-28T13:38:00Z' };
    const grouped = { ...manifest, checkedAt:'2026-12-29T01:31:00Z', events:[above,cardAt] };
    assert.ok(validSelection(grouped));
    const clocks = render(grouped);
    assert.match(clocks,/21:38.*待补单篇.*单篇收录 21:38.*21:21.*列表.*模型，发布！.*原文发表 22:19 · 单篇收录 22:34/);
    assert.doesNotMatch(clocks,/收录于北京时间 21:21|单篇收录 21:21/);
    const prior = render({...grouped,events:[{...cardAt,itemTimelineAt:undefined}]});
    assert.match(prior,/21:21.*列表.*原文发表 22:19/);
    assert.doesNotMatch(prior,/单篇收录|收录于北京时间 21:21/);
    const crossDay = render({...grouped,events:[{...cardAt,itemTimelineAt:'2026-12-28T16:34:00Z'}]});
    assert.match(crossDay,/单篇收录 [^<]*29[^<]*00:34/);
    for (const good of ['2024-02-29T23:59:59.999999-07:00','2026-12-29T09:31+08:00',
      '2026-12-29T01:31:00Z']) {
      assert.equal(validSelection({...grouped,events:[{...cardAt,itemTimelineAt:good}]}),true,good);
    }
    for (const bad of ['not-a-date','2026-12-28','2026-12-28T14:34:00','2026-12-29T01:32:00Z',null,
      '0000-01-01T00:00Z','0001-01-01T00:00+03:00','2026-02-30T00:01Z','2026-12-20T24:00Z',
      '2026-12-27T18:00:00+00:60','2026-12-21T01:00:00-25:00','2026-12-21T12:00:00Z\n',
      '2026-12-21T11:59:60Z','2026-12-21T01:00:00.1234567Z','2026-12-29T01:31:00.000001Z']) {
      assert.equal(validSelection({...grouped,events:[{...cardAt,itemTimelineAt:bad}]}),false,String(bad));
    }

    const newer = '2026-12-22T03:00:00Z';
    const hotOnly = {...manifest,checkedAt:newer,hotCheckedAt:newer,timelineCheckedAt:at,
      timelineComplete:false,timelineVerifiedCount:1};
    assert.equal(validSelection(hotOnly),true);
    const hotOnlyHtml = render(hotOnly);
    assert.match(hotOnlyHtml,/热榜同步于北京时间 2026-12-22 11:00/);
    assert.match(hotOnlyHtml,/精选时间轴 12\/22 10:00 同步/);
    assert.match(hotOnlyHtml,/已核对前 1 条，较早内容待核对/);
    assert.match(hotOnlyHtml,/待补单篇/);

    const timelineOnly = {...manifest,checkedAt:newer,hotCheckedAt:at,timelineCheckedAt:newer,timelineVerifiedCount:2};
    assert.equal(validSelection(timelineOnly),true);
    const timelineOnlyHtml = render(timelineOnly);
    assert.match(timelineOnlyHtml,/热榜同步于北京时间 2026-12-22 10:00/);
    assert.match(timelineOnlyHtml,/精选时间轴 12\/22 11:00 同步/);
    assert.doesNotMatch(timelineOnlyHtml,/较早内容待核对/);

    const legacyPartial = render({...manifest,timelineComplete:false});
    assert.match(legacyPartial,/时间轴未能完整载入，较早内容待核对/);
    assert.doesNotMatch(legacyPartial,/已核对前/);
    for (const bad of [{hotCheckedAt:'不明时间'}, {timelineCheckedAt:'2026-12-22'},
      {timelineVerifiedCount:-1}, {timelineVerifiedCount:3}, {timelineVerifiedCount:1.5}]) {
      assert.equal(validSelection({...hotOnly,...bad}),false);
    }
  } finally { await server.close(); }
});
