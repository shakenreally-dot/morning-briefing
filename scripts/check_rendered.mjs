// Walk the real reader paths in an isolated browser. No login, writing or model calls.
import assert from 'node:assert/strict';
import { existsSync, appendFileSync, readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { parseArgs } from 'node:util';
import { chromium } from 'playwright-core';

const { values } = parseArgs({options: {
  revision:{type:'string'}, local:{type:'boolean'}, mobile:{type:'boolean'},
}});
const site = values.local ? 'http://127.0.0.1:4362/' : 'https://shakenreally-dot.github.io/morning-briefing/';
const expected = values.revision;
if (!values.local) assert.match(expected ?? '', /^[0-9a-f]{40}$/, '需要预期发布版本');
const directory = 'dist/data';
const read = name => JSON.parse(readFileSync(join(directory, name + '.json'),'utf8'));
const desk = name => read('workbench/' + name);
const papers = read('issues').filter(item => !item.preview && !item.id.startsWith('preview-'));
const day = papers[0].date;
const edition = read('editorial/' + day);
const reader = (date,id) => desk('story-readers/'+date+'/'+id).articles[id];
const cards = desk('feature-cards');
const {sync} = cards;
const selection = existsSync(join(directory,'workbench/selected/manifest.json'))
  ? desk('selected/manifest') : null;
assert.equal(sync.ranked.length,10,'快照不是完整十榜');
assert.ok(sync.selected.length,'缺少精选时间轴');
assert.ok(edition.frontPageIds.length>0,'本期晨报没有入口');
assert.equal(new Set(edition.frontPageIds).size,edition.frontPageIds.length,'本期晨报入口重复');
const index = new Map(cards.events.map(x=>[x.id,x]));
const article = id => desk('feature-details/' + id);
const brokerDates = readdirSync(join(directory,'workbench/brokers'))
  .filter(f=>/^\d{4}-\d\d-\d\d\.json$/.test(f)).sort().reverse();
const closeFile = readdirSync(join(directory,'workbench/markets'))
  .filter(f=>/^\d{4}-\d\d-\d\d\.json$/.test(f) && f.slice(0,-5)>=day).sort().at(-1);
const slug = {'中信证券':'citic','中金公司':'cicc','中信建投':'csc','华泰证券':'htsc','国泰海通':'gtht'};

function readingProof(copy) {
  assert.equal(copy.fullTextStatus,'complete');
  const words = [];
  const pictures = new Set();
  const captions = [];
  function scan(item) {
    if (Array.isArray(item)) return item.forEach(scan);
    if (!item || typeof item !== 'object') return;
    if (item.photo?.src?.startsWith('./media/news/')) pictures.add(item.photo.src.slice(1));
    Object.values(item).forEach(scan);
  }
  scan(copy.bodyBlocks);
  scan(copy.aihotPage);
  scan({photo:copy.primaryMedia});
  for (const block of copy.bodyBlocks) {
    if (block.kind==='image' && block.photo?.src?.startsWith('./media/news/')) {
      const {src,credit,caption} = block.photo;
      if (credit || caption || block.captionBlocks?.length) {
        captions.push({src:src.slice(1), credit, caption:block.captionBlocks?.length ? '' : caption});
      }
    }
    if (['paragraph','quote','heading'].includes(block.kind)) words.push(block.text);
    if (block.kind==='list') words.push(...(block.items ?? []));
    if (block.kind==='table') words.push(...(block.rows ?? []).flat());
  }
  const lines = words.filter(x=>typeof x==='string').map(x=>x.replace(/[^0-9a-zA-Z\u3400-\u9fff]/gu,'')).filter(Boolean);
  const passages = lines.filter(x=>x.length>=12);
  const text = passages.length ? passages : lines;
  assert.ok(text.length,'无法定位正文');
  return {
    markers:[text[0].slice(0,24),text[Math.floor(text.length/2)].slice(0,24),text.at(-1).slice(-24)],
    pictures:[...pictures], captions,
    original:copy.originalUrl || copy.sourceUrl,
  };
}

async function verifyVersion(page) {
  if (!expected) return;
  const res = await page.request.get(site+'deploy-version.txt?render='+Date.now(),{
    timeout:20000, maxRetries:2, failOnStatusCode:true,
  });
  assert.ok(res.ok(),'无法读取线上版本');
  assert.equal((await res.text()).trim(),expected,'页面检查期间部署版本不符');
}

async function checkTranslatedLists(page, path, copy) {
  if (!copy.editionLocalBody || !copy.originalBodyBlocks?.length) return;
  const expectedItems = [];
  let listIndex = 0;
  // Follow OrderedBodyBlocks in DOM order, including lists nested under a quote or another item.
  function collect(blocks, parent) {
    for (const [i,block] of blocks.entries()) {
      const position = parent+'第'+(i+1)+'块';
      if (block.kind==='quote') collect(block.blocks ?? [],position+'引用内');
      if (block.kind!=='list') continue;
      const list = listIndex++;
      for (const [j,text] of (block.items ?? []).entries()) {
        if (typeof text==='string' && /[\u3400-\u9fff]/u.test(text)) {
          expectedItems.push({list,item:j,text,label:position+'列表第'+(j+1)+'项'});
        }
      }
      for (const [j,entry] of (block.entries ?? []).entries()) {
        collect(entry.blocks ?? [],position+'第'+(j+1)+'项内');
      }
    }
  }
  collect(copy.bodyBlocks,'中文正文');
  if (!expectedItems.length) return;
  // The original lives in a sibling <details>. It cannot satisfy this check even when expanded.
  const body = page.locator('[data-reader-body] > .aihot-reader-root > .aihot-prose:visible').first();
  await body.waitFor({state:'visible'}); // visit() has already waited for the target hash.
  const {route,lists} = await body.evaluate(el=>{
    function visibleItem(li) {
      if (!li.getClientRects().length || getComputedStyle(li).visibility!=='visible') return [];
      const text = li.innerText.replace(/\s/gu,'');
      if (!li.querySelector('a[href],sup')) return [text];
      // Ignore only explicit source-link arrows and numeric superscript references. Never
      // strip numbers from the prose or accept unrendered text from a hidden descendant.
      const nodes = document.createTreeWalker(li,NodeFilter.SHOW_TEXT);
      let all = '', linked = '', plain = '';
      while (nodes.nextNode()) {
        const {data,parentElement} = nodes.currentNode;
        const word = data.replace(/\s/gu,'');
        all += word;
        if (word==='↗' && parentElement.closest('a[href]')?.innerText.trim()==='↗') continue;
        linked += word;
        const note = parentElement.closest('sup')?.innerText.trim();
        if (!note || !/^(?:\d{1,3}|[⁰¹²³⁴⁵⁶⁷⁸⁹]{1,3}|\[\d{1,3}\]|〔\d{1,3}〕)$/u.test(note)) plain += word;
      }
      return all===text ? [text,linked,plain] : [text];
    }
    return {route:location.hash,
      lists:[...el.querySelectorAll('ol,ul')].map(list=>[...list.querySelectorAll(':scope > li')].map(visibleItem))};
  });
  assert.equal(route,path,'译稿正文路由不符 '+path);
  for (const {list,item,text,label} of expectedItems) {
    const rendered = lists[list]?.[item];
    assert.ok(rendered?.[0],path+' '+label+' 未渲染或不可见');
    assert.ok(rendered.includes(text.replace(/\s/gu,'')),path+' '+label+' 渲染与译文不符');
  }
}

async function inspectReader(page, path, copy) {
  const proof = readingProof(copy);
  await checkTranslatedLists(page,path,copy);
  await page.waitForFunction(({path, markers})=>{
    if (location.hash !== path) return false;
    const text = [...document.querySelectorAll('.aihot-prose')].filter(p=>p.getClientRects().length)
      .map(p=>p.innerText).join('').replace(/[^0-9a-zA-Z\u3400-\u9fff]/gu,'');
    return /[\u3400-\u9fff]/u.test(text) && markers.every(m=>text.includes(m));
  }, {path,markers:proof.markers});
  const state = await page.evaluate(async ({pictures,original,captions})=>{
    const imgs = [...document.images].filter(img=>img.getClientRects().length &&
      img.src && pictures.some(src=>new URL(img.src).pathname.endsWith(src)));
    // Trigger native lazy loading without changing the URL or retrying missing files ourselves.
    for (const img of imgs) img.loading='eager';
    const usable = await Promise.race([
      Promise.all(imgs.map(img=>img.decode().then(()=>img,()=>null))),
      new Promise((_,reject)=>setTimeout(()=>reject(Error('原图解码超时')),20000)),
    ]);
    const missing = pictures.filter(src=>!usable.some(img=>img && new URL(img.src).pathname.endsWith(src) &&
      img.naturalWidth>1 && img.naturalHeight>1 && img.getBoundingClientRect().width>0));
    const clean = value=>(value??'').replace(/\s/g,'');
    const uncredited = captions.filter(({src,credit,caption})=>!imgs.some(img=>{
      if (!new URL(img.src).pathname.endsWith(src)) return false;
      const text = clean(img.closest('figure')?.querySelector('figcaption')?.innerText);
      return text && text.includes(clean(credit)) && text.includes(clean(caption));
    })).map(item=>item.src);
    const source = [...document.links].some(link=>link.href===new URL(original).href && link.getClientRects().length);
    return {missing,source,uncredited,overflow:document.documentElement.scrollWidth-innerWidth};
  }, proof);
  assert.deepEqual(state.missing,[],path+' 缺少原图 '+state.missing.join(','));
  assert.deepEqual(state.uncredited,[],path+' 图注或署名不符 '+state.uncredited.join(','));
  assert.ok(state.source,path+' 缺少原文入口');
  assert.ok(state.overflow<=1,path+' 正文横向溢出 '+state.overflow);
  return proof.pictures.length;
}

const allHrefs = loc => loc.evaluateAll(list=>list.map(el=>el.getAttribute('href')));
async function visit(page, locator, path) {
  await locator.scrollIntoViewIfNeeded();
  await locator.evaluate(el=>el.scrollIntoView({block:'center',behavior:'instant'}));
  await locator.click();
  await page.waitForFunction(p=>location.hash===p,path);
}
async function back(page, original, selector) {
  await page.goBack();
  await page.waitForFunction(([path,sel])=>location.hash===path && document.querySelector(sel), [original,selector]);
}

// Simulate a new issue arriving while an undated edition is open. Keep
// synthetic responses confined to the local build, never the public check.
async function verifyIssueArrival(page) {
  if (!values.local || !papers[1]) return;
  await page.route('**/data/issues.json?*', route => route.fulfill({json:papers.slice(1)}), {times:1});
  await page.goto(site+'?before-release#edition');
  await page.waitForFunction(date => document.title.startsWith('晨间简报 · '+date+' '),papers[1].date);
  const lead = page.locator('main a.wb-stretched-link').first();
  const original = await lead.getAttribute('href');
  await visit(page,lead,original);
  await page.locator('#reading-story-heading').waitFor();
  await page.evaluate(() => {
    const now = Date.now();
    Date.now = () => now + 121000;
    window.dispatchEvent(new Event('online'));
  });
  await page.locator('.reading-new-edition').waitFor();
  assert.equal(await page.evaluate(() => location.hash),original,'新刊打断了正在阅读的报道');
  await back(page,'#edition','main a.wb-stretched-link');
  assert.equal(await lead.getAttribute('href'),original,'返回日报未保留原刊');
  await page.locator('button[aria-label="刷新最新一期"]').click();
  await page.waitForFunction(date => document.title.startsWith('晨间简报 · '+date+' '),day);
}

// A dated link can work while the sidebar still takes readers back to yesterday.
async function verifyLatestEntry(page, paths) {
  const previous = papers[1];
  if (!previous) return;
  const rail = page.locator('.workbench-sidebar nav');
  const oldPaper = async () => {
    await page.goto(site+'#edition/'+previous.id,{waitUntil:'domcontentloaded'});
    await page.waitForFunction(date => document.title.startsWith('晨间简报 · '+date+' '), previous.date);
  };
  const latest = async button => {
    await button.click();
    await page.waitForFunction(date => document.title.startsWith('晨间简报 · '+date+' '), day);
    assert.deepEqual(await allHrefs(page.locator('main a.wb-stretched-link')),paths,'日报入口未打开最新正刊');
  };
  for (const button of [rail.getByText('日报',{exact:true}), page.locator('.wb-feed-edition-link')]) {
    await oldPaper();
    await rail.getByText('精选',{exact:true}).click();
    await page.locator('.wb-feed-edition-link').waitFor();
    await latest(button);
  }
  await oldPaper();
  await latest(page.locator('button[aria-label="刷新最新一期"]'));
}

async function verifyCloses(page, snapshot) {
  const path = '#market/'+snapshot.editionDate;
  await page.goto(site+path,{waitUntil:'domcontentloaded'});
  const markets = snapshot.markets.filter(row=>row.key==='cn'||row.key==='hk');
  if (markets.length < 2) await page.locator('[data-market-missing]').waitFor();
  if (!markets.length) return 0;
  const board = page.locator('section[aria-label="昨日股市收盘行情"]');
  await board.waitFor({state:'visible'});
  const tabs = board.getByRole('tab');
  const panel = board.getByRole('tabpanel');
  assert.equal(await tabs.count(),markets.length,path+' 市场数不符');
  let count = 0;
  for (const [i,market] of markets.entries()) {
    const tab = tabs.nth(i);
    assert.ok((await tab.innerText()).includes(market.label),path+' 市场顺序不符');
    await tab.click();
    await page.waitForFunction(j=>document.querySelectorAll('[aria-label="切换股市市场"] [role=tab]')[j]
      ?.getAttribute('aria-selected')==='true',i);
    const text = (await panel.innerText()).replace(/\s/g,'');
    if (market.status==='closed') {
      assert.ok(text.includes(market.label+'昨日休市'),path+' 应为休市');
      continue;
    }
    assert.ok(text.includes(market.tradingDate),path+' 交易日期不符');
    const links = await allHrefs(board.locator('a'));
    for (const item of market.indices) {
      for (const value of [item.name,item.symbol,item.close,item.change,item.pct.toFixed(2)+'%']) {
        assert.ok(text.includes(value.replace(/\s/g,'')),path+' '+item.symbol+' 未显示 '+value);
      }
      if (item.reference) assert.ok(links.includes(item.reference.url),path+' 缺少指数出处');
      count++;
    }
    if (snapshot.editionDate >= '2026-12-22') {
      for (const item of market.news || []) {
        assert.ok(text.includes(item.tag) && text.includes(item.title.replace(/\s/g,'')),path+' 缺少 '+item.tag);
      }
    }
    if (market.sessionNoteSource) assert.ok(links.includes(market.sessionNoteSource.url),path+' 缺少收盘出处');
    assert.ok(await board.evaluate(el=>el.scrollWidth-el.clientWidth<=1),path+' 行情横向溢出');
  }
  return count;
}

async function verifyPanels(page, metrics) {
  const board = desk('leaderboard');
  const companies = desk('companies');
  const fmt = new Intl.NumberFormat('zh-CN',{minimumFractionDigits:1,maximumFractionDigits:2});
  await page.goto(site+'#models',{waitUntil:'domcontentloaded'});
  await page.locator('#models-category tbody tr').first().waitFor();
  assert.equal(await page.locator('.models-tabs [role=tab]').count(),5,'模型五榜入口不全');
  metrics.modelRows = 0;
  metrics.boardAt = board.updatedAt;
  for (const c of board.categories) {
    const tab = page.locator('#models-tab-'+c.id);
    await tab.click();
    await page.waitForFunction(id=>document.getElementById(id)?.getAttribute('aria-selected')==='true',
      'models-tab-'+c.id);
    const rows = await page.locator('#models-category tbody tr').evaluateAll(rs=>rs.map(r=>[
      Number(r.querySelector('td')?.innerText),
      r.querySelector('.models-name a')?.textContent.trim(),r.querySelector('.models-name a')?.href,
      r.querySelector('.models-score')?.innerText.trim()]));
    const top = c.rows.slice(0,5);
    assert.equal(top.length,Math.min(5,c.sourceTotal),c.id+' 模型榜缺行');
    assert.deepEqual(rows,top.map(m=>[m.rank,m.model,m.modelUrl,fmt.format(m.score)]),c.id+' 榜位、分数或来源不匹配');
    metrics.modelRows += rows.length;
  }
  const cards = page.locator('.models-company-card');
  await cards.first().waitFor();
  assert.equal(await cards.count(),15,'公司栏目数不符');
  const clean = s=>s.replace(/\s/gu,'');
  const visible = await cards.evaluateAll(list=>list.map(c=>({
    name:c.querySelector('h3')?.innerText, url:c.querySelector('h3 a')?.href,
    links:[...c.querySelectorAll('.models-company-previews a')].map(a=>[a.innerText,a.getAttribute('href')]),
  })));
  for (const [i,c] of companies.companies.entries()) {
    const row = visible[i];
    assert.equal(clean(row.name),clean(c.name),'公司名称或顺序');
    assert.equal(row.url,c.sourceUrl,c.id+' 公司来源');
    const updates = c.updates.slice(0,2);
    assert.deepEqual(row.links.map(([s])=>clean(s)),updates.map(u=>clean(u.title)),c.id+' 公司动态');
    for (const [j,[,href]] of row.links.entries()) {
      assert.ok(href===updates[j].url || /^#(?:feature|event|story|update)\//.test(href),
        c.id+' 公司动态链接异常 '+href);
    }
  }
  metrics.companies = visible.length;
  metrics.companyAt = companies.updatedAt;
  metrics.companyLinks = visible.reduce((n,c)=>n+c.links.length,0);
  const toggle = page.locator('.models-timeline-trigger').first();
  if (companies.companies.some(c=>c.timeline?.length)) {
    await toggle.click();
    await page.locator('.models-timeline[role=region]').first().waitFor();
  }
}

async function verifySelection(page,metrics) {
  const chart = '.wb-hot-item[data-selected-id]';
  const stream = '.wb-folio-card[data-selected-id]';
  await page.locator(chart).first().waitFor();
  const hotStamp = page.locator('.wb-hot-title-wrap time');
  const feedStamp = page.locator('.wb-news-flow .wb-selected-note time');
  assert.equal(await hotStamp.getAttribute('datetime'),selection.hotCheckedAt ?? selection.checkedAt);
  assert.equal(await feedStamp.getAttribute('datetime'),selection.timelineCheckedAt ?? selection.checkedAt);
  if (!selection.timelineComplete && selection.timelineVerifiedCount > 0) {
    const status = await page.locator('.wb-news-flow .wb-selected-note').innerText();
    assert.ok(status.includes('已核对前 '+selection.timelineVerifiedCount+' 条'),'时间轴核对范围未显示');
  }
  const hot = selection.hotEvents;
  assert.equal(await page.locator(chart).count(),Math.min(5,hot.length));
  if (hot.length>5) await page.locator('.wb-hot-toggle').click();
  const timeline = [...selection.events].sort((a,b)=>
    Math.floor(Date.parse(b.timelineAt)/60000)-Math.floor(Date.parse(a.timelineAt)/60000) ||
    a.feedOrder-b.feedOrder);
  metrics.pending = 0;
  metrics.complete = selection.timelineComplete;
  for (const [selector,rows,isStory] of [[chart,hot,true],[stream,timeline,false]]) {
    const rendered = await page.locator(selector).evaluateAll(elements=>elements.map(el=>({
      id:el.dataset.selectedId, text:el.innerText, heat:el.querySelector('.wb-hot-heat')?.innerText,
      href:(el.matches('a')?el:el.querySelector('a.wb-stretched-link'))?.getAttribute('href'),
    })));
    assert.deepEqual(rendered.map(row=>row.id),rows.map(c=>c.id),'AIHOT 标题卡缺失、重复或错序');
    for (const [i,card] of rows.entries()) {
      const row = rendered[i];
      const clean = s=>s.replace(/\s/gu,'');
      assert.ok(clean(row.text).includes(clean(card.title)),card.id+' 未显示原标题');
      if (isStory) assert.equal(clean(row.heat),card.heat+'热度',card.id+' 热度错误');
      if (!card.hasReaderFile) {
        assert.equal(row.href,card.sourceUrl);
        assert.ok(row.text.includes('详情待补'),card.id+' 缺少直达说明');
        metrics.pending++;
        continue;
      }
      const path = (isStory?'#event/':'#feature/')+card.id;
      assert.equal(row.href,path);
      const key = card.id.slice(isStory?'aihot-'.length:'aihot-item-'.length);
      const packet = desk('selected/'+(isStory?'story/':'items/')+key);
      const title = (packet.storyDetail ?? packet.aihotPage).title;
      const target = selector+'[data-selected-id="'+card.id+'"]'+(isStory?'':' a.wb-stretched-link');
      await visit(page,page.locator(target),path);
      await page.waitForFunction(({path,title})=>location.hash===path &&
        [...document.querySelectorAll('.aihot-reader-root')].some(el=>el.getClientRects().length &&
          el.innerText.replace(/\s/gu,'').includes(title.replace(/\s/gu,''))),{path,title});
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth-innerWidth<=1),path+' 横向溢出');
      metrics[isStory?'hot':'selected']++;
      await back(page,'#home',selector);
      if (isStory && hot.length>5 && await page.locator(chart).count()===5) {
        await page.locator('.wb-hot-toggle').click();
      }
    }
  }
}

