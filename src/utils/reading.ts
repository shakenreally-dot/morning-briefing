import type {
  BrokerBriefsData,
  EditionUpdates,
  EvidenceTimelineEntry,
  IssueData,
  IssueMeta,
  MarketKey,
  MarketSessionNews,
  MarketSnapshot,
  ReadingArticle,
  ReadingEditionData,
  ResearchSnapshotData,
  Story,
  StoryMedia,
  StorySource,
  WorkbenchCanonicalRef,
  WorkbenchEventDetail,
  WorkbenchEventIndex,
  WorkbenchEventReport,
  WorkbenchFeatureEvent,
  WorkbenchFeaturesData,
  WorkbenchSource,
  WorkbenchTimelineItem,
  WorkbenchTimelineMedia,
} from '../types/news';
import { extractBeijingDay, formatBeijingClock, formatFlexibleTime } from './edition';
import { normalizeCompareText } from './prose';

export interface ReadingRoute {
  kind:
    | 'home'
    | 'event'
    | 'feature'
    | 'edition'
    | 'story'
    | 'update'
    | 'saved'
    | 'archive'
    | 'models'
    | 'market'
    | 'market-news'
    | 'broker';
  edition?: string;
  id?: string;
  marketKey?: MarketKey;
  newsIndex?: number;
}

export interface EditionBundle {
  issue: IssueData;
  raw: IssueData;
}

const validId = /^[A-Za-z0-9_-]{1,100}$/;
const validFeatureId = /^(?!\.{1,2}$)[A-Za-z0-9_.:-]{1,140}$/;
const validBrokerId = /^(?!\.\.$)[\p{L}\p{N}_.:-]{1,80}$/u;

const BROKER_SLUGS: Record<string, string> = {
  中信证券: 'citic',
  中金公司: 'cicc',
  中信建投: 'csc',
  华泰证券: 'htsc',
  国泰海通: 'gtht',
};

export function brokerSlug(name: string, explicitSlug?: string): string {
  const custom = explicitSlug?.trim().toLowerCase();
  if (custom && /^[a-z0-9_-]{1,64}$/.test(custom)) return custom;
  return BROKER_SLUGS[name.trim()] ?? name.trim();
}

export function brokerHref(edition: string, nameOrSlug: string): string {
  return '#broker/' + encodeURIComponent(edition) + '/' + encodeURIComponent(brokerSlug(nameOrSlug));
}

export function isAihotFeature(event: WorkbenchFeatureEvent): boolean {
  return (
    event.origin?.toLowerCase() === 'aihot' ||
    event.attribution?.name?.toUpperCase() === 'AIHOT' ||
    event.id.startsWith('aihot-')
  );
}

/**
 * Return all distinct features across events[] and optional hotEvents[] (deduplicated by id).
 * Preserves events[] first, then appends any hotEvents[] entries not already present.
 */
export function collectAllWorkbenchFeatures(
  data: WorkbenchFeaturesData | null | undefined,
  options?: { aihotOnly?: boolean },
): WorkbenchFeatureEvent[] {
  if (!data) return [];
  const aihotOnly = options?.aihotOnly ?? false;
  const byId = new Map<string, WorkbenchFeatureEvent>();
  for (const ev of data.events ?? []) {
    if (aihotOnly && !isAihotFeature(ev)) continue;
    byId.set(ev.id, ev);
  }
  for (const ev of data.hotEvents ?? []) {
    if (!ev?.id) continue;
    const normalized: WorkbenchFeatureEvent = ev.origin ? ev : { ...ev, origin: 'aihot' };
    if (aihotOnly && !isAihotFeature(normalized)) continue;
    const existing = byId.get(normalized.id);
    if (!existing) {
      byId.set(normalized.id, normalized);
    } else if (existing.hotRank === undefined && normalized.hotRank !== undefined) {
      byId.set(normalized.id, {
        ...existing,
        hotRank: normalized.hotRank,
        heat: existing.heat ?? normalized.heat,
      });
    }
  }
  return [...byId.values()];
}

