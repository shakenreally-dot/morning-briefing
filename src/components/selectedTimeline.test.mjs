import assert from 'node:assert/strict';
import test from 'node:test';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

test('home has an independent selected list and preserves verified local readers', async () => {
  const server = await createServer({ server:{middlewareMode:true,hmr:false,ws:false},
    appType:'custom', optimizeDeps:{noDiscovery:true} });
  try {
    const {WorkbenchHome} = await server.ssrLoadModule('/src/components/WorkbenchHome.tsx');
    const {validIndex} = await server.ssrLoadModule('/src/components/SelectedTimeline.tsx');
    const at = '2026-04-18T02:00:00Z';
    const first = {id:'z',title:'谷歌发布新一代语言模型',timelineAt:at};
    const second = {id:'a',timelineAt:'2026-04-18T02:01:00Z'};
    const index = {checkedAt:second.timelineAt,items:[first,second]};
    assert.ok(validIndex(index));
    assert.ok(!validIndex({...index,items:[second]}));
    for (const bad of [{id:'../evil'},{id:'z'},{timelineAt:'not-a-date'},{body:'raw'},
      {title:'<b>HTML'},{url:'https://elsewhere.example/'}]) {
      assert.ok(!validIndex({...index,items:[first,{...second,...bad}]}));
    }
    const render = (data=null, selected=index) => renderToStaticMarkup(createElement(WorkbenchHome,{
      selectedIndex:selected, data, filters:{collapsedDays:[],query:'',category:''}, savedFeatureIds:new Set(),
    }));
    const html=render();
    assert.match(html,/data-selected-id="z".*10:00.*https:\/\/aihot\.news\/items\/z.*AIHOT 原站.*data-selected-id="a".*10:01.*仅显示收录时间/);
    assert.doesNotMatch(html.slice(html.indexOf('aria-label="AIHOT 精选时间轴"')),/#feature\/|items\/a|<img/);
    const local = {id:'aihot-item-z',readerSourceVersion:'a'.repeat(64),format:'article',origin:'aihot',hasReaderFile:true,
      fullTextStatus:'complete',timelineAt:at,sourceUrl:'https://aihot.news/items/z',title:'在站内阅读全文'};
    const data = {events:[local],hotEvents:[{id:'aihot-top',title:'旧榜事件',hotRank:1}],
      sync:{checkedAt:'2026-04-17T01:00:00Z',selected:[local.id]}};
    const projected = {...index,items:[{id:'z',timelineAt:at,localVersion:local.readerSourceVersion},
      {...second,label:'谷歌 · 发布 · Gemini'}]};
    assert.ok(validIndex(projected));
    // A source timestamp alone must never replace a complete published article.
    const exact = {...local, timelineAt:'2026-04-18T02:01:00Z', timeBasis:'discovered',
      publishedAt:at, sources:[{name:'IT之家',url:'https://example.org/report'}], summary:'已刊摘要', upstreamCategory:'industry'};
    const timeOnly = {...index,items:[{...second,id:'z',timelineAt:'2026-04-18T02:01:00.478Z'},
      {...second,label:'谷歌 · 发布'}]};
    const mixed = render({...data,events:[exact]},timeOnly);
    const [drawer,main] = mixed.slice(mixed.indexOf('<details')).split('</details>');
    assert.match(drawer,/<details class="wb-selected-index"><summary>AIHOT 官方精选索引 · 2 条/);
    assert.doesNotMatch(drawer,/<article|#feature\/|在站内阅读全文/);
    assert.match(main,/feed-day-2026-04-18.*10:01.*收录.*IT之家.*产业.*#feature\/aihot-item-z.*在站内阅读全文.*已刊摘要.*原文发表.*10:00.*阅读/);
    assert.equal(mixed.match(/<article /g)?.length,1);
    assert.doesNotMatch(main,/仅显示收录时间/);
    const projectedHtml = render(data,projected).split('aria-label="本站全文与盘中"')[0];
    assert.match(projectedHtml,/#feature\/aihot-item-z.*在站内阅读全文.*本站全文.*谷歌 · 发布 · Gemini/);
    assert.doesNotMatch(projectedHtml,/aihot\.news\/items\//);
    assert.doesNotMatch(render({events:[]},projected),/#feature\/aihot-item-z/);
    assert.doesNotMatch(render({events:[{...local,readerSourceVersion:'b'.repeat(64)}]},projected)
      .split('aria-label="本站全文与盘中"')[0],/#feature\/aihot-item-z/);
    const sparse = render({events:[{...local, readerSourceVersion:'b'.repeat(64)}]}, {
      ...projected, items:[second, projected.items[0], {...projected.items[1], id:'topic'}],
    }).split('aria-label="AIHOT 精选时间轴"')[1].split('</section>')[0];
    assert.match(sparse,/data-selected-id="a".*10:01.*仅显示收录时间.*data-selected-id="z".*10:00.*仅显示收录时间.*谷歌 · 发布 · Gemini/);
    assert.doesNotMatch(sparse,/<article|wb-folio-card|<a |<button|在站内阅读全文/);
    const both=render(data);
    assert.match(both,/热榜同步于北京时间 2026-04-17 09:00.*旧榜事件.*AIHOT 原站.*本站全文与盘中.*#feature\/aihot-item-z/);
    assert.doesNotMatch(render({events:[{...local,readerWithdrawn:true}]}),/data-selected-id="z"|items\/z/);
  } finally {
    await server.close();
  }
});