async function verifyResearch(page,metrics) {
  const target = [metrics.marketDay,metrics.closeDay,day].filter(Boolean).sort().at(-1);
  const index = desk('research/index');
  const articles = index.includes(target) ? desk('research/'+target).events : [];
  await page.goto(site+'#market/'+target,{waitUntil:'domcontentloaded'});
  const area = page.locator('section[aria-labelledby=market-research-heading]');
  await area.waitFor();
  await page.waitForFunction(()=>!document.querySelector('section[aria-labelledby=market-research-heading]')
    ?.innerText.includes('正在载入'));
  if (articles.length) await area.locator('h3 a').first().waitFor();
  const links = await area.locator('h3 a').evaluateAll(ls=>ls.map(a=>[a.innerText,a.hash]));
  for (const [title,hash] of links) {
    assert.ok(title && hash.startsWith('#story/'+target+'/'),target+' 机构观点入口缺失 '+hash);
  }
  if (!links.length) assert.match(await area.innerText(),/本期没有可核对/,'机构观点空态异常');
  metrics.research = links.length;
  metrics.researchDay = target;
  metrics.researchArchived = articles.length;
  await page.goto(site+'#saved',{waitUntil:'domcontentloaded'});
  await page.getByRole('heading',{name:'我的收藏'}).first().waitFor();
  metrics.saved = true;
}