export function readRoute(): ReadingRoute {
  const rawHash = window.location.hash.replace(/^#/, '').replace(/^\/+/, '').replace(/\/+$/, '');
  const query = new URLSearchParams(window.location.search);

  try {
    if (rawHash) {
      const segments = rawHash.split('/').map((part) => decodeURIComponent(part));
      const [kind, first, second] = segments;

      if ((kind === 'home' || kind === 'features' || kind === 'featured') && !first) {
        return { kind: 'home' };
      }

      if (kind === 'event' && first && validFeatureId.test(first) && !second) {
        return { kind: 'event', id: first };
      }

      if ((kind === 'feature' || kind === 'featured') && first && validFeatureId.test(first) && !second) {
        return { kind: 'feature', id: first };
      }

      if (kind === 'saved' && !first) {
        return { kind: 'saved' };
      }

      if (kind === 'archive' && !first) {
        return { kind: 'archive' };
      }

      if (kind === 'models' && segments.length === 1) return { kind: 'models' };

      if (kind === 'market' && !second && (!first || validId.test(first))) {
        return { kind: 'market', edition: first };
      }

      if (
        kind === 'market-news' &&
        first &&
        validId.test(first) &&
        (second === 'cn' || second === 'hk' || second === 'us') &&
        segments[3] !== undefined &&
        /^\d{1,3}$/.test(segments[3]) &&
        segments.length === 4
      ) {
        if (second === 'us') return { kind: 'market', edition: first };
        return {
          kind: 'market-news',
          edition: first,
          marketKey: second,
          newsIndex: Number(segments[3]),
          id: `${second}-${segments[3]}`,
        };
      }

      if (kind === 'broker' && first && validId.test(first) && second && validBrokerId.test(second)) {
        return { kind: 'broker', edition: first, id: second };
      }

      if ((kind === 'story' || kind === 'update') && first && validId.test(first)) {
        if (second && validId.test(second)) return { kind, edition: first, id: second };
        if (kind === 'story' && !second) return { kind, id: first };
      }

      if ((kind === 'issue' || kind === 'edition' || kind === 'briefing') && !second) {
        if (first && validId.test(first)) return { kind: 'edition', edition: first };
        if (!first) return { kind: 'edition' };
      }

      const legacyHashId = /^(?:story[-=]|event[-=])([A-Za-z0-9_-]+)$/.exec(rawHash)?.[1];
      if (legacyHashId && validId.test(legacyHashId)) {
        const legacyIssue = query.get('issue') ?? '';
        return {
          kind: 'story',
          id: legacyHashId,
          edition: validId.test(legacyIssue) ? legacyIssue : undefined,
        };
      }
    }

    const legacyStory = query.get('story') ?? '';
    const legacyIssue = query.get('issue') ?? '';
    if (legacyStory && validId.test(legacyStory)) {
      return {
        kind: 'story',
        id: legacyStory,
        edition: validId.test(legacyIssue) ? legacyIssue : undefined,
      };
    }
    if (legacyIssue && validId.test(legacyIssue)) {
      return { kind: 'edition', edition: legacyIssue };
    }
  } catch {
    // Invalid percent-encoding safely falls back to Workbench Home.
  }

  return { kind: 'home' };
}

export function homeHref(): string {
  return '#';
}

export function featureHref(id: string): string {
  return '#feature/' + encodeURIComponent(id);
}

export function eventHref(id: string): string {
  return '#event/' + encodeURIComponent(id);
}

export function resolveFeatureEventId(
  eventIndex: WorkbenchEventIndex | null | undefined,
  event: Pick<WorkbenchFeatureEvent, 'id' | 'aliases' | 'canonical' | 'format' | 'hotRank'>,
): string | undefined {
  // Each published top-ten topic has its own tested event file, even when
  // the separate index for cross-links has not finished loading yet.
  if (event.format === 'event' && Number.isInteger(event.hotRank) &&
      (event.hotRank ?? 0) > 0 && (event.hotRank ?? 0) <= 10 &&
      /^aihot-[a-zA-Z0-9_-]+$/.test(event.id) && isValidFeatureId(event.id)) return event.id;
  if (!eventIndex) return undefined;
  const featureMap = eventIndex.features;
  if (featureMap) {
    const keys = [event.id, ...(event.aliases ?? [])];
    for (const key of keys) {
      const mapped = featureMap[key];
      if (typeof mapped === 'string' && validFeatureId.test(mapped)) return mapped;
    }
  }
  const ref = event.canonical;
  if (ref && /^\d{4}-\d{2}-\d{2}$/.test(ref.date) && validId.test(ref.id)) {
    const mapped = eventIndex.issues?.[ref.date]?.[ref.id];
    if (typeof mapped === 'string' && validFeatureId.test(mapped)) return mapped;
  }
  return undefined;
}

export function isExplicitFeatureTopic(
  event: Pick<
    WorkbenchFeatureEvent,
    'id' | 'format' | 'aihotPage' | 'storyDetail' | 'timeline' | 'evidenceTimeline'
  >,
): boolean {
  if (event.format === 'article' || event.aihotPage) return false;
  if (
    event.id.startsWith('briefing-article-') ||
    event.id.startsWith('aihot-item-') ||
    isCompanyLinkedFeatureId(event.id)
  ) {
    return false;
  }
  if (event.format === 'event' || event.storyDetail) return true;
  return (event.timeline?.length ?? 0) > 1 || (event.evidenceTimeline?.length ?? 0) > 1;
}

export function resolveExplicitTopicEventId(
  eventIndex: WorkbenchEventIndex | null | undefined,
  event: Pick<
    WorkbenchFeatureEvent,
    'id' | 'aliases' | 'canonical' | 'format' | 'aihotPage' | 'storyDetail' | 'timeline' | 'evidenceTimeline'
  >,
): string | undefined {
  if (!isExplicitFeatureTopic(event)) return undefined;
  return resolveFeatureEventId(eventIndex, event);
}

export function resolveHistoricalTopicEventId(
  eventIndex: WorkbenchEventIndex | null | undefined,
  featureId: string | undefined,
): string | undefined {
  if (!eventIndex?.features || !featureId) return undefined;
  if (
    featureId.startsWith('briefing-article-') ||
    featureId.startsWith('aihot-item-') ||
    isCompanyLinkedFeatureId(featureId)
  ) {
    return undefined;
  }
  if (!historicalFeaturedStoryId(featureId)) return undefined;
  const mapped = eventIndex.features[featureId];
  return typeof mapped === 'string' && validFeatureId.test(mapped) ? mapped : undefined;
}

export function resolveStoryEventId(
  eventIndex: WorkbenchEventIndex | null | undefined,
  issueDate: string | undefined,
  story: Pick<Story, 'id' | 'aliases' | 'eventId'>,
  editionId?: string,
): string | undefined {
  if (!eventIndex) return undefined;
  const dateKey =
    (issueDate && /^\d{4}-\d{2}-\d{2}$/.test(issueDate) ? issueDate : undefined) ??
    (editionId ? extractIssueCalendarDate(editionId) || undefined : undefined);
  const issueMap = dateKey ? eventIndex.issues?.[dateKey] : undefined;
  const keys = [story.id, ...(story.aliases ?? []), ...(story.eventId ? [story.eventId] : [])];
  if (issueMap) {
    for (const key of keys) {
      const mapped = issueMap[key];
      if (typeof mapped === 'string' && validFeatureId.test(mapped)) return mapped;
    }
  }
  const featureMap = eventIndex.features;
  if (featureMap) {
    for (const key of keys) {
      const candidates = [key, `briefing-article-${key}`, `briefing-${key}`];
      for (const candidate of candidates) {
        const mapped = featureMap[candidate];
        if (typeof mapped === 'string' && validFeatureId.test(mapped)) return mapped;
      }
    }
  }
  return undefined;
}

export function featuredEntryHref(
  event: WorkbenchFeatureEvent,
  eventIndex?: WorkbenchEventIndex | null,
): string {
  if (event.format === 'article' && event.fullTextStatus === 'complete' && event.hasReaderFile) {
    return featuredReadingHref(event);
  }
  const eventId = resolveFeatureEventId(eventIndex, event);
  return eventId ? eventHref(eventId) : featuredReadingHref(event);
}

export function briefingStoryEntryHref(
  editionId: string,
  issueDate: string | undefined,
  story: Pick<Story, 'id' | 'aliases' | 'eventId' | 'useEditionReader'>,
  eventIndex?: WorkbenchEventIndex | null,
  update = false,
): string {
  if (story.useEditionReader) return storyHref(editionId, story, update);
  const eventId = resolveStoryEventId(eventIndex, issueDate, story, editionId);
  return eventId ? eventHref(eventId) : storyHref(editionId, story, update);
}

export function featuredReadingHref(event: WorkbenchFeatureEvent): string {
  const ref = event.canonical;
  return event.origin === 'briefing' && event.format === 'article' && ref &&
    /^\d{4}-\d{2}-\d{2}$/.test(ref.date) && validId.test(ref.id)
    ? storyHref(ref.date, ref, ref.kind === 'update')
    : featureHref(event.id);
}

export function aihotFeaturedOriginal(id?: string): string | undefined {
  const article = /^(?:aihot|company)-item-([A-Za-z0-9_-]{1,80})$/.exec(id ?? '');
  if (article) return `https://aihot.news/items/${article[1]}`;
  const event = /^aihot-([0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})$/i.exec(id ?? '');
  return event ? `https://aihot.news/story/${event[1]}` : undefined;
}

export function isCompanyLinkedFeatureId(id?: string): boolean {
  return /^company-item-[A-Za-z0-9_-]{1,100}$/.test(id ?? '');
}

export function historicalFeaturedStoryId(id?: string): string | undefined {
  return /^briefing-(?:article-)?([A-Za-z0-9_-]{1,100})$/.exec(id ?? '')?.[1];
}

export function modelsHref(): string {
  return '#models';
}

export function marketHref(edition?: string): string {
  return edition ? '#market/' + encodeURIComponent(edition) : '#market';
}

export function marketNewsHref(edition: string, marketKey: MarketKey, index: number): string {
  return `#market-news/${encodeURIComponent(edition)}/${marketKey}/${index}`;
}

export function hasReadableMarketNews(item: MarketSessionNews | null | undefined): boolean {
  if (!item) return false;
  const title = item.title?.trim() ?? '';
  const summary = item.summary?.trim() ?? '';
  const sourceUrl = safeLink(item.sourceUrl);
  if (!title || summary.length < 8 || !sourceUrl) return false;
  return normalizeCompareText(summary) !== normalizeCompareText(title);
}

export function savedHref(): string {
  return '#saved';
}

export function archiveHref(): string {
  return '#archive';
}

export function editionHref(edition?: string): string {
  return edition ? '#edition/' + encodeURIComponent(edition) : '#edition';
}

export function storyHref(edition: string, story: Pick<Story, 'id'>, update = false): string {
  return (update ? '#update/' : '#story/') + encodeURIComponent(edition) + '/' + encodeURIComponent(story.id);
}

export function findMorningRedirect(updates: EditionUpdates | null, id: string) {
  const target = updates?.redirects?.[id];
  if (
    typeof target?.id !== 'string' ||
    typeof target.date !== 'string' ||
    !validId.test(target.id) ||
    !/^\d{4}-\d{2}-\d{2}$/.test(target.date)
  ) {
    return undefined;
  }
  return updates?.events.some((story) => story.id === id) ? undefined : target;
}

export function hasStoryMark(values: Set<string>, story: Story): boolean {
  return values.has(story.id) || (story.aliases?.some((alias) => values.has(alias)) ?? false);
}

export function mapStoryMark(values: Set<string>, story: Story, marked: boolean): Set<string> {
  const next = new Set(values);
  if (marked) next.add(story.id);
  else [story.id, ...(story.aliases ?? [])].forEach((id) => next.delete(id));
  return next;
}

export function hasFeatureMark(values: Set<string>, event: WorkbenchFeatureEvent): boolean {
  return values.has(event.id) || (event.aliases?.some((alias) => values.has(alias)) ?? false);
}

export function mapFeatureMark(
  values: Set<string>,
  event: WorkbenchFeatureEvent,
  marked: boolean,
): Set<string> {
  const next = new Set(values);
  if (marked) next.add(event.id);
  else [event.id, ...(event.aliases ?? [])].forEach((id) => next.delete(id));
  return next;
}

export function findStory(events: Story[], key: string): Story | undefined {
  return (
    events.find((story) => story.id === key || story.aliases?.includes(key)) ??
    events.find((story) => story.eventId === key)
  );
}

export function findFeatureEvent(
  events: WorkbenchFeatureEvent[],
  key: string,
): WorkbenchFeatureEvent | undefined {
  return events.find((ev) => ev.id === key || ev.aliases?.includes(key));
}

function isSpecificArticleUrl(rawUrl: string): boolean {
  try {
    const u = new URL(rawUrl);
    const segments = u.pathname.split('/').filter(Boolean);
    if (segments.length === 0) return false;
    const lowerPath = '/' + segments.map((s) => s.toLowerCase()).join('/') + '/';
    // Reject generic liveblog / rolling feed / directory index paths
    if (/\/(?:liveblog|live-updates?|rolling|roll)\//.test(lowerPath)) return false;
    const last = segments[segments.length - 1].toLowerCase();
    // Reject generic landing / index / section directory pages
    if (segments.length === 1 && /^(?:index|home|news|markets|world|tech|ai|finance|stock|stocks|latest|roll|live|topics?)(?:\.(?:html?|shtml|php))?$/.test(last)) {
      return false;
    }
    if (/^(?:index|default)\.(?:html?|shtml|php)$/i.test(last) && !u.search) return false;
    return segments.length >= 2 || last.length >= 8 || Boolean(u.search);
  } catch {
    return false;
  }
}

/** Never show the short card copy as a completed edition reader while its file is missing. */
export function editionReaderState(
  story: Story | undefined,
  reading: ReadingEditionData | null | undefined,
): 'loading' | 'missing' | 'ready' {
  if (!story?.useEditionReader) return 'ready';
  if (reading === undefined) return 'loading';
  const article = reading?.articles?.[story.id];
  if (!article || article.readerWithdrawn || !article.sourceUrl || article.sourceUrl !== story.authority?.url) return 'missing';
  // Historic, explicitly limited editions keep their original disclosure and publication link.
  if (article.sourceLinkOnly) return 'ready';
  return article.fullTextStatus === 'complete' && article.bodyBlocks?.length ? 'ready' : 'missing';
}

export function findReadingArticle(
  reading: ReadingEditionData | null | undefined,
  story: Story | null | undefined,
): ReadingArticle | undefined {
  if (!reading?.articles || !story) return undefined;
  if (story.useEditionReader) {
    return editionReaderState(story, reading) === 'ready' ? reading.articles[story.id] : undefined;
  }
  // Step 1: Strict ID / eventId / all aliases priority
  const keys = [story.id, story.eventId, ...(story.aliases ?? [])].filter(
    (k): k is string => typeof k === 'string' && k.length > 0,
  );
  for (const key of keys) {
    if (reading.articles[key]) return reading.articles[key];
  }

  // Step 2: Unique specific-article URL fallback ONLY when no ID/alias matched.
  // Never assign a shared domain/directory/liveblog URL to a different article.
  const storyUrlKeys = new Set(
    [story.authority?.url, ...(story.sources ?? []).map((s) => s.url)]
      .map((url) => safeLink(url))
      .filter((url): url is string => Boolean(url && isSpecificArticleUrl(url)))
      .map((url) => normalizeUrlKey(url)),
  );
  if (storyUrlKeys.size === 0) return undefined;

  const matchedByUrl: ReadingArticle[] = [];
  for (const candidate of Object.values(reading.articles)) {
    const candidateUrl = safeLink(candidate?.sourceUrl);
    if (!candidateUrl || !isSpecificArticleUrl(candidateUrl)) continue;
    if (storyUrlKeys.has(normalizeUrlKey(candidateUrl))) {
      matchedByUrl.push(candidate);
    }
  }
  return matchedByUrl.length === 1 ? matchedByUrl[0] : undefined;
}

export function safeLink(value?: string): string | undefined {
  if (!value) return undefined;
  try {
    const url = new URL(value.trim());
    if (url.protocol === 'https:' || url.protocol === 'http:') return url.href;
  } catch {
    return undefined;
  }
  return undefined;
}

export function safeHttpsLink(value?: string): string | undefined {
  if (!value) return undefined;
  try {
    const url = new URL(value.trim());
    if (url.protocol === 'https:') return url.href;
  } catch {
    return undefined;
  }
  return undefined;
}

export function normalizeUrlKey(value: string): string {
  const url = new URL(value);
  url.hash = '';
  for (const key of [...url.searchParams.keys()]) {
    if (/^utm_/i.test(key) || /^(gclid|fbclid)$/i.test(key)) url.searchParams.delete(key);
  }
  url.searchParams.sort();
  return url.host + url.pathname.replace(/\/$/, '') + url.search;
}

export function storySources(story: Story, additions: StorySource[] = []): StorySource[] {
  const collected = new Map<string, StorySource>();
  const sources = [...(story.sources ?? []), ...(story.authority ? [story.authority] : []), ...additions];
  for (const source of sources) {
    const url = safeLink(source.url);
    if (!url) continue;
    const key = normalizeUrlKey(url);
    const previous = collected.get(key);
    collected.set(key, {
      label: previous?.label || source.label || new URL(url).hostname,
      url: previous?.url || url,
      publishedAt: previous?.publishedAt || ('publishedAt' in source ? source.publishedAt : undefined),
      angle: previous?.angle || ('angle' in source ? source.angle : undefined),
    });
  }
  return [...collected.values()];
}

export function sourcesForStory(updates: EditionUpdates | null, story: Story): StorySource[] {
  const additions = updates?.sourceAdditions;
  return storySources(
    story,
    [story.id, ...(story.aliases ?? [])].flatMap((key) => additions?.[key] ?? []),
  );
}

export interface NormalizedWorkbenchSource {
  name: string;
  url: string;
  publishedAt?: string;
  angle?: string;
  locator?: string;
}

export function dedupeWorkbenchSources(
  sources: Array<WorkbenchSource | StorySource> | undefined,
): NormalizedWorkbenchSource[] {
  if (!sources?.length) return [];
  const map = new Map<string, NormalizedWorkbenchSource>();
  for (const item of sources) {
    const url = safeLink(item.url);
    if (!url) continue;
    const key = normalizeUrlKey(url);
    const rawName = ('name' in item ? item.name : undefined) || ('label' in item ? item.label : undefined);
    const name = rawName?.trim() || new URL(url).hostname.replace(/^www\./, '');
    const prev = map.get(key);
    map.set(key, {
      name: prev?.name || name,
      url: prev?.url || url,
      publishedAt: prev?.publishedAt || item.publishedAt,
      angle: prev?.angle || ('angle' in item ? item.angle : undefined),
      locator: prev?.locator || ('locator' in item ? item.locator : undefined),
    });
  }
  return [...map.values()];
}

export function collectFeatureSources(event: WorkbenchFeatureEvent): NormalizedWorkbenchSource[] {
  const timelineSources = (event.timeline ?? []).flatMap((entry) => entry.sources ?? []);
  return dedupeWorkbenchSources([...(event.sources ?? []), ...timelineSources]);
}

function registrableDomain(urlValue: string): string {
  const secondLevel = /^(?:co|com|org|net|gov|ac)\.[a-z]{2}$/;
  const parts = new URL(urlValue).hostname.toLowerCase().replace(/^www\./, '').split('.');
  const suffix = parts.slice(-2).join('.');
  return parts.length > 2 && secondLevel.test(suffix) ? parts.slice(-3).join('.') : suffix;
}

export function countMedia(sources: Array<{ url: string }>): number {
  const domains = new Set<string>();
  for (const src of sources) {
    const safe = safeLink(src.url);
    if (safe) domains.add(registrableDomain(safe));
  }
  return domains.size;
}

export function shanghaiDate(date = new Date()): string {
  if (Number.isNaN(date.valueOf())) return '';
  return new Intl.DateTimeFormat('sv-SE', {
    timeZone: 'Asia/Shanghai',
    dateStyle: 'short',
  }).format(date);
}

export async function readJson<T>(path: string, signal?: AbortSignal, retry = false): Promise<T | null> {
  const tryAgain = async (): Promise<T | null> => {
    if (!retry || signal?.aborted) return null;
    await new Promise((resolve) => setTimeout(resolve, 350));
    if (signal?.aborted) return null;
    return readJson<T>(path, signal);
  };
  try {
    const response = await fetch('./data/' + path + '?v=' + Date.now(), {
      cache: 'no-store',
      signal,
    });
    if (!response.ok) {
      return [408, 500, 502, 504].includes(response.status) && !response.headers.has('retry-after')
        ? tryAgain()
        : null;
    }
    const contentType = response.headers.get('content-type') ?? '';
    if (contentType && !contentType.includes('json') && !contentType.includes('text/plain')) {
      // Vite SPA fallback may serve text/html for missing static JSON in dev; guard cleanly.
      const text = await response.text();
      if (text.trimStart().startsWith('<')) return null;
      return JSON.parse(text) as T;
    }
    return (await response.json()) as T;
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') throw err;
    return tryAgain();
  }
}

export function sortEditionIndexChronologically(list: IssueMeta[]): IssueMeta[] {
  return [...list]
    .map((item, idx) => {
      const date = extractIssueCalendarDate(item.id, item.date) || item.id;
      const preview = Boolean(item.preview || item.id.startsWith('preview-'));
      return {
        item,
        idx,
        date,
        iso: /^\d{4}-\d{2}-\d{2}$/.test(date),
        preview,
        sortTime: resolveIssueChronologicalTime(item),
      };
    })
    .sort((a, b) => {
      if (a.iso && b.iso && a.date !== b.date) {
        return b.date.localeCompare(a.date);
      }
      if (a.iso !== b.iso) {
        return a.iso ? -1 : 1;
      }
      if (a.preview !== b.preview) {
        return a.preview ? 1 : -1;
      }
      if (a.sortTime !== b.sortTime) {
        return b.sortTime - a.sortTime;
      }
      return a.idx - b.idx;
    })
    .map((entry) => entry.item);
}

export function latestFormalEdition(list: IssueMeta[]) {
  return list.find(item => !item.preview && !item.id.startsWith('preview-'));
}

export async function readEditionIndex(signal?: AbortSignal) {
  const entries = await readJson<IssueMeta[]>('issues.json', signal);
  if (!Array.isArray(entries) || !entries[0]?.id || !entries[0]?.cutoff) {
    throw new Error('报刊目录暂时无法读取');
  }
  const list = sortEditionIndexChronologically(entries);
  const latest = latestFormalEdition(list);
  if (!latest) throw new Error('尚无已发布的正刊');
  return { list, latest };
}

function validIssue(value: IssueData | null, id: string): value is IssueData {
  return (
    value?.id === id &&
    Array.isArray(value.events) &&
    value.events.length === value.storyCount
  );
}

interface PhotoPlacement {
  target: string;
  placement: 'cover' | 'body' | 'timeline';
  match?: string;
}

interface NewsPhoto extends StoryMedia {
  placements: PhotoPlacement[];
}

let photoRequest: { expires: number; result: Promise<NewsPhoto[]> } | undefined;

async function readNewsPhotos(signal?: AbortSignal): Promise<NewsPhoto[]> {
  if (signal?.aborted) return [];
  // Edition, research, updates and features share this same small index. One reader
  // being cancelled must not discard the catalogue for every other active view.
  if (!photoRequest || Date.now() >= photoRequest.expires) {
    const result = loadPhotoCatalog();
    photoRequest = { expires: Date.now() + 10_000, result };
    void result.then(rows => {
      if (!rows.length && photoRequest?.result === result) photoRequest = undefined;
    });
  }
  return photoRequest.result;
}

async function loadPhotoCatalog(): Promise<NewsPhoto[]> {
  const catalog = await readJson<{ photos: NewsPhoto[] }>('workbench/photos.json');
  return Array.isArray(catalog?.photos) ? catalog.photos.filter((photo) =>
    photo.kind === 'photo' && /^\.\/media\/news\/[-\w]+\.(?:jpg|png|webp)$/.test(photo.src) &&
    photo.credit && safeLink(photo.sourceUrl) && photo.rightsLabel && safeLink(photo.rightsUrl) &&
    Array.isArray(photo.placements),
  ) : [];
}

function attachNewsPhotos<T extends Story | WorkbenchFeatureEvent>(entry: T, catalog: NewsPhoto[]): T {
  const ids = new Set([entry.id, ...(entry.aliases ?? [])]);
  const matches = catalog.flatMap(({ placements, ...photo }) =>
    placements.filter(({ target }) => ids.has(target)).map((placement) => ({ photo, placement })),
  );
  const curatedCover = matches.find(({ placement }) => placement.placement === 'cover')?.photo;
  const media = curatedCover ?? (entry.media && {
    ...entry.media,
    sourceUrl: entry.media.sourceUrl ?? ('authority' in entry ? entry.authority.url : entry.sourceUrl),
  });
  const photos = matches.flatMap(({ photo, placement }) =>
    placement.placement === 'body' && placement.match && photo.src !== media?.src
      ? [{ ...photo, afterText: placement.match }]
      : [],
  );
  const shown = new Set([media?.src, ...photos.map(({ src }) => src)]);
  return { ...entry, media, photos: [...photos, ...(entry.photos ?? []).filter(({ src }) => !shown.has(src))] };
}

function attachFeaturePhotos(entry: WorkbenchFeatureEvent, catalog: NewsPhoto[]): WorkbenchFeatureEvent {
  const enriched = attachNewsPhotos(entry, catalog);
  const coverInTimeline = enriched.origin === 'aihot' && entry.timeline?.some(
    (row) => (row.media?.src || row.media?.url) === enriched.media?.src && Boolean(enriched.media?.src),
  );
  const shown = new Set((enriched.photos ?? []).map(({ src }) => src));
  if (enriched.media?.src && !coverInTimeline) shown.add(enriched.media.src);
  return {
    ...enriched,
    timeline: entry.timeline?.map((row) => {
      const photo = catalog.find((candidate) => !shown.has(candidate.src) &&
        candidate.placements.some(({ target, placement, match }) =>
          target === entry.id && placement === 'timeline' && match &&
          [row.canonical?.id, row.title, row.text, row.summary].some((value) => value?.includes(match)),
        ));
      const fallbackSrc = row.media?.src || row.media?.url;
      const media: WorkbenchTimelineMedia | undefined =
        photo ?? (fallbackSrc && !shown.has(fallbackSrc) ? row.media : undefined);
      const src = media?.src || media?.url;
      if (src) shown.add(src);
      return { ...row, media };
    }),
  };
}

export async function readEdition(id: string, signal?: AbortSignal): Promise<EditionBundle> {
  const filename = encodeURIComponent(id) + '.json';
  const [raw, editorial, photos] = await Promise.all([
    readJson<IssueData>('issues/' + filename, signal, true),
    readJson<IssueData>('editorial/' + filename, signal).catch(() => null),
    readNewsPhotos(signal),
  ]);
  if (!validIssue(raw, id)) throw new Error('本期正文暂时无法读取');
  const issue = validIssue(editorial, id) && editorial.cutoff === raw.cutoff && editorial.issueNumber === raw.issueNumber
    ? editorial : raw;
  return { issue: { ...issue, events: issue.events.map((story) => attachNewsPhotos(story, photos)) }, raw };
}

export async function readUpdates(date: string, signal?: AbortSignal): Promise<EditionUpdates | null> {
  try {
    const [data, photos] = await Promise.all([
      readJson<EditionUpdates>('updates/' + encodeURIComponent(date) + '.json', signal),
      readNewsPhotos(signal),
    ]);
    return data?.date === date && Array.isArray(data.events)
      ? { ...data, events: data.events.map((story) => attachNewsPhotos(story, photos)) }
      : null;
  } catch {
    return null;
  }
}

export async function readHistoricalFeature(
  featureId: string,
  editions: IssueMeta[],
  signal: AbortSignal,
): Promise<WorkbenchFeatureEvent | undefined> {
  const storyId = historicalFeaturedStoryId(featureId);
  if (!storyId) return undefined;

  type ArchivedStory = { story: Story; date: string; kind: 'story' | 'update' };
  const matches = (row: ArchivedStory, id: string) =>
    row.story.id === id || row.story.eventId === id || row.story.aliases?.includes(id);
  const collected: ArchivedStory[] = [];
  let found = false;
  for (let offset = 0; offset < editions.length && !found; offset += 4) {
    const batch = await Promise.all(editions.slice(offset, offset + 4).map(async ({ id }) => {
      const [bundle, updates] = await Promise.all([readEdition(id, signal).catch(() => null), readUpdates(id, signal)]);
      const edited = (bundle?.issue.events ?? []).map((story): ArchivedStory => ({ story, date: id, kind: 'story' }));
      const raw = (bundle?.raw.events ?? []).flatMap((story): ArchivedStory[] =>
        findStory(bundle?.issue.events ?? [], story.id) ? [] : [{ story, date: id, kind: 'story' }],
      );
      const updatesRows = (updates?.events ?? []).map((story): ArchivedStory => ({ story, date: id, kind: 'update' }));
      return [...edited, ...raw, ...updatesRows];
    }));
    if (signal.aborted) return undefined;
    collected.push(...batch.flat());
    found = collected.some((row) => matches(row, storyId));
  }

  const seed = collected.find((row) => row.story.id === storyId) ?? collected.find((row) => matches(row, storyId));
  if (!seed) return undefined;

  const linked = new Set([seed]);
  if (!featureId.startsWith('briefing-article-')) {
    for (const row of collected) {
      if (row.story.section !== seed.story.section) continue;
      const comparableId = seed.story.eventId || seed.story.id;
      const connected = matches(row, storyId) || matches(row, comparableId) ||
        row.story.relatedEvents?.some((event) => event.date === seed.date && matches(seed, event.id)) ||
        seed.story.relatedEvents?.some((event) => event.date === row.date && matches(row, event.id));
      if (connected) linked.add(row);
    }
  }
  const chronological = [...linked].sort((a, b) => Date.parse(a.story.published) - Date.parse(b.story.published));
  const latest = chronological.at(-1) ?? seed;
  const references = (story: Story) => {
    const original = { name: story.authority?.label, url: story.authority?.url, publishedAt: story.published };
    return dedupeWorkbenchSources([original, ...(story.sources ?? [])]);
  };
  const canonical = (row: ArchivedStory) => ({ date: row.date, id: row.story.id, kind: row.kind });
  const evidence = chronological.flatMap(({ story }) => story.evidenceTimeline ?? []);
  const timeline = chronological.map((row) => ({
    at: row.story.exact_time ? row.story.published : shanghaiDate(new Date(row.story.published)),
    title: row.story.title,
    summary: row.story.summary,
    sources: references(row.story),
    canonical: canonical(row),
    media: row.story.media,
  }));
  return {
    id: featureId,
    origin: 'briefing',
    format: timeline.length > 1 || evidence.length > 1 ? 'event' : 'article',
    title: latest.story.title,
    category: latest.story.section === 'C1' ? '时政' : latest.story.section === 'B1' ? '科技' : '财经',
    summary: latest.story.summary,
    publishedAt: chronological[0].story.published,
    updatedAt: latest.story.published,
    exactTime: latest.story.exact_time,
    canonical: canonical(latest),
    sources: dedupeWorkbenchSources(timeline.flatMap((entry) => entry.sources)),
    timeline: timeline.length > 1 ? timeline : [],
    evidenceTimeline: [...new Map(evidence.map((entry) => [`${entry.date}\n${entry.url}\n${entry.locator}`, entry])).values()]
      .sort((a, b) => a.date.localeCompare(b.date)),
    media: latest.story.media,
    photos: latest.story.photos,
  };
}

export async function readBoard<T>(name: 'market' | 'arena'): Promise<T | null> {
  return readJson<T>(name + '.json').catch(() => null);
}

export async function readEditionMarket(date: string, signal?: AbortSignal): Promise<MarketSnapshot | null> {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) return null;
  const snapshot = await readJson<MarketSnapshot>(`workbench/markets/${date}.json`, signal);
  return snapshot?.editionDate === date && Array.isArray(snapshot.markets) ? snapshot : null;
}

export function isValidFeatureId(id?: string): id is string {
  return typeof id === 'string' && validFeatureId.test(id);
}

/** Display a common verification time only for one complete ranking and its own article set. */
export function verifiedFeatureSync(
  sync: WorkbenchFeaturesData['sync'],
  events: WorkbenchFeatureEvent[],
  hot: WorkbenchFeatureEvent[] = [],
): WorkbenchFeaturesData['sync'] {
  if (!sync || typeof sync.checkedAt !== 'string' ||
      !/T\d{2}:\d{2}.*(?:Z|[+-]\d{2}:\d{2})$/.test(sync.checkedAt) ||
      !Number.isFinite(Date.parse(sync.checkedAt)) ||
      !Array.isArray(sync.ranked) || sync.ranked.length !== 10 || hot.length !== 10 ||
      new Set(sync.ranked).size !== hot.length ||
      !sync.ranked.every((id, i) => id === hot[i].id && hot[i].hotRank === i + 1) ||
      !Array.isArray(sync.selected) || !sync.selected.length ||
      new Set(sync.selected).size !== sync.selected.length) return undefined;
  const readable = new Set(events.filter((item) =>
    item.format === 'article' && item.fullTextStatus === 'complete' && item.hasReaderFile,
  ).map((item) => item.id));
  if (!sync.selected.every((id) => readable.has(id))) return undefined;
  return { checkedAt: sync.checkedAt, selected: sync.selected, ranked: sync.ranked, primary: sync.primary };
}

// The source archive also has events and titles, but lacks the bindings to the
// published readers. Never substitute it for a complete copy of the feed.
function publishedFeatures(
  data: WorkbenchFeaturesData | null,
  earliest: number,
): WorkbenchFeaturesData | null {
  if (data?.aihotStatus !== 'available' || !Array.isArray(data.events) ||
      !Array.isArray(data.hotEvents)) return null;
  const valid = (item: WorkbenchFeatureEvent) =>
    item && typeof item.id === 'string' && isValidFeatureId(item.id) &&
    typeof item.title === 'string' && item.title.trim().length > 0;
  const { events, hotEvents } = data;
  if (!events.every(valid) || !hotEvents.every(valid)) return null;
  const sync = verifiedFeatureSync(data.sync, events, hotEvents);
  if (!sync?.primary || Object.keys(sync.primary).length !== hotEvents.length ||
      Date.parse(sync.checkedAt) < earliest) return null;
  const byId = new Map(events.map(item => [item.id, item]));
  if (byId.size !== events.length || sync.selected.some(id => {
    const card = byId.get(id);
    return !card?.sourceUrl || !isAihotFeature(card) || !card.timelineAt || !Number.isFinite(Date.parse(card.timelineAt)) ||
      card.readerWithdrawn || card.hasReaderFile !== true;
  })) return null;
  let previous = Infinity;
  for (const row of hotEvents) {
    const card = byId.get(row.id);
    const primary = sync.primary[row.id];
    if (!card || card.hotRank !== row.hotRank || card.heat !== row.heat || card.title !== row.title ||
        card.format !== 'event' || row.format !== 'event' || !isValidFeatureId(primary) ||
        !/^aihot-item-[a-zA-Z0-9_-]+$/.test(primary) || card.readerWithdrawn) return null;
    if (row.heat !== undefined &&
      (!Number.isSafeInteger(row.heat) || row.heat < 0 || row.heat > previous)) return null;
    previous = row.heat ?? -1;
  }
  return { aihotStatus: data.aihotStatus, updatedAt: data.updatedAt, sync, events, hotEvents };
}

export async function readWorkbenchFeatures(
  signal?: AbortSignal,
  earliest = 0,
): Promise<WorkbenchFeaturesData | null> {
  const catalogue = readNewsPhotos(signal);
  for (const path of ['workbench/feature-feed.json', 'workbench/feature-cards.json']) {
    if (signal?.aborted) return null;
    const data = publishedFeatures(await readJson<WorkbenchFeaturesData>(path, signal), earliest);
    if (!data) continue;
    const photos = await catalogue;
    const enrich = (item: WorkbenchFeatureEvent) => attachFeaturePhotos(item, photos);
    return { ...data, events: data.events.map(enrich), hotEvents: data.hotEvents?.map(enrich) };
  }
  return null;
}

export async function readFeatureDetail(
  id: string,
  signal?: AbortSignal,
  expected?: Pick<WorkbenchFeatureEvent, 'fullTextStatus' | 'sourceUrl' | 'readerSourceVersion'>,
): Promise<WorkbenchFeatureEvent | null> {
  if (!validFeatureId.test(id)) return null;
  const [data, photos] = await Promise.all([
    readJson<WorkbenchFeatureEvent>('workbench/feature-details/' + encodeURIComponent(id) + '.json', signal, true),
    readNewsPhotos(signal),
  ]);
  if (!data || typeof data !== 'object' || data.id !== id || typeof data.title !== 'string' ||
      data.readerWithdrawn || (expected?.fullTextStatus === 'complete' &&
        (data.fullTextStatus !== 'complete' || (expected.sourceUrl && expected.sourceUrl !== data.sourceUrl) ||
          (expected.readerSourceVersion && expected.readerSourceVersion !== data.readerSourceVersion))) ||
      (data.fullTextStatus === 'complete' && (!Array.isArray(data.bodyBlocks) || !data.bodyBlocks.length))) {
    return null;
  }
  return data.aihotPage ? data : attachFeaturePhotos(data, photos);
}

export async function readEventIndex(signal?: AbortSignal): Promise<WorkbenchEventIndex | null> {
  const data = await readJson<WorkbenchEventIndex>('workbench/event-index.json', signal);
  if (!data || typeof data !== 'object') return null;
  const features: Record<string, string> = {};
  if (data.features && typeof data.features === 'object') {
    for (const [k, v] of Object.entries(data.features)) {
      if (typeof v === 'string' && validFeatureId.test(v)) features[k] = v;
    }
  }
  const issues: Record<string, Record<string, string>> = {};
  if (data.issues && typeof data.issues === 'object') {
    for (const [date, map] of Object.entries(data.issues)) {
      if (!map || typeof map !== 'object') continue;
      const sanitized: Record<string, string> = {};
      for (const [storyId, eventId] of Object.entries(map)) {
        if (typeof eventId === 'string' && validFeatureId.test(eventId)) {
          sanitized[storyId] = eventId;
        }
      }
      issues[date] = sanitized;
    }
  }
  return { features, issues };
}

export async function readReaderFingerprint(signal?: AbortSignal): Promise<string | null> {
  const data = await readJson<{ fingerprint?: unknown }>('workbench/reader-status.json', signal);
  if (!data || typeof data !== 'object' || typeof data.fingerprint !== 'string') return null;
  const fingerprint = data.fingerprint.trim();
  return fingerprint.length > 0 ? fingerprint : null;
}

export async function readPublishedRevision(): Promise<string | null> {
  try {
    const response = await fetch('./deploy-version.txt?v=' + Date.now(), { cache: 'no-store',
      signal: AbortSignal.timeout(5000) });
    if (!response.ok) return null;
    const version = (await response.text()).trim();
    return /^[a-f0-9]{40}$/.test(version) ? version : null;
  } catch {
    return null;
  }
}

export function sameRecentRelease(
  checked: { version: string; time: number } | undefined, version: string | null, now: number,
): boolean {
  // Unavailable deployment markers and clock changes always trigger a normal refresh.
  return Boolean(version && checked?.version === version && now >= checked.time && now - checked.time < 600_000);
}

export async function readEventDetail(
  eventId: string,
  signal?: AbortSignal,
  expectedPrimaryId?: string,
): Promise<WorkbenchEventDetail | null> {
  if (!validFeatureId.test(eventId)) return null;
  const data = await readJson<WorkbenchEventDetail>(
    'workbench/events/' + encodeURIComponent(eventId) + '.json',
    signal,
    true,
  );
  if (!data || typeof data !== 'object' || data.id !== eventId || typeof data.title !== 'string') return null;
  const reports: WorkbenchEventReport[] = Array.isArray(data.reports)
    ? data.reports.filter(
        (r): r is WorkbenchEventReport =>
          Boolean(r && typeof r === 'object' && typeof r.id === 'string' && typeof r.title === 'string'),
      )
    : [];
  const primaryArticleId =
    typeof data.primaryArticleId === 'string' && validFeatureId.test(data.primaryArticleId.trim())
      ? data.primaryArticleId.trim()
      : undefined;
  if (expectedPrimaryId && (primaryArticleId !== expectedPrimaryId ||
      !reports.some(row => row.articleId === expectedPrimaryId && row.fullTextStatus === 'complete'))) return null;
  const primaryMedia =
    data.primaryMedia &&
    typeof data.primaryMedia === 'object' &&
    typeof data.primaryMedia.src === 'string' &&
    data.primaryMedia.src.trim().length > 0
      ? data.primaryMedia
      : undefined;
  const timeline: WorkbenchTimelineItem[] = Array.isArray(data.timeline)
    ? data.timeline.filter(
        (item): item is WorkbenchTimelineItem =>
          Boolean(
            item &&
              typeof item === 'object' &&
              (typeof item.title === 'string' ||
                typeof item.summary === 'string' ||
                typeof item.text === 'string'),
          ),
      )
    : [];
  const evidenceTimeline: EvidenceTimelineEntry[] = Array.isArray(data.evidenceTimeline)
    ? data.evidenceTimeline.filter(
        (item): item is EvidenceTimelineEntry =>
          Boolean(
            item &&
              typeof item === 'object' &&
              typeof item.date === 'string' &&
              typeof item.text === 'string',
          ),
      )
    : [];
  return {
    id: data.id,
    title: data.title,
    overview: typeof data.overview === 'string' ? data.overview : undefined,
    sourceUrl: typeof data.sourceUrl === 'string' ? data.sourceUrl : undefined,
    primaryArticleId,
    primaryMedia,
    storyDetail: data.storyDetail && typeof data.storyDetail === 'object' ? data.storyDetail : undefined,
    timeline: timeline.length > 0 ? timeline : undefined,
    evidenceTimeline: evidenceTimeline.length > 0 ? evidenceTimeline : undefined,
    reports,
  };
}

export async function readBrokerBriefs(
  date: string,
  signal?: AbortSignal,
): Promise<BrokerBriefsData | null> {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) return null;
  const data = await readJson<BrokerBriefsData>(
    'workbench/brokers/' + encodeURIComponent(date) + '.json',
    signal,
    true,
  );
  if (!data || (typeof data.date === 'string' && data.date !== date) || !Array.isArray(data.brokers)) {
    return null;
  }
  return typeof data.date === 'string' ? data : { ...data, date };
}

