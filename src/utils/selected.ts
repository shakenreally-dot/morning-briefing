import type { AihotPage, AihotStoryDetail, WorkbenchEventDetail, WorkbenchFeatureEvent, WorkbenchFeaturesData, WorkbenchSelectionStatus } from '../types/news';
import { eventHref, featureHref, readJson, readWorkbenchFeatures } from './reading';

type Card = WorkbenchFeatureEvent;
type Manifest = WorkbenchSelectionStatus & { events: Card[]; hotEvents: Card[]; timelineComplete: boolean };
const root = 'workbench/selected/';

function validTimestamp(value: unknown): boolean {
  return typeof value === 'string' && Number.isFinite(Date.parse(value));
}

function validItemTime(value: unknown, checkedAt: string): boolean {
  if (typeof value !== 'string') return false;
  // Keep this profile in sync with selected_sync.valid_item_time. Date.parse
  // alone normalizes February 30 and 24:00, and drops sub-millisecond digits.
  const iso = /^(\d{4}-\d\d-\d\d)T(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:\.\d{1,6})?)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)$/;
  const match = iso.exec(value);
  if (!match || value.startsWith('0000-')) return false;
  const date = new Date(match[1] + 'T00:00:00Z');
  if (!Number.isFinite(date.valueOf()) || date.toISOString().slice(0, 10) !== match[1]) return false;
  const instant = new Date(value);
  if (!Number.isFinite(instant.valueOf()) || instant.getUTCFullYear() < 1 || instant.getUTCFullYear() > 9999) return false;
  const limit = Date.parse(checkedAt);
  const micros = (s: string) => (s.match(/\.(\d+)/)?.[1] || '').padEnd(6, '0').slice(3, 6);
  return instant.valueOf() < limit || (instant.valueOf() === limit && micros(value) <= micros(checkedAt));
}

export function validSelection(value: unknown): value is Manifest {
  const data = value as Manifest;
  if (!data || !validTimestamp(data.checkedAt) || typeof data.timelineComplete !== 'boolean' ||
      !Array.isArray(data.events) || !Array.isArray(data.hotEvents) || !data.events.length || !data.hotEvents.length) return false;
  if ([data.hotCheckedAt, data.timelineCheckedAt].some(at => at !== undefined &&
      (!validTimestamp(at) || !/T\d{2}:\d{2}.*(?:Z|[+-]\d{2}:\d{2})$/.test(at)))) return false;
  const verifiedCount = data.timelineVerifiedCount;
  if (verifiedCount !== undefined &&
      (!Number.isSafeInteger(verifiedCount) || verifiedCount < 0 || verifiedCount > data.events.length)) return false;
  const seen = new Set<string>();
  const valid = (card: Card, story: boolean) => {
    const prefix = story ? 'aihot-' : 'aihot-item-';
    if (!card || typeof card.id !== 'string' || !card.id.startsWith(prefix) || seen.has(card.id) ||
      card.format !== (story ? 'event' : 'article') || card.origin !== 'aihot' ||
      typeof card.title !== 'string' || !card.title.trim() || typeof card.hasReaderFile !== 'boolean' ||
      (card.hasReaderFile && !/^[a-f0-9]{64}$/.test(card.readerSourceVersion || ''))) return false;
    if (card.itemTimelineAt !== undefined && (story || !validItemTime(card.itemTimelineAt, data.checkedAt))) return false;
    seen.add(card.id);
    const key = card.id.slice(prefix.length);
    return /^[a-zA-Z0-9_-]{1,80}$/.test(key) &&
      card.sourceUrl === 'https://aihot.news/' + (story ? 'story/' : 'items/') + key;
  };
  return data.hotEvents.every((card,i) => valid(card,true) && card.hotRank === i+1 &&
      Number.isSafeInteger(card.heat) && card.heat! >= 0) &&
    data.events.every(card => valid(card,false) && Number.isFinite(Date.parse(card.timelineAt || '')) &&
      [card.sourceName, card.category, card.summary].every(value => typeof value === 'string'));
}

export function mergeSelection(data: Manifest, archive: WorkbenchFeaturesData | null): WorkbenchFeaturesData {
  const mark = (card: Card): Card => ({ ...card, selectedPage: true });
  const items = data.events.map(mark);
  const hotEvents = data.hotEvents.map(mark);
  const selected = items.map(card => card.id);
  const ranked = hotEvents.map(card => card.id);
  const current = new Set([...selected,...ranked]);
  const legacy = archive?.events.filter(card => !current.has(card.id)) ?? [];
  return { aihotStatus:'available', events:[...items,...legacy], hotEvents, timelineComplete:data.timelineComplete,
    sync:{
      checkedAt:data.checkedAt, hotCheckedAt:data.hotCheckedAt, timelineCheckedAt:data.timelineCheckedAt,
      timelineVerifiedCount:data.timelineVerifiedCount, selected, ranked,
    } };
}

export async function readSelection(signal?: AbortSignal, earliest = 0) {
  const [selection, archive] = await Promise.all([
    readJson<unknown>(root+'manifest.json',signal,true),
    readWorkbenchFeatures(signal),
  ]);
  if (validSelection(selection) && Date.parse(selection.checkedAt) >= earliest) return mergeSelection(selection,archive);
  return archive?.sync && Date.parse(archive.sync.checkedAt) >= earliest ? archive : null;
}

export function selectedHref(card: Card) {
  if (!card.hasReaderFile) return card.sourceUrl!;
  return card.format === 'event' ? eventHref(card.id) : featureHref(card.id);
}

export async function selectedStory(card: Card, signal?: AbortSignal): Promise<WorkbenchEventDetail | null> {
  if (!card.hasReaderFile) return null;
  const key = card.id.slice('aihot-'.length);
  const file = await readJson<{id:string; readerSourceVersion:string; storyDetail:AihotStoryDetail}>(
    root+'story/'+key+'.json',signal,true);
  if (!file || file.id !== card.id || file.readerSourceVersion !== card.readerSourceVersion ||
      file.storyDetail?.publicId !== key || !file.storyDetail.title) return null;
  return {id:card.id, title:file.storyDetail.title, storyDetail:file.storyDetail, sourceUrl:card.sourceUrl, reports:[]};
}

export async function selectedArticle(card: Card, signal?: AbortSignal): Promise<Card | null> {
  if (!card.hasReaderFile) return null;
  const key = card.id.slice('aihot-item-'.length);
  const file = await readJson<{id:string; readerSourceVersion:string; aihotPage:AihotPage}>(
    root+'items/'+key+'.json',signal,true);
  if (!file || file.id !== card.id || file.readerSourceVersion !== card.readerSourceVersion ||
      !file.aihotPage?.title || !Array.isArray(file.aihotPage.sections)) return null;
  return {...card, title:file.aihotPage.title, aihotPage:file.aihotPage, originalUrl:file.aihotPage.source?.url,
    fullTextStatus:'aihot-page'};
}
