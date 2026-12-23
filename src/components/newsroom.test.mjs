import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

test('the latest paper skips previews without removing them from the calendar', async t => {
  const server = await createServer({ server:{ middlewareMode:true, hmr:false, ws:false },
    appType:'custom', optimizeDeps:{ noDiscovery:true } });
  t.after(() => server.close());
  const { readEditionIndex } = await server.ssrLoadModule('/src/utils/reading.ts');
  const { FloatingRailNav } = await server.ssrLoadModule('/src/components/FloatingRailNav.tsx');
  const issue = date => ({id:date, date, cutoff:date+'T09:30:00+08:00', preview:false});
  const previews = [{...issue('2026-12-25'),preview:true},
    {...issue('2026-12-24'),id:'preview-2026-12-24'}];
  const rows = [issue('2026-12-22'),...previews,issue('2026-12-23')];
  const fetch = t.mock.method(globalThis,'fetch', async () => Response.json(rows));
  const { list,latest } = await readEditionIndex();
  assert.equal(list.length,4);
  assert.equal(latest.id,'2026-12-23');
  fetch.mock.mockImplementation(async () => Response.json(previews));
  await assert.rejects(readEditionIndex(), /尚无已发布的正刊/);
  const html = renderToStaticMarkup(createElement(FloatingRailNav, {
    active:'featured', savedCount:0, currentEditionId:'2026-12-22',
  }));
  assert.match(html,/href="#edition"/);
  assert.doesNotMatch(html,/href="#edition\//);
});

test('source photos are credited, deduplicated and accessible before the full body', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom', optimizeDeps:{ noDiscovery:true } });
  try {
    const { articlePictures } = await server.ssrLoadModule('/src/components/ReaderPhotos.tsx');
    const { AihotPageReader, isDirectVideoUrl, OrderedBodyBlocks } = await server.ssrLoadModule('/src/components/AihotPageReader.tsx');
    const media = 'https://aihot.news/api/img-proxy?u='+
      encodeURIComponent('https://video.twimg.com/amplify_video/112233/vid/movie.mp4?tag=1');
    assert.equal(isDirectVideoUrl(media),true);
    const clip = {kind:'video',url:media,sourceUrl:'https://example.org/source'};
    const clips = renderToStaticMarkup(createElement(OrderedBodyBlocks,{
      blocks:[clip,{kind:'paragraph',text:'说明'},clip,{...clip,url:'https://example.org/unsupported'}],
    }));
    assert.equal((clips.match(/preload="none"/g) ?? []).length,2);
    assert.match(clips,/第 1 段视频.*第 2 段视频.*前往来源观看视频/);
    assert.doesNotMatch(clips,/重新加载视频|autoPlay/);
    assert.equal(isDirectVideoUrl('https://www.news.cn/source.mp4'),true);
    for (const bad of [media+'&u=another',media.replace('video.twimg.com','example.org'),
      media.replace('aihot.news','aihot.news.invalid'),media.replace('movie.mp4','movie.html')]) {
      assert.equal(isDirectVideoUrl(bad),false);
    }
    const image = id => ({ src:'./media/news/' + id + '.jpg', credit:'发布者', sourceUrl:'https://example.org/report' });
    const block = (pic) => ({ kind:'image', photo:pic });
    const para = text => ({ kind:'paragraph', text });
    const blocks = [para('报道第一段'),block(image(1)),block(image(1)),
      { kind:'quote', blocks:[{kind:'paragraph',inline:[{tag:'img',photo:image(2)}]}] },
      { kind:'list',entries:[{blocks:[block(image(3))]}] },block(image(4)),
      block({...image(5),credit:''}),block({...image(6),src:'./media/news/../foo.jpg'}),
      block({...image(7),sourceUrl:'javascript:bad'}),para('报道最后一段')];
    assert.deepEqual(articlePictures(blocks).map(o=>o.src),[1,2,3,4].map(id=>image(id).src));
    const render = (url,status='complete') => renderToStaticMarkup(createElement(AihotPageReader, {
      page:{title:'标题',sections:[
        {kind:'guide',blocks:[para('导读内容')]},{kind:'reason',heading:'推荐理由',blocks:[para('其他材料')]},
        {kind:'body',blocks}
      ]}, fullTextStatus:status,originalUrl:url,allEvents:[],onOpenFeature:()=>{},embedded:true,
    }));
    const full = render('https://example.org/report');
    const quote = renderToStaticMarkup(createElement(AihotPageReader,{
      page:{title:'引用测试',sections:[{kind:'body',blocks:[para('原帖')]},
        {kind:'quoted-post',headingInline:['引用','署名','@','handle'].map(text=>({text})),blocks:[para('原话')]}]},
      fullTextStatus:'complete',originalUrl:'https://example.org/source',allEvents:[],onOpenFeature:()=>{},embedded:true,
    }));
    assert.match(quote,/引用 <strong>署名<\/strong> <span>@handle<\/span>/);
    assert.match(full,/查看报道原图，共 4 张/);
    assert.match(full,/放大第 2 张原图/);
    assert.match(full,/读全文/);
    assert.ok(full.indexOf('导读内容')<full.indexOf('报道第一段'));
    assert.ok(full.indexOf('报道最后一段')<full.indexOf('其他材料'));
    const short = render('https://x.com/issuer/status/11');
    assert.ok(short.indexOf('报道第一段')<short.indexOf('导读内容'));
    assert.match(short,/原帖全文/);
    assert.doesNotMatch(render('https://example.org/teaser','unavailable'),/查看报道原图|读全文/);
  } finally {
    await server.close();
  }
});