export async function readResearchIndexSnapshot(signal?: AbortSignal): Promise<string[] | null> {
  // The 09:30 broker edition can be ready before both research and the daily paper.
  const merged = await readJson<unknown>('workbench/market-dates.json', signal, true);
  const list = Array.isArray(merged) || signal?.aborted ? merged :
    await readJson<unknown>('workbench/research/index.json', signal);
  if (!Array.isArray(list)) return null;
  return [...new Set(
    list.filter((d): d is string => typeof d === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(d)),
  )].sort((a, b) => b.localeCompare(a));
}

export async function readResearchIndex(signal?: AbortSignal): Promise<string[]> {
  return (await readResearchIndexSnapshot(signal)) ?? [];
}

export async function readResearchSnapshot(
  date: string,
  signal?: AbortSignal,
): Promise<ResearchSnapshotData | null> {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) return null;
  const [data, photos] = await Promise.all([
    readJson<ResearchSnapshotData>('workbench/research/' + encodeURIComponent(date) + '.json', signal),
    readNewsPhotos(signal),
  ]);
  if (!data || data.date !== date || !Array.isArray(data.events)) return null;
  return {
    date: data.date,
    updatedAt: typeof data.updatedAt === 'string' ? data.updatedAt : undefined,
    events: data.events
      .filter((ev): ev is Story => Boolean(ev && typeof ev.id === 'string' && typeof ev.title === 'string'))
      .map((story) => attachNewsPhotos(story, photos)),
  };
}

