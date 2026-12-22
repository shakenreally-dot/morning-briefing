// Public, grouped AIHOT timeline only. Run after selected_sync.py creates the preview.
import { existsSync, readFileSync, renameSync, writeFileSync } from 'node:fs';
import { delimiter, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright-core';

const home = 'https://aihot.news/';
const logs = fileURLToPath(new URL('../logs/', import.meta.url));
const output = join(logs, 'selected-visible.json');
const clean = s => (s || '').replace(/\s+/gu, ' ').trim();

// Self-contained so an existing public browser can also evaluate this function.
// Return false while a scroll is pending. A stationary page is never proof of completion.
export function readVisibleTimeline(previousCount = 0) {
  const visible = el => !!el?.getClientRects().length &&
    el.checkVisibility({ opacityProperty: true, visibilityProperty: true }) &&
    !el.closest('[aria-hidden="true"],[hidden]');
  const text = el => visible(el) ? el.innerText.trim() : '';
  const cards = [...document.querySelectorAll('article[data-item-id]')].filter(visible);
  const lines = document.body.innerText.split('\n').map(s => s.trim());
  const blocked = lines.some(s => /^(访问受限|访问被拒绝|请求过于频繁|请稍后再试|请先登录后继续|请完成人机验证|Access denied|Too many requests|Verify you are human|Just a moment\.\.\.)/i.test(s));
  const failed = lines.some(s => /^(加载失败|加载更多失败|网络错误|请求失败|重新加载|点击重试|重试|Failed to load|Something went wrong)/i.test(s));
  if (blocked || failed) return { blocked, failed: true };
  // Only a status after the last group can signal the end, never an article's text.
  const last = cards.at(-1);
  const footer = last?.closest('section') || last;
  let endReached = false;
  for (let el = footer?.nextElementSibling; el; el = el.nextElementSibling) {
    if (/^(没有更多(内容|数据|消息|资讯)?了?|已全部加载|已加载全部(内容)?|已经到底了|已到底|No more (items|results))[。.!！~～]?$/i.test(text(el))) {
      endReached = true;
      break;
    }
  }
  if (!endReached && cards.length <= previousCount) return false;
  const events = cards.map(card => {
    const key = card.dataset.itemId;
    const link = card.querySelector(':scope > h3 a[href^="/items/"]');
    // Short posts link their summary directly. They have no displayed headline.
    const post = card.querySelector(':scope > p > a[href^="/items/"]');
    const header = card.querySelector(':scope > header');
    const source = header?.querySelector('span');
    const sourceName = text(source?.querySelector('span') || source);
    const time = header?.querySelector('time[datetime]');
    const desktopTime = card.parentElement.querySelector(':scope > time[datetime]');
    const timelineAt = visible(time) ? time.dateTime : visible(desktopTime) && desktopTime.dateTime;
    const title = text(link);
    const summary = text(card.querySelector(':scope > p'));
    const reason = [...card.querySelectorAll('p')].map(text)
      .find(s => /^推荐理由[：:]/.test(s))?.replace(/^推荐理由[：:]\s*/, '') || '';
    if (!/^[\w-]{1,80}$/.test(key) || (link || post)?.getAttribute('href') !== '/items/' + key ||
        !(link ? title : text(post)) || !sourceName || !timelineAt || !Number.isFinite(Date.parse(timelineAt))) {
      throw new Error('无法核对精选卡片的来源、链接、时间或正文');
    }
    return { id: 'aihot-item-' + key, timelineAt, title, sourceName, summary, reason };
  });
  return { events, endReached };
}

export function matchesPrefix(events, prefix) {
  return events.length >= prefix.length && prefix.every((ref, i) => {
    const row = events[i];
    return row.id === ref.id && Date.parse(row.timelineAt) === Date.parse(ref.timelineAt) &&
      (row.title ? clean(row.title) === clean(ref.title) :
        !!row.summary && clean(row.summary) === clean(ref.summary) &&
        clean(row.sourceName) === clean(ref.sourceName));
  });
}

function executable() {
  const paths = ['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Chromium.app/Contents/MacOS/Chromium'];
  for (const dir of process.env.PATH.split(delimiter)) {
    for (const name of ['google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser']) {
      paths.push(join(dir, name));
    }
  }
  paths.push(chromium.executablePath());
  const path = paths.find(file => existsSync(file));
  if (!path) throw new Error('未找到已安装的 Chrome 或 Chromium');
  return path;
}

export async function collectVisible(page, manifest, result) {
  const prefix = manifest.events.slice(0, Math.min(20, manifest.timelineVerifiedCount ?? manifest.events.length));
  const cutoff = Date.parse(manifest.checkedAt) - 7 * 86400000;
  if (!prefix.length || !Number.isFinite(cutoff)) throw new Error('预览首屏或时间不完整');

  let stop;
  const failure = new Promise((_, reject) => { stop = reject; });
  const relevant = req => new URL(req.url()).origin === new URL(home).origin &&
    ['document', 'script', 'fetch', 'xhr'].includes(req.resourceType());
  const onResponse = res => {
    if (!relevant(res.request())) return;
    const status = res.status();
    if ([401, 403, 406, 429, 451, 503].includes(status) || res.headers()['retry-after']) result.blocked = true;
    if (result.blocked || status >= 400) stop(new Error('页面请求失败 HTTP ' + status));
  };
  const onFailure = req => { if (relevant(req)) stop(new Error('页面请求失败')); };
  page.on('response', onResponse);
  page.on('requestfailed', onFailure);
  try {
    await Promise.race([failure, page.goto(home, { timeout: 30000 })]);
    for (let n = 0; n < 100; n++) {
      if (page.url() !== home) {
        result.blocked = true;
        throw new Error('精选首页发生跳转');
      }
      if (n) await Promise.race([failure, page.keyboard.press('End')]);
      const handle = await Promise.race([failure, page.waitForFunction(readVisibleTimeline,
        result.events.length, { timeout: 30000, polling: 300 })]);
      const data = await Promise.race([failure, handle.jsonValue()]);
      await Promise.race([failure, handle.dispose()]);
      if (data.failed || result.blocked) {
        result.blocked ||= data.blocked;
        throw new Error('页面提示拒绝访问或加载失败');
      }
      const { events } = data;
      if (!matchesPrefix(events, result.events.length ? result.events : prefix) ||
          new Set(events.map(row => row.id)).size !== events.length) {
        throw new Error('精选卡片重复或与前缀不符');
      }
      const boundary = events.findIndex(row => Date.parse(row.timelineAt) < cutoff);
      result.events = boundary < 0 ? events : events.slice(0, boundary + 1);
      result.endReached = boundary >= 0 || data.endReached;
      if (result.endReached) return;
    }
    throw new Error('达到滚动上限，未核实完整七天');
  } finally {
    page.off('response', onResponse);
    page.off('requestfailed', onFailure);
  }
}

async function main() {
  const { manifest } = JSON.parse(readFileSync(join(logs, 'selected-preview.json'), 'utf8'));
  const old = existsSync(output) && JSON.parse(readFileSync(output, 'utf8'));
  if (old?.blocked && old.previewAt === manifest.checkedAt) throw new Error('本次预览已被拒绝，停止访问');
  let result = { sourceUrl: home, checkedAt: new Date().toISOString(), previewAt: manifest.checkedAt,
    events: [], endReached: false, blocked: false };
  let browser;
  try {
    browser = await chromium.launch({ executablePath: executable(), chromiumSandbox: true });
    // Narrow layout displays the timestamp inside the header, including for short posts.
    const page = await browser.newPage({ viewport: { width: 800, height: 900 } });
    await collectVisible(page, manifest, result);
  } catch (error) {
    console.error(error.message);
    // A carried tail from a previous batch is not evidence of this batch's coverage.
    const verified = manifest.timelineVerifiedCount ?? manifest.events.length;
    process.exitCode = !result.blocked && result.events.length > verified ? 2 : 1;
  } finally {
    await browser?.close();
  }
  if (old && old.previewAt === manifest.checkedAt && !old.blocked && old.sourceUrl === home && old.events.length > result.events.length &&
      matchesPrefix(old.events, manifest.events.slice(0, 20))) {
    result = { ...old, blocked: result.blocked };
  }
  const tmp = output + '.' + process.pid;
  writeFileSync(tmp, JSON.stringify(result), { mode: 0o600, flag: 'wx' });
  renameSync(tmp, output);
  console.log(JSON.stringify({ ...result, events: result.events.length }));
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  await main();
}
