import type { EditionUpdates, IssueData, IssueMeta, Story, StorySource } from '../types/news';

export interface ReadingRoute {
  kind: 'edition' | 'story' | 'update';
  edition?: string;
  id?: string;
}

export interface EditionBundle {
  issue: IssueData;
  raw: IssueData;
}

const validId = /^[A-Za-z0-9_-]{1,100}$/;

export function readRoute(): ReadingRoute {
  const hash = window.location.hash.slice(1);
  const query = new URLSearchParams(window.location.search);
  try {
    const [kind, first, second] = hash.split('/').map(decodeURIComponent);
    if ((kind === 'story' || kind === 'update') && first && validId.test(first)) {
      if (second && validId.test(second)) return { kind, edition: first, id: second };
      if (kind === 'story' && !second) return { kind, id: first };
    }
    if ((kind === 'issue' || kind === 'edition') && first && validId.test(first) && !second) {
      return { kind: 'edition', edition: first };
    }
    const legacyId = /^(?:story[-=]|event[-=])([A-Za-z0-9_-]+)$/.exec(hash)?.[1]
      ?? query.get('story');
    const legacyIssue = query.get('issue') ?? '';
    if (legacyId && validId.test(legacyId)) {
      return { kind: 'story', id: legacyId, edition: validId.test(legacyIssue) ? legacyIssue : undefined };
    }
    if (validId.test(legacyIssue)) return { kind: 'edition', edition: legacyIssue };
  } catch {
    // Invalid percent-encoding returns to the edition.
  }
  return { kind: 'edition' };
}

export function editionHref(edition?: string): string {
  return edition ? '#issue/' + encodeURIComponent(edition) : '#';
}

export function storyHref(edition: string, story: Pick<Story, 'id'>, update = false): string {
  return (update ? '#update/' : '#story/') + encodeURIComponent(edition) + '/' + encodeURIComponent(story.id);
}

export function findMorningRedirect(updates: EditionUpdates | null, id: string) {
  const target = updates?.redirects?.[id];
  if (typeof target?.id !== 'string' || typeof target.date !== 'string'
    || !validId.test(target.id) || !/^\d{4}-\d{2}-\d{2}$/.test(target.date)) return undefined;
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

export function findStory(events: Story[], key: string): Story | undefined {
  return events.find((story) => story.id === key || story.aliases?.includes(key))
    ?? events.find((story) => story.eventId === key);
}

export function safeLink(value?: string): string | undefined {
  if (!value) return undefined;
  try {
    const url = new URL(value);
    if (url.protocol === 'https:' || url.protocol === 'http:') return url.href;
  } catch {
    return undefined;
  }
}

function sourceKey(value: string): string {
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
    const key = sourceKey(url);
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
  return storySources(story, [story.id, ...(story.aliases ?? [])].flatMap((key) => additions?.[key] ?? []));
}

export function countMedia(sources: StorySource[]): number {
  const secondLevel = /^(?:co|com|org|net|gov|ac)\.[a-z]{2}$/;
  return new Set(sources.map(({ url }) => {
    const parts = new URL(url).hostname.split('.');
    const suffix = parts.slice(-2).join('.');
    return parts.length > 2 && secondLevel.test(suffix) ? parts.slice(-3).join('.') : suffix;
  })).size;
}

export function shanghaiDate(): string {
  return new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai', dateStyle: 'short' }).format(new Date());
}

async function readJson<T>(path: string, signal?: AbortSignal): Promise<T | null> {
  const response = await fetch('./data/' + path + '?v=' + Date.now(), { cache: 'no-store', signal });
  if (!response.ok) return null;
  return response.json() as Promise<T>;
}

export async function readEditionIndex(signal?: AbortSignal): Promise<IssueMeta[]> {
  const list = await readJson<IssueMeta[]>('issues.json', signal);
  if (!Array.isArray(list) || !list[0]?.id || !list[0]?.cutoff) {
    throw new Error('报刊目录暂时无法读取');
  }
  return list;
}

function validIssue(value: IssueData | null, id: string): value is IssueData {
  return value?.id === id
    && Array.isArray(value.events)
    && value.events.length === value.storyCount;
}

export async function readEdition(id: string, signal?: AbortSignal): Promise<EditionBundle> {
  const filename = encodeURIComponent(id) + '.json';
  const [raw, editorial] = await Promise.all([
    readJson<IssueData>('issues/' + filename, signal),
    readJson<IssueData>('editorial/' + filename, signal).catch(() => null),
  ]);
  if (!validIssue(raw, id)) throw new Error('本期正文暂时无法读取');
  if (!validIssue(editorial, id) || editorial.cutoff !== raw.cutoff || editorial.issueNumber !== raw.issueNumber) {
    return { issue: raw, raw };
  }
  return { issue: editorial, raw };
}

export async function readUpdates(date: string, signal?: AbortSignal): Promise<EditionUpdates | null> {
  try {
    const data = await readJson<EditionUpdates>('updates/' + encodeURIComponent(date) + '.json', signal);
    return data?.date === date && Array.isArray(data.events) ? data : null;
  } catch {
    return null;
  }
}

export async function readBoard<T>(name: 'market' | 'arena'): Promise<T | null> {
  return readJson<T>(name + '.json').catch(() => null);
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