function storyDetailScore(story: Story, readingData?: ReadingEditionData | null): number {
  let score = 0;
  const reading = findReadingArticle(readingData, story);
  if (reading) {
    if (Array.isArray(reading.paragraphs) && reading.paragraphs.length > 0) score += 120;
    else if (reading.guide) score += 60;
    else score += 20;
  }
  if (Array.isArray(story.paragraphs) && story.paragraphs.length > 0) score += 100;
  if (story.body?.trim() || story.content?.trim()) score += 50;
  if (story.research?.judgment?.trim()) score += 35;
  if (story.research?.reasons?.length) score += Math.min(story.research.reasons.length, 5) * 8;
  if (story.evidenceTimeline?.length) score += 20;
  if (story.sources?.length) score += Math.min(story.sources.length, 5) * 4;
  if (story.summary?.trim()) score += Math.min(story.summary.trim().length, 240) / 24;
  return score;
}

export function pickRicherStory(
  candidates: Array<Story | undefined>,
  readingData?: ReadingEditionData | null,
): Story | undefined {
  let best: Story | undefined;
  let bestScore = -1;
  for (const candidate of candidates) {
    if (!candidate) continue;
    const score = storyDetailScore(candidate, readingData);
    if (!best || score > bestScore) {
      best = candidate;
      bestScore = score;
    }
  }
  return best;
}