async function checkScreen(browser, mobile) {
  const context = await browser.newContext({
    viewport:mobile ? {width:390,height:844} : {width:1366,height:900},
    isMobile:mobile, hasTouch:mobile, locale:'zh-CN', timezoneId:'Asia/Shanghai', reducedMotion:'reduce',
  });
  const page = await context.newPage();
  page.setDefaultTimeout(12000);
  page.setDefaultNavigationTimeout(25000);
  const metrics = {day,view:mobile?'手机':'桌面',daily:0,hot:0,selected:0,progress:0,updates:0,brokers:0,images:0};
  const failures = new Set();
  page.on('response', response=>{
    if (response.status()>=400 && response.url().startsWith(site)) {
      failures.add(response.status()+' '+new URL(response.url()).pathname);
    }
  });
  let step = '版本';
  async function readLink(selector, path, copy, type, origin) {
    step = type+' '+path;
    const link = page.locator(selector+'[href="'+path+'"]').first();
    await visit(page,link,path);
    metrics.images += await inspectReader(page,path,copy);
    metrics[type]++;
    if (type==='hot') {
      const event = desk('events/'+path.slice('#event/'.length));
      const reports = new Set((event.storyDetail?.developments ?? []).map(d=>d.representative?.id));
      const ids = new Set(event.reports.filter(report=>reports.has(report.id) &&
        report.fullTextStatus==='complete' && report.articleId!==event.primaryArticleId).map(r=>r.articleId));
      const expand = page.locator('.wb-dev-toggle-btn[aria-expanded="false"]');
      for (const id of ids) {
        if (await expand.count()) await expand.click();
        await readLink(':is(.aihot-dev-list a, a.reading-para-source-link)','#feature/'+id,article(id),'progress',path);
      }
    }
    await back(page,origin,selector);
  }
  try {
    await verifyVersion(page);
    step = '阅读期间有新刊上线';
    await verifyIssueArrival(page);
    step = '往期返回最新正刊';
    const paths = edition.frontPageIds.map(id=>'#story/'+day+'/'+id);
    await verifyLatestEntry(page,paths);
    const paper = '#edition/'+day;
    step = paper;
    await page.goto(site+paper,{waitUntil:'domcontentloaded'});
    const story = 'main a.wb-stretched-link';
    await page.locator(story).first().waitFor();
    assert.deepEqual(await allHrefs(page.locator(story)),paths,'头版顺序或全文链接错误');
    const contents = page.locator('button[aria-controls="edition-contents"]');
    await contents.click();
    assert.deepEqual(await allHrefs(page.locator('#edition-contents a')),paths,'速读与正刊顺序不一致');
    await contents.click();
    const illustrated = edition.events.filter(e=>e.media && edition.frontPageIds.includes(e.id));
    metrics.coverGap = Math.max(0,3-new Set(illustrated.map(e=>e.media.src)).size);
    if (!illustrated.some(e=>e.id===edition.frontPageIds[0])) {
      const lead = page.locator('main [aria-label="当期头条"]');
      assert.equal(await lead.locator('a.wb-stretched-link').getAttribute('href'),paths[0],'头条顺序错误');
      assert.equal(await lead.locator('figure, img').count(),0,'无图头条出现额外配图');
    }
    for (const row of illustrated) {
      const image = page.locator('main .wb-stretched-card').filter({
        has:page.locator('a[href="#story/'+day+'/'+row.id+'"]'),
      }).locator('figure img').first();
      await image.scrollIntoViewIfNeeded();
      await image.evaluate(img=>img.decode());
      assert.ok(await image.isVisible(),row.id+' 题图不可见');
    }
    for (const id of edition.frontPageIds) {
      const path = '#story/'+day+'/'+id;
      await readLink(story,path,reader(day,id),'daily',paper);
    }
    step = '精选十榜';
    await page.goto(site+'#home',{waitUntil:'domcontentloaded'});
    const timeline = '.wb-news-flow a.wb-stretched-link';
    if (selection) {
      step = 'AIHOT 榜单、时间轴与两类站内详情';
      await verifySelection(page,metrics);
    } else {
      const toggle = page.locator('.wb-hot-toggle');
      const hot = page.locator('.wb-hot-item');
      await toggle.waitFor();
      assert.equal(await hot.count(),5,'热点应先展示五条');
      await toggle.click();
      assert.deepEqual(await allHrefs(hot),sync.ranked.map(id=>'#event/'+id),'十榜次序和主稿入口');
      assert.deepEqual(await hot.evaluateAll(links=>links.map(el=>el.querySelector('.wb-hot-heat')?.innerText ?? '')),
        cards.hotEvents.map(x=>typeof x.heat==='number'?x.heat+' 热度':''),'热度与快照不符');
      await toggle.click();
      assert.equal(await hot.count(),5,'热榜无法收起');
      await toggle.click();
      for (const id of sync.ranked) {
        await readLink('.wb-hot-item','#event/'+id,article(sync.primary[id]),'hot','#home');
        assert.equal(await hot.count(),10,'从热点返回后榜单丢失');
      }
      step = '精选时间轴';
      const sourceIndex = desk('selected-index');
      if (sourceIndex) {
        const expectedRows = sourceIndex.items.flatMap(row=>{
          const card = index.get('aihot-item-'+row.id);
          if (card?.readerWithdrawn) return [];
          const local = row.localVersion && card?.readerSourceVersion===row.localVersion &&
            card.hasReaderFile && card.fullTextStatus==='complete' && card.format==='article' &&
            card.origin==='aihot' && card.sourceUrl==='https://aihot.news/items/'+row.id;
          const href = local ? '#feature/'+card.id : row.title ? 'https://aihot.news/items/'+row.id : null;
          return [[row.id,row.timelineAt,href,local ? card.title : row.title || row.label || '']];
        });
        if (!expectedRows.some(row=>row[3])) expectedRows.length = 0;
        const rows = page.locator('[data-selected-id]');
        const drawer = page.locator('.wb-selected-index');
        if (expectedRows.length) {
          await drawer.waitFor();
          assert.equal(await drawer.evaluate(el=>el.open),false,'来源索引不应默认覆盖新闻卡');
          assert.equal(await rows.first().isVisible(),false,'来源时间行出现在主时间轴');
          assert.equal(await rows.locator('article').count(),0,'来源索引重复渲染新闻卡');
          const main = page.locator('.wb-day-section article a.wb-stretched-link');
          const hrefs = await allHrefs(main);
          assert.equal(new Set(hrefs).size,hrefs.length,'主时间轴出现重复新闻');
          const first = main.first();
          await first.waitFor();
          assert.ok(await first.locator('xpath=ancestor::article').locator('.wb-folio-bookmark').isVisible(),
            '主时间轴缺少收藏入口');
          await drawer.locator('summary').click();
          await rows.first().waitFor();
        }
        const actual = await rows.evaluateAll(items=>items.map(row=>[
          row.dataset.selectedId,row.querySelector('time')?.dateTime,row.querySelector('a')?.getAttribute('href') || null,
          row.querySelector('h3')?.innerText || '',
          Boolean(row.querySelector('article, .wb-folio-card, a, button')), row.getBoundingClientRect().height,
        ]));
        assert.equal(actual.length,expectedRows.length,'AIHOT 来源索引计数不符');
        const times = [];
        expectedRows.forEach(([id,at,href,title],i)=>{
          assert.deepEqual(actual[i].slice(0,3),[id,at,href],'AIHOT 来源索引顺序、时间或入口不符');
          assert.ok(title ? actual[i][3].startsWith(title) : !actual[i][3],'AIHOT 标题或占位不符');
          if (!href) {
            const [hasCardOrAction,height] = actual[i].slice(4);
            assert.ok(!hasCardOrAction,id+' 无正文条目出现卡片或交互入口');
            assert.ok(height>0 && height<=(title ? 120 : 56),id+' 精选行高度异常 '+height);
            if (!title) times.push(i);
          }
        });
        for (const i of new Set([times[0], times[Math.floor(times.length/2)], times.at(-1)])) {
          if (i === undefined) continue;
          const row = rows.nth(i);
          await row.evaluate(el=>el.scrollIntoView({block:'center',behavior:'instant'}));
          assert.ok(await row.evaluate(el=>{
            const box = el.getBoundingClientRect();
            const hit = document.elementFromPoint(box.left+box.width/2,box.top+box.height/2);
            return el.contains(hit) && box.top>=0 && box.bottom<=innerHeight && el.innerText.includes('仅显示收录时间');
          }), '精选收录时间行不可见 '+expectedRows[i][0]);
        }
        const path = expectedRows.find(([, ,href])=>href?.startsWith('#feature/'))?.[2];
        metrics.sourceReaders = 0;
        if (path) await readLink('[data-selected-id] a',path,article(path.slice('#feature/'.length)),'sourceReaders','#home');
        if (expectedRows.length && await drawer.evaluate(el=>el.open)) await drawer.locator('summary').click();
        metrics.sourceCards = expectedRows.length;
      }
      const selected = sync.selected.map(id=>index.get(id)).sort((a,b)=>{
        const diff = Math.floor(Date.parse(b.timelineAt)/60000)-Math.floor(Date.parse(a.timelineAt)/60000);
        return diff || a.feedOrder-b.feedOrder || Date.parse(b.timelineAt)-Date.parse(a.timelineAt);
      });
      const entries = selected.map(card=>'#feature/'+card.id);
      const rowPaths = await allHrefs(page.locator(timeline));
      assert.deepEqual(rowPaths.filter(h=>entries.includes(h)),entries,'精选时间轴漏稿、重复或时间错序');
      for (const card of selected) {
        await readLink(timeline,'#feature/'+card.id,article(card.id),'selected','#home');
      }
    }
    const updates = cards.events.filter(x=>x.intraday && x.hasReaderFile && x.canonical?.kind==='update');
    const updateDay = updates.map(x=>x.canonical.date).sort().at(-1);
    for (const card of updates.filter(x=>x.canonical.date===updateDay)) {
      const {id,date} = card.canonical;
      metrics.updateDay = date;
      await readLink(timeline,'#update/'+date+'/'+id,reader(date,id),'updates','#home');
    }
    if (brokerDates.length) {
      const archive = desk('brokers/'+brokerDates[0].slice(0,-5));
      metrics.marketDay = archive.date;
      const market = '#market/'+archive.date;
      step = market;
      const details = archive.brokers.filter(row=>row.status==='verified');
      if (details.length) await page.goto(site+market,{waitUntil:'domcontentloaded'});
      for (const row of details) {
        const path = '#broker/'+archive.date+'/'+(row.slug || slug[row.name]);
        step = path;
        const selector = 'main a[href="'+path+'"]';
        await visit(page,page.locator(selector).first(),path);
        await page.waitForFunction(b=>document.body.innerText.includes(b.name) &&
          document.body.innerText.includes(b.judgment) && document.body.innerText.includes(b.reason) &&
          [...document.links].some(a=>a.href===new URL(b.sourceUrl).href),row);
        if (row.fullTextVerified) {
          const body = (await page.locator('main').innerText()).replace(/\s/g,'');
          for (const paragraph of row.paragraphs) {
            assert.ok(body.includes(paragraph.replace(/\s/g,'')),path+' 缺少晨会原文段落');
          }
        }
        metrics.brokers++;
        await back(page,market,selector);
      }
    }
    if (closeFile) {
      metrics.closeDay = closeFile.slice(0,-5);
      step = '两地收盘 '+metrics.closeDay;
      metrics.indices = await verifyCloses(page,desk('markets/'+metrics.closeDay));
    }
    step = '机构观点与收藏入口';
    await verifyResearch(page,metrics);
    step = '模型五榜与公司动态';
    await verifyPanels(page,metrics);
    step = '复核发布版本';
    await verifyVersion(page);
    console.log('实页核对',JSON.stringify(metrics));
    return metrics;
  } catch (error) {
    const diagnostic = [...failures].slice(-4).join(', ');
    throw new Error(metrics.view+' '+step+' · '+error.message+' '+diagnostic,{cause:error});
  } finally {
    await context.close();
  }
}

