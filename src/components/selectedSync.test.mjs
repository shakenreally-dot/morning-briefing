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
    const data = mergeSelection(manifest,{events:[{id:'briefing-article-f',title:'财经',origin:'briefing',
      intraday:true,format:'article',fullTextStatus:'complete',hasReaderFile:true,
      timelineAt:'2026-12-22T01:30:00Z',canonical:{kind:'update',date:'2026-12-22',id:'f'}}]});
    const html = renderToStaticMarkup(createElement(WorkbenchHome,{data,filters:{category:'',query:'',collapsedDays:[]},
      savedFeatureIds:new Set(), onToggleSaveFeature:()=>{}}));
    assert.match(html,/#event\/aihot-b.*热点.*312 热度.*https:\/\/aihot.news\/story\/d.*详情待补/);
    assert.match(html,/厂商.*模型.*收藏.*#feature\/aihot-item-a.*模型，发布！.*完整导语.*财经.*https:\/\/aihot.news\/items\/c.*详情待补/);
    assert.doesNotMatch(html,/仅显示收录时间|#feature\/aihot-item-c|#event\/aihot-d/);
  } finally { await server.close(); }
});