/**
 * Merge 9:30 research snapshot stories with edition A3 research stories,
 * deduplicating by story ID, aliases, eventId, and valid normalized source URLs,
 * prioritizing the copy with richer existing detail.
 */
export function mergeMarketResearchStories(
  issueEvents: Story[],
  researchSnapshot: ResearchSnapshotData | null | undefined,
  excludedStoryIds: Set<string> = new Set(),
  readingData?: ReadingEditionData | null,
): Story[] {
  const result: Story[] = [];
  const idToIndex = new Map<string, number>();
  const urlToIndex = new Map<string, number>();

  const storyIds = (story: Story): string[] =>
    [story.id, story.eventId, ...(story.aliases ?? [])].filter((k): k is string => Boolean(k));

  const storyUrlKeys = (story: Story): string[] =>
    [
      story.research?.evidenceUrl,
      story.authority?.url,
      ...(story.sources ?? []).map((s) => s.url),
    ]
      .map((u) => safeLink(u))
      .filter((u): u is string => Boolean(u && isSpecificArticleUrl(u)))
      .map((u) => normalizeUrlKey(u));

  const registerKeys = (story: Story, idx: number) => {
    for (const id of storyIds(story)) idToIndex.set(id, idx);
    for (const url of storyUrlKeys(story)) urlToIndex.set(url, idx);
  };

  const tryAdd = (story: Story) => {
    if (excludedStoryIds.has(story.id)) return;
    if (story.researchMeta?.kind === 'cn_morning') return;
    const ids = storyIds(story);
    const urls = storyUrlKeys(story);
    const matchedIndex =
      ids.map((id) => idToIndex.get(id)).find((i): i is number => i !== undefined) ??
      urls.map((u) => urlToIndex.get(u)).find((i): i is number => i !== undefined);

    if (matchedIndex !== undefined) {
      const existing = result[matchedIndex];
      if (storyDetailScore(story, readingData) > storyDetailScore(existing, readingData)) {
        result[matchedIndex] = story;
      }
      registerKeys(story, matchedIndex);
      return;
    }

    const idx = result.length;
    result.push(story);
    registerKeys(story, idx);
  };

  for (const story of researchSnapshot?.events ?? []) {
    tryAdd(story);
  }
  for (const story of issueEvents) {
    if (story.section === 'A3') tryAdd(story);
  }
  return result;
}