const browser = await chromium.launch({channel:'chrome', chromiumSandbox:true});
try {
  const views = [await checkScreen(browser,true)];
  if (!values.mobile) views.push(await checkScreen(browser,false));
  if (expected && process.env.GITHUB_STEP_SUMMARY) {
    appendFileSync(process.env.GITHUB_STEP_SUMMARY,
      '### 公网实页通过 · '+expected.slice(0,12)+'\n\n'+views.map(v=>
        '- '+v.view+' · '+v.day+' 晨报 '+v.daily+'，待补题图 '+v.coverGap+'，热点 '+v.hot+'，独立进展 '+v.progress+
        '，精选时间轴 '+v.selected+(selection?'，待补 '+v.pending+'，分页'+(v.complete?'完整':'未闭合'):'')+'，盘中 '+v.updates+(v.updateDay?'（'+v.updateDay+'）':'')+
        '，券商 '+v.brokers+(v.marketDay?'（'+v.marketDay+'）':'')+
        (v.closeDay?'，收盘指数 '+v.indices+'（'+v.closeDay+' 刊）':'')+
        '，机构观点 '+v.research+'，模型五榜 '+v.modelRows+' 行（'+v.boardAt+'），公司 '+v.companies+
        ' 家（'+v.companyAt+'），收藏入口已核'+
        '，原图解码 '+v.images+' 次（同图跨入口分别核对）').join('\n')+'\n');
  }
} finally {
  await browser.close();
}