test('broker roundups keep the original report date separate from the signed column and morning', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom', optimizeDeps:{ noDiscovery:true } });
  try {
    const { resolveBrokerLedger } = await server.ssrLoadModule('/src/components/BrokerMorningPanel.tsx');
    const { BrokerDetail } = await server.ssrLoadModule('/src/components/BrokerDetail.tsx');
    const date = '2026-12-15';
    const item = { name:'中信证券', status:'verified', sourceType:'媒体转述',
      sourceUrl:'https://www.cls.cn/detail/100', sourceName:'财联社', publishedAt:'2026-12-15T08:05+08:00',
      theme:'设备验证周期',judgment:'判断',reason:'依据' };
    const ref = { title:'设备行业展望',url:'https://m.gelonghui.com/p/123456',
      column:'中信证券研究',reportDate:'2026-12-13',columnDate:'2026-12-14' };
    const ledger = reportReference => resolveBrokerLedger(date,[],{date, brokers:[{...item,reportReference}]}).rows[0];
    const render = r => renderToStaticMarkup(createElement(BrokerDetail,{issue:{date,id:date},row:ledger(r)}));
    const html = render(ref);
    for (const term of ['研报发布 2026-12-13', '专栏刊载 2026-12-14', '晨会收录', '08:05', '媒体转述', ref.url, item.sourceUrl]) {
      assert.ok(html.includes(term),term);
    }
    assert.doesNotMatch(render({...ref,reportDate:undefined}),/研报发布/);
    for (const bad of [{reportDate:'2026-12-15'},{columnDate:'2026-12-16'},
      {reportDate:'2026-02-30'},{url:'https://m.gelonghui.com.example.org/p/1'}]) {
      assert.equal(ledger({...ref,...bad}).reportReference,undefined);
    }
  } finally {
    await server.close();
  }
});