/**
 * Match a company update or milestone URL (AIHOT /items/<id>, /story/<id>, or original article URL)
 * to a synced WorkbenchFeatureEvent so ModelsPage can reuse in-site #feature/ or canonical reading routes.
 */
export function matchWorkbenchFeatureByUrl(
  rawUrl: string | undefined,
  features: WorkbenchFeatureEvent[],
): WorkbenchFeatureEvent | undefined {
  const safe = safeLink(rawUrl);
  if (!safe || !features.length) return undefined;

  try {
    const u = new URL(safe);
    if (u.hostname === 'aihot.news' || u.hostname === 'www.aihot.news') {
      const itemMatch = /^\/items\/([A-Za-z0-9_-]{1,100})\/?$/.exec(u.pathname);
      if (itemMatch) {
        const hit =
          findFeatureEvent(features, `aihot-item-${itemMatch[1]}`) ??
          findFeatureEvent(features, `company-item-${itemMatch[1]}`);
        if (hit) return hit;
      }
      const storyMatch = /^\/story\/([A-Za-z0-9_-]{1,100})\/?$/.exec(u.pathname);
      if (storyMatch) {
        const hit = findFeatureEvent(features, `aihot-${storyMatch[1]}`);
        if (hit) return hit;
      }
    }
  } catch {
    return undefined;
  }

  if (!isSpecificArticleUrl(safe)) return undefined;
  const targetKey = normalizeUrlKey(safe);

  for (const ev of features) {
    const urls = [
      ev.sourceUrl,
      ev.url,
      ev.canonicalUrl,
      ev.attribution?.url,
      ...(ev.sources ?? []).map((s) => s.url),
    ];
    for (const candidate of urls) {
      const link = safeLink(candidate);
      if (link && isSpecificArticleUrl(link) && normalizeUrlKey(link) === targetKey) {
        return ev;
      }
    }
  }
  return undefined;
}

