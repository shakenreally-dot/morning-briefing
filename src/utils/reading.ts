import type {
  BrokerBriefsData,
  EditionUpdates,
  IssueData,
  IssueMeta,
  MarketSnapshot,
  ReadingArticle,
  ReadingEditionData,
  Story,
  StoryMedia,
  StorySource,
  WorkbenchFeatureEvent,
  WorkbenchFeaturesData,
  WorkbenchSource,
  WorkbenchTimelineMedia,
} from '../types/news';

export interface ReadingRoute {
  kind: 'home' | 'feature' | 'edition' | 'story' | 'update' | 'saved' | 'archive' | 'models' | 'market';
  edition?: string;
  id?: string;
}

export interface EditionBundle {
  issue: IssueData;
  raw: IssueData;
}

const validId = /^[A-Za-z0-9_-]{1,100}$/;
const validFeatureId = /^(?!\.\.$)[A-Za-z0-9_.:-]{1,140}$/;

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

export function featuredReadingHref(event: WorkbenchFeatureEvent): string {
  const ref = event.canonical;
  return event.origin === 'briefing' && event.format === 'article' && ref &&
    /^\d{4}-\d{2}-\d{2}$/.test(ref.date) && validId.test(ref.id)
    ? storyHref(ref.date, ref, ref.kind === 'update')
    : featureHref(event.id);
}

export function aihotFeaturedOriginal(id?: string): string | undefined {
  const article = /^aihot-item-([A-Za-z0-9_-]{1,80})$/.exec(id ?? '');
  if (article) return `https://aihot.news/items/${article[1]}`;
  const event = /^aihot-([0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})$/i.exec(id ?? '');
  return event ? `https://aihot.news/story/${event[1]}` : undefined;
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

export function findReadingArticle(
  reading: ReadingEditionData | null | undefined,
  story: Story | null | undefined,
): ReadingArticle | undefined {
  if (!reading?.articles || !story) return undefined;
  const keys = [story.id, story.eventId, ...(story.aliases ?? [])].filter(
    (k): k is string => typeof k === 'string' && k.length > 0,
  );
  for (const key of keys) {
    if (reading.articles[key]) return reading.articles[key];
  }
  return undefined;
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
  return new Intl.DateTimeFormat('sv-SE', {
    timeZone: 'Asia/Shanghai',
    dateStyle: 'short',
  }).format(date);
}

export async function readJson<T>(path: string, signal?: AbortSignal): Promise<T | null> {
  try {
    const response = await fetch('./data/' + path + '?v=' + Date.now(), {
      cache: 'no-store',
      signal,
    });
    if (!response.ok) return null;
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
    return null;
  }
}

export async function readEditionIndex(signal?: AbortSignal): Promise<IssueMeta[]> {
  const list = await readJson<IssueMeta[]>('issues.json', signal);
  if (!Array.isArray(list) || !list[0]?.id || !list[0]?.cutoff) {
    throw new Error('报刊目录暂时无法读取');
  }
  return list;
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

async function readNewsPhotos(signal?: AbortSignal): Promise<NewsPhoto[]> {
  const catalog = await readJson<{ photos: NewsPhoto[] }>('workbench/photos.json', signal);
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
    readJson<IssueData>('issues/' + filename, signal),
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

export async function readWorkbenchFeatures(
  signal?: AbortSignal,
): Promise<WorkbenchFeaturesData | null> {
  const [data, photos] = await Promise.all([
    readJson<WorkbenchFeaturesData>('workbench/features.json', signal),
    readNewsPhotos(signal),
  ]);
  if (!data || !Array.isArray(data.events)) return null;
  return {
    aihotStatus: data.aihotStatus === 'available' || data.aihotStatus === 'unavailable' ? data.aihotStatus : undefined,
    updatedAt: typeof data.updatedAt === 'string' ? data.updatedAt : undefined,
    events: data.events.filter(
      (ev): ev is WorkbenchFeatureEvent =>
        Boolean(ev) && typeof ev.id === 'string' && typeof ev.title === 'string',
    ).map((event) => attachFeaturePhotos(event, photos)),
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
  );
  if (!data || !Array.isArray(data.brokers)) return null;
  return data;
}

export async function readEditionReading(
  date: string,
  signal?: AbortSignal,
): Promise<ReadingEditionData | null> {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) return null;
  const data = await readJson<ReadingEditionData>(
    'workbench/reading/' + encodeURIComponent(date) + '.json',
    signal,
  );
  if (!data || typeof data.articles !== 'object' || data.articles === null) return null;
  return data;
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