test('the text-only speed read follows the issue order, including separate supplements', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom', optimizeDeps:{ noDiscovery:true } });
  try {
    const { BriefingMasthead } = await server.ssrLoadModule('/src/components/BriefingMasthead.tsx');
    const { editionLineup } = await server.ssrLoadModule('/src/utils/edition.ts');
    const { briefingStoryEntryHref } = await server.ssrLoadModule('/src/utils/reading.ts');
    const { DailyBriefingPaper } = await server.ssrLoadModule('/src/components/DailyBriefingPaper.tsx');
    const day = '2026-12-17';
    const archive = JSON.parse(readFileSync('public/data/editorial/' + day + '.json','utf8'));
    const lead = archive.events.find(row => !row.media && row.useEditionReader);
    const issue = {...archive, events:[lead], storyCount:1, frontPageIds:[lead.id]};
    const lineup = editionLineup(issue);
    const props = {issue, issues:[issue], lineup, readIds:new Set(), skippedIds:new Set(), getSources:()=>[]};
    const paper = renderToStaticMarkup(createElement(DailyBriefingPaper,props));
    const contents = renderToStaticMarkup(createElement(BriefingMasthead,{
      ...props, activeView:'paper', readCount:0, savedCount:0, stories:lineup.all, contentsOpen:true,
    }));
    for (const markup of [paper,contents]) {
      assert.deepEqual([...markup.matchAll(/href="(#story\/[^"]+)"/g)].map(m=>m[1]),['#story/'+day+'/'+lead.id]);
      assert.doesNotMatch(markup,/<img |<figure/);
    }
    for (const day of ['2026-12-15','2026-12-09']) {
      const issue = JSON.parse(readFileSync('public/data/editorial/' + day + '.json','utf8'));
      const { front, supplements, all } = editionLineup(issue);
      assert.deepEqual(front.map(s=>s.id),issue.frontPageIds);
      assert.equal(new Set(all.map(s=>s.id)).size,all.length);
      if (day === '2026-12-09') {
        assert.equal(supplements.length,1);
        const withExtra = { ...issue, frontPageIds:[...issue.frontPageIds,supplements[0].id] };
        assert.deepEqual(editionLineup(withExtra).all,all);
      }
      const props = { issue, issues:[issue], activeView:'paper', readCount:1, savedCount:10, stories:all };
      const render = changes => renderToStaticMarkup(createElement(BriefingMasthead,{...props,...changes}));
      const closed = render({contentsOpen:false});
      assert.match(closed,/aria-label="选期日历，当前/);
      assert.match(closed,/aria-expanded="false" aria-controls="edition-contents"/);
      assert.ok(closed.includes('本期速读 · ' + all.length + ' 篇'));
      assert.doesNotMatch(closed,/href="#story\//);
      const open = render({contentsOpen:true});
      const links = [...open.matchAll(/<a href="([^"]+)"/g)].map(m=>m[1]);
      assert.deepEqual(links, all.map(story=>briefingStoryEntryHref(issue.id,issue.date,story,null)));
      assert.doesNotMatch(open,/<img |<video /);
      assert.doesNotMatch(render({contentsOpen:true,compact:true}),/本期速读|选期日历/);
      assert.doesNotMatch(render({contentsOpen:true,activeView:'archive'}),/本期速读/);
      if (day === '2026-12-15') {
        assert.ok(links.length>=14);
        assert.match(open,/国家统计局/);
        assert.ok((open.match(/>配图<\/span>/g) ?? []).length>=10);
        assert.ok(links.every(link=>link.startsWith('#story/' + day + '/')));
      }
    }
  } finally {
    await server.close();
  }
});

test('rank expansion, search, timeline order and complete daily reading paths', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom', optimizeDeps:{ noDiscovery:true } });
  try {
    const { WorkbenchHome } = await server.ssrLoadModule('/src/components/WorkbenchHome.tsx');
    const { cardPreview, parseCardPreviews } = await server.ssrLoadModule('/src/components/SafeStoryPhoto.tsx');
    const id = '1234567890abcdef12345678';
    const src = './media/news/' + id + '.jpg';
    const manifest = parseCardPreviews(id + ' news/old-photo.jpg~' + id + ' news/bad.jpg~../file');
    assert.equal(cardPreview(src, manifest), './media/previews/' + id + '.webp');
    assert.equal(cardPreview('./media/news/old-photo.jpg', manifest), './media/previews/' + id + '.webp');
    assert.equal(cardPreview('./media/news/bad.jpg', manifest), undefined);
    for (const bad of [src + '?x', 'https://host/' + src, src.replace('news/', 'news/../'),
      src.replace('jpg', 'gif'), src.replace(id, id.toUpperCase())]) {
      assert.equal(cardPreview(bad, manifest), undefined);
    }
    assert.equal(cardPreview(src, new Map()), undefined);
    const { selectDailyFrontPageStories } = await server.ssrLoadModule('/src/utils/edition.ts');
    const { featuredEntryHref, briefingStoryEntryHref, verifiedFeatureSync } = await server.ssrLoadModule('/src/utils/reading.ts');
    const { renderInlineNodes, collectBlockImageKeys } = await server.ssrLoadModule('/src/components/AihotPageReader.tsx');
    const archived = './media/news/cover.png';
    const inline = [{tag:'img',photo:{src:archived,alt:'原图'}},{tag:'em',text:'原图图注'}];
    const rendered = renderToStaticMarkup(createElement('p',null,renderInlineNodes(inline)));
    assert.ok(rendered.includes(`src="${archived}"`));
    assert.match(rendered, /<img.*<em>原图图注<\/em>/);
    assert.ok(collectBlockImageKeys([{kind:'paragraph',inline}]).has(archived));
    assert.doesNotMatch(renderToStaticMarkup(createElement('p',null,
      renderInlineNodes([{tag:'img',photo:{src:'./media/../wrong.png'}}]))), /<img/);
    const issue = JSON.parse(readFileSync('public/data/editorial/2026-12-14.json', 'utf8'));
    const { editionReaderState, findReadingArticle, readJson } = await server.ssrLoadModule('/src/utils/reading.ts');
    const stories = selectDailyFrontPageStories(issue);
    const reading = JSON.parse(readFileSync('public/data/workbench/reading/2026-12-14-revision.json', 'utf8'));
    for (const story of stories) {
      assert.equal(editionReaderState(story, undefined), 'loading');
      assert.equal(editionReaderState(story, null), 'missing');
      assert.equal(editionReaderState(story, reading), 'ready');
      const wrongReader = { articles: { [story.id]: { ...reading.articles[story.id], sourceUrl: 'https://example.org/other' } } };
      assert.equal(findReadingArticle(wrongReader, story), undefined);
      assert.equal(editionReaderState(story, {articles:{}}), 'missing');
    }
    const updates = JSON.parse(readFileSync('public/data/updates/2026-12-14.json', 'utf8'));
    const base = JSON.parse(readFileSync('public/data/workbench/reading/2026-12-14.json', 'utf8'));
    const item = updates.events.find(row => row.id === 'af8b0b54693e8925');
    const key = 'briefing-article-' + item.id;
    const updateCard = {id:key, format:'article', origin:'briefing', intraday:true, fullTextStatus:'complete',
      hasReaderFile:true, canonical:{kind:'update',date:updates.date,id:item.id}};
    const expected = '#update/' + updates.date + '/' + item.id;
    assert.equal(featuredEntryHref(updateCard),expected);
    assert.equal(featuredEntryHref(updateCard,{features:{[key]:key}}),expected);
    assert.equal(editionReaderState(item, undefined),'loading');
    assert.equal(editionReaderState(item, null),'missing');
    assert.equal(editionReaderState(item, base),'ready');
    assert.equal(findReadingArticle(base,item).bodyBlocks.filter(block => block.kind === 'image').length,3);
    const originalFetch = globalThis.fetch;
    try {
      let requests = 0;
      globalThis.fetch = async () => ++requests === 1 ? new Response('',{status:502}) : Response.json({ok:true});
      assert.equal((await readJson('read.json', undefined, true)).ok, true);
      assert.equal(requests, 2);
      requests = 0;
      globalThis.fetch = async () => { requests++; return new Response('',{status:429}); };
      assert.equal(await readJson('read.json', undefined, true), null);
      assert.equal(requests, 1);
    } finally {
      globalThis.fetch = originalFetch;
    }
    assert.deepEqual(stories.map(row => row.id), issue.frontPageIds);
    for (const story of stories) {
      const fake = {issues: {[issue.id]:{[story.id]:'old-event'}}};
      assert.equal(briefingStoryEntryHref(issue.id,issue.date,story,fake),'#story/'+issue.id+'/'+story.id);
    }
    const blank = () => {};
    const common = { origin:'aihot', category:'科技', updatedAt:'2026-12-14T01:10:00Z', sourceUrl:'https://aihot.news/hot' };
    const top = Array.from({length:10},(_,i) => ({...common, id:'aihot-hot'+i, format:'event', title:'热点事件'+(i+1), hotRank:i+1}));
    const article = {...common, id:'aihot-item-b', format:'article', title:'较新报道',hasReaderFile:true,
      fullTextStatus:'complete',timelineAt:'2026-12-14T01:10:00Z',sourceUrl:'https://aihot.news/items/b'};
    const older = {...article,id:'aihot-item-a',title:'较早报道',timelineAt:'2026-12-14T00:10:00Z',sourceUrl:'https://aihot.news/items/a'};
    const index = {features:{'aihot-item-b':'aihot-hot8'}};
    assert.equal(featuredEntryHref(article,index),'#feature/aihot-item-b');
    const render = (hotExpanded, query='', override={}) => renderToStaticMarkup(createElement(WorkbenchHome,{
      data:{events:[older,article,{...top[0],id:'aihot-old',title:'失效排名'}], hotEvents:top,...override},
      eventIndex:index,filters:{hotExpanded,query,collapsedDays:[],category:''},
      savedFeatureIds:new Set(),loading:false,onOpenFeature:blank,onFilterChange:blank,onOpenBriefing:blank,onRefresh:blank,
    }));
    const folded=render(false), expanded=render(true);
    assert.equal((folded.match(/class="wb-hot-item"/g) ?? []).length,5);
    assert.equal((expanded.match(/class="wb-hot-item"/g) ?? []).length,10);
    assert.match(folded,/展开其余 5 条/);
    assert.match(expanded,/收起榜单/);
    assert.doesNotMatch(expanded,/失效排名/);
    assert.match(folded,/较新报道[\s\S]*较早报道/);
    assert.match(render(false,'热点事件10'),/热点事件10/);
    const snapshot = {checkedAt:'2026-12-14T16:04:25Z',ranked:top.map(item=>item.id),selected:[article.id]};
    const sync = verifiedFeatureSync(snapshot,[article,older],top);
    assert.equal(sync.checkedAt,snapshot.checkedAt);
    for (const bad of [{checkedAt:'2026-12-13'}, {checkedAt:'not a date'}, {selected:[]},
      {ranked:[...snapshot.ranked].reverse()},{selected:['missing']},{selected:[article.id,article.id]}]) {
      assert.equal(verifiedFeatureSync({...snapshot,...bad},[article,older],top),undefined);
    }
    assert.equal(verifiedFeatureSync(snapshot,[{...article,fullTextStatus:'unavailable'}],top),undefined);
    const current=render(false,'',{sync,events:[article,older,
      {...older,id:'aihot-item-archived',timelineAt:'2026-12-10T04:00:00Z',title:'过往全文'},
      {...older,id:'aihot-item-preview',fullTextStatus:'unavailable',timelineAt:'2026-12-09T04:00:00Z',title:'会员预览'},
      {...older,id:'intraday-legacy',intraday:true,hasReaderFile:undefined,title:'旧盘中导读'},
      {...older,id:'intraday-fresh',intraday:true,title:'盘中主稿'}]});
    assert.match(current,/12\/15 00:04 同步/);
    assert.match(current,/热榜与精选时间轴同步于北京时间 2026-12-15 00:04/);
    assert.ok(current.includes('较新报道') && current.includes('过往全文') && current.includes('盘中主稿'));
    assert.doesNotMatch(current,/较早报道|会员预览|旧盘中导读/);
    assert.doesNotMatch(folded,/wb-sync-time/);
  } finally {
    await server.close();
  }
});

test('feed failover preserves one verified ranking and full reader bindings', async () => {
  const server = await createServer({server:{middlewareMode:true,hmr:false,ws:false},appType:'custom',optimizeDeps:{noDiscovery:true}});
  const originalFetch = globalThis.fetch;
  try {
    const {readWorkbenchFeatures, readFeatureDetail, readEventDetail, featuredEntryHref} = await server.ssrLoadModule('/src/utils/reading.ts');
    const article = {id:'aihot-item-news',format:'article',title:'报道',origin:'aihot',readerSourceVersion:'r1',
      fullTextStatus:'complete',hasReaderFile:true,sourceUrl:'https://aihot.news/items/news',timelineAt:'2026-12-15T00:00:00Z'};
    const hotEvents = Array.from({length:10},(_,i)=>({id:'aihot-story'+i,hotRank:i+1,heat:20-i,
      origin:'aihot',format:'event',title:'热榜'+i,hasReaderFile:true}));
    const sync = {ranked:hotEvents.map(e=>e.id),selected:[article.id],checkedAt:'2026-12-15T06:00:00Z',
      primary:Object.fromEntries(hotEvents.map(e=>[e.id,article.id]))};
    const good = {events:[...hotEvents,article],hotEvents,sync,aihotStatus:'available'};
    const calls = [];
    const route = (feed,cards,detail) => {
      calls.length = 0;
      globalThis.fetch = async input => {
        const path = input.split('?')[0].split('/').pop();
        if (path==='photos.json') return Response.json({photos:[]});
        calls.push(path);
        const response = {'feature-feed.json':feed,'feature-cards.json':cards,'aihot-item-news.json':detail}[path];
        return response ? Response.json(response) : new Response('',{status:404});
      };
    };
    route(good,null);
    assert.equal((await readWorkbenchFeatures()).sync.checkedAt,sync.checkedAt);
    assert.deepEqual(calls,['feature-feed.json']);
    assert.equal(featuredEntryHref(hotEvents[0],null),'#event/aihot-story0');
    const stale = {...good,sync:{...sync,checkedAt:'2026-12-14T17:04:00Z'}};
    const preview = {...good,events:[...hotEvents,{...article,hasReaderFile:undefined}]};
    for (const bad of [null,{},preview,stale,{...good,events:[...good.events,article]},
      {...good,sync:{...sync,primary:{}}},{...good,sync:{...sync,ranked:[...sync.ranked].reverse()}},
      {...good,hotEvents:[{...hotEvents[0],heat:21},...hotEvents.slice(1)]}]) {
      route(bad,good);
      const recovered = await readWorkbenchFeatures(undefined,Date.parse(sync.checkedAt));
      assert.equal(recovered.events.at(-1).hasReaderFile,true);
      assert.equal(recovered.sync.checkedAt,sync.checkedAt);
      assert.deepEqual(calls,['feature-feed.json','feature-cards.json']);
      route(bad,preview);
      assert.equal(await readWorkbenchFeatures(undefined,Date.parse(sync.checkedAt)),null);
      assert.deepEqual(calls,['feature-feed.json','feature-cards.json']);
    }
    const detail = {...article,bodyBlocks:[{kind:'paragraph',text:'原文'}]};
    for (const change of [{readerWithdrawn:true},{bodyBlocks:[]},{sourceUrl:'wrong'},{readerSourceVersion:'r0'},
      {id:'wrong'},{fullTextStatus:'unavailable'}]) {
      route(null,null,{...detail,...change});
      assert.equal(await readFeatureDetail(article.id,undefined,article),null);
    }
    route(null,null,detail);
    assert.equal((await readFeatureDetail(article.id,undefined,article)).bodyBlocks[0].text,'原文');
    const topic = {...hotEvents[0],primaryArticleId:article.id,reports:[{...article,articleId:article.id}]};
    globalThis.fetch = async () => Response.json(topic);
    assert.equal((await readEventDetail(topic.id,undefined,article.id)).primaryArticleId,article.id);
    assert.equal(await readEventDetail(topic.id,undefined,'wrong'),null);
    assert.equal(await readEventDetail('wrong',undefined,article.id),null);
    topic.reports[0].fullTextStatus = 'unavailable';
    assert.equal(await readEventDetail(topic.id,undefined,article.id),null);
  } finally {
    globalThis.fetch = originalFetch;
    await server.close();
  }
});