/**
 * Match a MarketCloseBoard session news item to a same-edition Story (morning or intraday update)
 * by specific source URL first, then exact normalized title.
 */
export function matchEditionStoryByNews(
  item: Pick<MarketSessionNews, 'title' | 'sourceUrl'>,
  stories: Story[],
): Story | undefined {
  if (!stories.length) return undefined;
  const safe = safeLink(item.sourceUrl);
  if (safe && isSpecificArticleUrl(safe)) {
    const targetKey = normalizeUrlKey(safe);
    for (const story of stories) {
      const urls = [story.authority?.url, ...(story.sources ?? []).map((s) => s.url)];
      for (const candidate of urls) {
        const link = safeLink(candidate);
        if (link && isSpecificArticleUrl(link) && normalizeUrlKey(link) === targetKey) {
          return story;
        }
      }
    }
  }

  const titleKey = normalizeCompareText(item.title);
  if (titleKey.length >= 8) {
    return stories.find((story) => normalizeCompareText(story.title) === titleKey);
  }
  return undefined;
}

export interface MarketEditionNavEntry {
  id: string;
  date: string;
  preview: boolean;
  sortTime: number;
  order: number;
}

function parseIssueTimestamp(value?: string): number {
  if (!value) return Number.NaN;
  const parsed = Date.parse(value);
  return Number.isFinite(parsed) ? parsed : Number.NaN;
}

export function extractIssueCalendarDate(id: string, explicitDate?: string): string {
  if (explicitDate && /^\d{4}-\d{2}-\d{2}$/.test(explicitDate)) return explicitDate;
  if (/^\d{4}-\d{2}-\d{2}$/.test(id)) return id;
  const matched = /(\d{4}-\d{2}-\d{2})/.exec(id);
  return matched ? matched[1] : '';
}

function resolveIssueChronologicalTime(item: IssueMeta): number {
  const publishTs = parseIssueTimestamp(item.publish);
  if (Number.isFinite(publishTs)) return publishTs;
  const cutoffTs = parseIssueTimestamp(item.cutoff);
  if (Number.isFinite(cutoffTs)) return cutoffTs;
  const previewClock = /^preview-(\d{4}-\d{2}-\d{2})-(\d{2})(\d{2})$/.exec(item.id);
  if (previewClock) {
    const ts = Date.parse(`${previewClock[1]}T${previewClock[2]}:${previewClock[3]}:00+08:00`);
    if (Number.isFinite(ts)) return ts;
  }
  const isoDate = extractIssueCalendarDate(item.id, item.date);
  if (isoDate) {
    const ts = Date.parse(`${isoDate}T09:30:00+08:00`);
    if (Number.isFinite(ts)) return ts;
  }
  return Number.NEGATIVE_INFINITY;
}

/**
 * Build descending chronological market edition entries (newest -> oldest).
 * Orders strictly by real issue date & publish/cutoff time so trial/preview IDs
 * like "preview-2026-11-23-2307" never sort ahead of newer YYYY-MM-DD issues,
 * while keeping historical preview editions directly deep-linkable and navigable.
 */
export function buildMarketEditionEntries(
  issues: IssueMeta[],
  researchDates: string[],
  extraIssue?: Pick<IssueMeta, 'id' | 'date' | 'preview' | 'publish' | 'cutoff'> | null,
): MarketEditionNavEntry[] {
  const entries: MarketEditionNavEntry[] = [];
  const seenIds = new Set<string>();
  const coveredFormalDates = new Set<string>();

  issues.forEach((item, idx) => {
    if (!item?.id || seenIds.has(item.id)) return;
    seenIds.add(item.id);
    const date = extractIssueCalendarDate(item.id, item.date) || item.id;
    const preview = Boolean(item.preview || item.id.startsWith('preview-'));
    if (!preview && /^\d{4}-\d{2}-\d{2}$/.test(date)) {
      coveredFormalDates.add(date);
    }
    entries.push({
      id: item.id,
      date,
      preview,
      sortTime: resolveIssueChronologicalTime(item),
      order: idx,
    });
  });

  if (extraIssue?.id && !seenIds.has(extraIssue.id)) {
    seenIds.add(extraIssue.id);
    const date = extractIssueCalendarDate(extraIssue.id, extraIssue.date) || extraIssue.id;
    const preview = Boolean(extraIssue.preview || extraIssue.id.startsWith('preview-'));
    if (!preview && /^\d{4}-\d{2}-\d{2}$/.test(date)) {
      coveredFormalDates.add(date);
    }
    entries.push({
      id: extraIssue.id,
      date,
      preview,
      sortTime: resolveIssueChronologicalTime({
        ...extraIssue,
        since: '',
        issueNumber: '',
        storyCount: 0,
      }),
      order: issues.length,
    });
  }

  let nextOrder = entries.length;
  for (const rawDate of researchDates) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(rawDate)) continue;
    if (seenIds.has(rawDate) || coveredFormalDates.has(rawDate)) continue;
    seenIds.add(rawDate);
    coveredFormalDates.add(rawDate);
    const ts = Date.parse(`${rawDate}T09:30:00+08:00`);
    entries.push({
      id: rawDate,
      date: rawDate,
      preview: false,
      sortTime: Number.isFinite(ts) ? ts : Number.NEGATIVE_INFINITY,
      order: nextOrder++,
    });
  }

  return entries.sort((a, b) => {
    const aIso = /^\d{4}-\d{2}-\d{2}$/.test(a.date);
    const bIso = /^\d{4}-\d{2}-\d{2}$/.test(b.date);
    if (aIso && bIso && a.date !== b.date) {
      return b.date.localeCompare(a.date);
    }
    if (aIso !== bIso) {
      return aIso ? -1 : 1;
    }
    // Same calendar date: formal edition takes precedence over trial/preview edition
    if (a.preview !== b.preview) {
      return a.preview ? 1 : -1;
    }
    if (a.sortTime !== b.sortTime) {
      return b.sortTime - a.sortTime;
    }
    if (a.order !== b.order) {
      return a.order - b.order;
    }
    return b.id.localeCompare(a.id);
  });
}

export interface PreEditionCheckInput {
  editionId?: string;
  hasBundle: boolean;
  isKnownEdition: boolean;
  researchIndex: string[];
  researchSnapshot: ResearchSnapshotData | null | undefined;
  brokerSnapshot: BrokerBriefsData | null | undefined;
}

/**
 * Determine whether a YYYY-MM-DD date without a published Daily Briefing edition
 * genuinely qualifies for a 9:30 pre-edition market snapshot.
 * Only returns true when the research index lists the date (and per-date fetches haven't
 * both resolved to 404/empty) OR real research / broker morning data for that date is loaded.
 * Never treats an arbitrary 404 edition (`missingEditions.has`) as a pre-edition snapshot.
 */
export function canUsePreEditionSnapshot({
  editionId,
  hasBundle,
  isKnownEdition,
  researchIndex,
  researchSnapshot,
  brokerSnapshot,
}: PreEditionCheckInput): boolean {
  if (!editionId || !/^\d{4}-\d{2}-\d{2}$/.test(editionId)) return false;
  if (hasBundle || isKnownEdition) return false;

  const hasLoadedResearch = Boolean(
    researchSnapshot &&
      researchSnapshot.date === editionId &&
      Array.isArray(researchSnapshot.events) &&
      researchSnapshot.events.length > 0,
  );
  const hasLoadedBrokers = Boolean(
    brokerSnapshot &&
      brokerSnapshot.date === editionId &&
      Array.isArray(brokerSnapshot.brokers) &&
      brokerSnapshot.brokers.length > 0,
  );

  if (hasLoadedResearch || hasLoadedBrokers) return true;
  if (!researchIndex.includes(editionId)) return false;

  const bothCheckedAndMissing =
    researchSnapshot !== undefined &&
    brokerSnapshot !== undefined &&
    !hasLoadedResearch &&
    !hasLoadedBrokers;
  return !bothCheckedAndMissing;
}

export function createResearchOnlyIssue(date: string): IssueData {
  return {
    id: date,
    date,
    preview: false,
    cutoff: '',
    since: '',
    publish: '',
    issueNumber: '行情与券商晨会',
    storyCount: 0,
    events: [],
    sources: [],
  };
}

export function individualReaderId(story: Story | undefined): string | undefined {
  return story?.useEditionReader && story.authority?.url && /^[0-9a-f]{16}$/.test(story.id)
    ? story.id : undefined;
}

export async function readStoryReading(
  date: string, id: string, sourceUrl: string, signal?: AbortSignal,
): Promise<ReadingEditionData | null> {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date) || !/^[0-9a-f]{16}$/.test(id) || !sourceUrl) return null;
  const packet = await readJson<ReadingEditionData>('workbench/story-readers/' + date + '/' + id + '.json', signal, true);
  const article = packet?.date === date ? packet.articles?.[id] : undefined;
  if (packet && article?.sourceUrl === sourceUrl && !article.readerWithdrawn && Object.keys(packet.articles).length === 1 &&
      !article.sourceLinkOnly && article.fullTextStatus === 'complete' &&
      Array.isArray(article.bodyBlocks) && article.bodyBlocks.length) return packet;
  // Compatibility during a deployment and for historic link-only decisions.
  if (signal?.aborted) return null;
  return readEditionReading(date, signal);
}

export async function readEditionReading(
  date: string,
  signal?: AbortSignal,
): Promise<ReadingEditionData | null> {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) return null;
  const filename = encodeURIComponent(date) + '.json';
  const [data, revision] = await Promise.all([
    readJson<ReadingEditionData>('workbench/reading/' + filename, signal, true),
    readJson<ReadingEditionData>('workbench/reading/' + encodeURIComponent(date) + '-revision.json', signal, true),
  ]);
  const hasBase = Boolean(data && (data.date === undefined || data.date === date) && typeof data.articles === 'object' && data.articles !== null);
  const hasRevision = Boolean(
    revision &&
      (revision.date === undefined || revision.date === date) &&
      typeof revision.articles === 'object' &&
      revision.articles !== null,
  );
  if (!hasBase && !hasRevision) return null;
  if (!hasBase && hasRevision) {
    return { ...revision!, date, articles: { ...revision!.articles } };
  }
  if (!hasRevision) return data!;
  return { ...data!, articles: { ...data!.articles, ...revision!.articles } };
}

export function loadMarks(key: string): Set<string> {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(key) ?? '[]');
    return new Set(Array.isArray(value) ? value.filter((id): id is string => typeof id === 'string') : []);
  } catch {
    return new Set();
  }
}

export function saveMarks(key: string, marks: Set<string>) {
  try {
    localStorage.setItem(key, JSON.stringify([...marks]));
  } catch {
    // State remains available for this reading session.
  }
}

export interface VerifiedTimelineDevelopment {
  key: string;
  timeRaw: string;
  calendarDay: string;
  sortTime: number;
  displayDate: string;
  title: string;
  summary?: string;
  canonicalKey?: string;
  canonical?: WorkbenchCanonicalRef;
  titleKey: string;
  summaryKey: string;
  sources: NormalizedWorkbenchSource[];
}

function formatTimelineMonthDay(dayIso: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(dayIso);
  if (!m) return dayIso;
  return `${Number(m[2])}月${Number(m[3])}日`;
}

function formatTimelineDateLabel(timeRaw: string, calendarDay: string): string {
  if (/^\d{4}-\d{2}-\d{2}$/.test(timeRaw)) {
    return formatTimelineMonthDay(timeRaw);
  }
  const day = extractBeijingDay(timeRaw) || calendarDay;
  const clock = timeRaw.includes('T') ? formatBeijingClock(timeRaw, true) : '';
  if (day) {
    return clock ? `${formatTimelineMonthDay(day)} ${clock}` : formatTimelineMonthDay(day);
  }
  return formatFlexibleTime(timeRaw);
}

/**
 * Build deduplicated, source-verified event developments from timeline and optional evidence entries.
 */
export function buildVerifiedTimelineDevelopments(
  timeline?: WorkbenchTimelineItem[],
  evidenceTimeline?: EvidenceTimelineEntry[],
): VerifiedTimelineDevelopment[] {
  const collected: VerifiedTimelineDevelopment[] = [];

  if (Array.isArray(timeline)) {
    for (let i = 0; i < timeline.length; i++) {
      const item = timeline[i];
      if (!item || typeof item !== 'object') continue;

      const sources = dedupeWorkbenchSources([
        ...(item.sources ?? []),
        ...(item.sourceUrl ? [{ url: item.sourceUrl }] : []),
      ]);
      if (sources.length === 0) continue;

      const timeRaw =
        item.at?.trim() ||
        item.date?.trim() ||
        item.canonical?.date?.trim() ||
        '';
      if (!timeRaw) continue;

      const parsedTs = /^\d{4}-\d{2}-\d{2}$/.test(timeRaw)
        ? Date.parse(`${timeRaw}T00:00:00+08:00`)
        : Date.parse(timeRaw);
      const sortTime = Number.isFinite(parsedTs) ? parsedTs : i;

      const calendarDay =
        extractBeijingDay(timeRaw) ||
        (item.canonical?.date && /^\d{4}-\d{2}-\d{2}$/.test(item.canonical.date)
          ? item.canonical.date
          : timeRaw.slice(0, 10));

      const rawTitle = item.title?.trim() || '';
      const rawSummary = item.summary?.trim() || item.text?.trim() || '';
      const title = rawTitle || rawSummary;
      if (!title) continue;

      const titleKey = normalizeCompareText(title);
      const summaryText =
        rawSummary && normalizeCompareText(rawSummary) !== titleKey ? rawSummary : undefined;
      const summaryKey = normalizeCompareText(summaryText ?? title);
      const canonical =
        item.canonical &&
        /^\d{4}-\d{2}-\d{2}$/.test(item.canonical.date) &&
        /^[\w-]{1,100}$/.test(item.canonical.id)
          ? item.canonical
          : undefined;
      const canonicalKey = canonical ? `${canonical.date}:${canonical.id}` : undefined;

      const existing = collected.find(
        (entry) =>
          (canonicalKey && entry.canonicalKey === canonicalKey) ||
          (titleKey.length > 0 && entry.titleKey === titleKey) ||
          (calendarDay.length > 0 &&
            entry.calendarDay === calendarDay &&
            summaryKey.length > 0 &&
            entry.summaryKey === summaryKey),
      );

      if (existing) {
        existing.sources = dedupeWorkbenchSources([...existing.sources, ...sources]);
        if (!existing.summary && summaryText) {
          existing.summary = summaryText;
          existing.summaryKey = summaryKey;
        }
        if (!existing.canonical && canonical) {
          existing.canonical = canonical;
          existing.canonicalKey = canonicalKey;
        }
        continue;
      }

      collected.push({
        key: canonicalKey || `${calendarDay}-${i}`,
        timeRaw,
        calendarDay,
        sortTime,
        displayDate: formatTimelineDateLabel(timeRaw, calendarDay),
        title,
        summary: summaryText,
        canonicalKey,
        canonical,
        titleKey,
        summaryKey,
        sources,
      });
    }
  }

  if (Array.isArray(evidenceTimeline)) {
    for (let i = 0; i < evidenceTimeline.length; i++) {
      const entry = evidenceTimeline[i];
      if (!entry || !/^\d{4}-\d{2}-\d{2}$/.test(entry.date)) continue;
      const text = entry.text?.trim();
      const locator = entry.locator?.trim();
      const url = safeLink(entry.url);
      if (!text || !locator || !url) continue;

      const sources = dedupeWorkbenchSources([{ name: locator, url }]);
      if (sources.length === 0) continue;

      const titleKey = normalizeCompareText(text);
      const existing = collected.find(
        (item) =>
          item.calendarDay === entry.date &&
          ((titleKey.length > 0 && item.titleKey === titleKey) ||
            (titleKey.length > 0 && item.summaryKey === titleKey)),
      );

      if (existing) {
        existing.sources = dedupeWorkbenchSources([...existing.sources, ...sources]);
        continue;
      }

      const parsedTs = Date.parse(`${entry.date}T00:00:00+08:00`);
      collected.push({
        key: `evidence-${entry.date}-${i}`,
        timeRaw: entry.date,
        calendarDay: entry.date,
        sortTime: Number.isFinite(parsedTs) ? parsedTs : i,
        displayDate: formatTimelineDateLabel(entry.date, entry.date),
        title: text,
        titleKey,
        summaryKey: titleKey,
        sources,
      });
    }
  }

  return collected;
}
