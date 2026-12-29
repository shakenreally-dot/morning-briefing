import { useEffect, useMemo, useRef, useState, type MouseEvent } from 'react';
import { ArrowRight, ArrowUpRight, Bookmark, Check, ChevronDown, Flame, RefreshCw, Search, X } from 'lucide-react';
import { selectedHref } from '../utils/selected';
import '../styles/selected.css';
import { SelectedTimeline, type SelectedIndex } from './SelectedTimeline';
import { WorkbenchWordmark } from './WorkbenchWordmark';
import { SafeStoryPhoto, selectEditorialPhoto } from './SafeStoryPhoto';
import type {
  WorkbenchEventIndex,
  WorkbenchFeatureEvent,
  WorkbenchFeaturesData,
} from '../types/news';
import {
  extractBeijingDay,
  formatBeijingClock,
  formatFlexibleTime,
  formatMastheadDate,
} from '../utils/edition';
import { buildConciseAbstract } from '../utils/prose';
import {
  collectFeatureSources,
  editionHref,
  featuredEntryHref,
  hasFeatureMark,
  isAihotFeature,
} from '../utils/reading';

export interface FeaturedFilters {
  category: string;
  query: string;
  collapsedDays: string[];
  hotExpanded?: boolean;
}

interface WorkbenchHomeProps {
  selectedIndex?: SelectedIndex | null;
  data: WorkbenchFeaturesData | null;
  eventIndex?: WorkbenchEventIndex | null;
  loading: boolean;
  filters: FeaturedFilters;
  onFilterChange: (filters: FeaturedFilters) => void;
  savedFeatureIds: Set<string>;
  readFeatureIds?: Set<string>;
  onToggleSaveFeature?: (event: WorkbenchFeatureEvent) => void;
  onOpenFeature: (event: WorkbenchFeatureEvent) => void;
  onOpenBriefing: () => void;
  onRefresh: () => void;
}

interface TimelineSlot {
  slotKey: string;
  timeLabel: string;
  rawTime: string;
  timeBasisLabel?: string;
  items: WorkbenchFeatureEvent[];
}

function followLink(event: MouseEvent<HTMLAnchorElement>, action: () => void) {
  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  action();
}

const topicNames: Record<string, string> = {
  'ai-models': '模型',
  'ai-products': '产品',
  industry: '产业',
  paper: '论文',
  tip: '教程',
  opinion: '观点',
};

function topicOf(event: WorkbenchFeatureEvent): string {
  return (event.upstreamCategory && topicNames[event.upstreamCategory]) || event.category || '';
}

function feedTime(event: WorkbenchFeatureEvent): string {
  return event.timelineAt || event.publishedAt || event.updatedAt || '';
}

function feedTimeIsExact(event: WorkbenchFeatureEvent): boolean | undefined {
  if (
    event.timelineAt &&
    (event.timeBasis === 'timeline' || event.timeBasis === 'discovered') &&
    /[T ]\d{2}:\d{2}/.test(event.timelineAt)
  ) {
    return true;
  }
  return event.exactTime;
}

function selectedArticleTimes(event: WorkbenchFeatureEvent): string {
  const label = (time?: string) => {
    if (!time || !Number.isFinite(Date.parse(time))) return '';
    const clock = formatBeijingClock(time);
    return clock && extractBeijingDay(time) === extractBeijingDay(event.timelineAt)
      ? clock : formatFlexibleTime(time);
  };
  const published = label(event.exactTime === false ? event.publishedAt?.slice(0, 10) : event.publishedAt);
  const collected = label(event.itemTimelineAt);
  return [published && `原文发表 ${published}`, collected && `单篇收录 ${collected}`].filter(Boolean).join(' · ');
}

function timeBasisPrefix(basis?: string): string {
  if (basis === 'timeline' || basis === 'discovered') return '收录';
  if (basis === 'published') return '发表';
  return '';
}

function folioMeta(event: WorkbenchFeatureEvent, sourceCount: number): string {
  if (event.intraday) return '日间更新';
  if (event.selectedPage && event.format === 'article') return selectedArticleTimes(event) || 'AIHOT 精选';
  const basis = timeBasisPrefix(event.timeBasis);
  if (basis === '收录' && event.timelineAt && event.publishedAt && event.timelineAt !== event.publishedAt) {
    const time = formatFlexibleTime(event.exactTime === false ? event.publishedAt.slice(0, 10) : event.publishedAt);
    if (time) return `${basis} · 原文发表 ${time}`;
  }
  if (typeof event.reportCount === 'number' && event.reportCount > 1) return `${event.reportCount} 篇报道`;
  if (sourceCount > 1) return `${sourceCount} 个来源`;
  return basis ? `${isAihotFeature(event) ? 'AIHOT ' : ''}${basis}` : '精选';
}

function eventSearchBlob(event: WorkbenchFeatureEvent): string {
  const overview =
    typeof event.overview === 'string'
      ? event.overview
      : event.overview
        ? [event.overview.background, event.overview.recent, event.overview.current, event.overview.summary]
            .filter(Boolean)
            .join(' ')
        : '';
  return [
    event.title,
    event.sourceName,
    event.originalTitle,
    event.summary,
    event.reason,
    overview,
    event.category,
    topicOf(event),
    ...collectFeatureSources(event).map((source) => source.name),
  ]
    .filter(Boolean)
    .join(' ')
    .toLocaleLowerCase();
}

function feedTimestampMs(event: WorkbenchFeatureEvent): number {
  const raw = feedTime(event);
  if (!raw) return Number.NEGATIVE_INFINITY;
  if (/^\d{4}-\d{2}-\d{2}$/.test(raw.trim())) {
    const parsed = Date.parse(`${raw.trim()}T00:00:00+08:00`);
    return Number.isFinite(parsed) ? parsed : Number.NEGATIVE_INFINITY;
  }
  const parsed = Date.parse(raw);
  return Number.isFinite(parsed) ? parsed : Number.NEGATIVE_INFINITY;
}

/**
 * Curated timeline includes AIHOT articles (origin=aihot + format=article)
 * AND high-score intraday supplements (intraday=true),
 * excluding hot topic aggregates (format=event).
 * Inserted by real Beijing timestamp descending, preserving AIHOT feedOrder within the same time node.
 */
function collectCuratedTimeline(data: WorkbenchFeaturesData | null): WorkbenchFeatureEvent[] {
  const sync = data?.sync;
  const selected = new Set(sync?.selected);
  const recent = sync ? Date.parse(sync.timelineCheckedAt ?? sync.checkedAt) - 48 * 60 * 60 * 1000 : Infinity;
  const indexed = (data?.events ?? [])
    .filter((event) => {
      if (event.selectedPage) return event.format === 'article';
      if (data?.timelineComplete !== undefined && !event.intraday) return false;
      // Keep historical permalinks usable while omitting previews from the reading list.
      if (event.fullTextStatus !== 'complete' || !event.hasReaderFile || event.readerWithdrawn) return false;
      if (event.intraday === true && event.format !== 'event') return true;
      // Match the desk's 48-hour overlap. Older complete issues remain in the archive.
      if (sync && !selected.has(event.id) && feedTimestampMs(event) >= recent) return false;
      return (
        isAihotFeature(event) &&
        (event.format ? event.format === 'article' : !Number.isInteger(event.hotRank))
      );
    })
    .map((event, index) => ({
      event,
      index,
      day: extractBeijingDay(feedTime(event)),
      ts: feedTimestampMs(event),
      minuteKey: Math.floor(feedTimestampMs(event) / 60_000),
    }));

  indexed.sort((a, b) => {
    if (a.day !== b.day) {
      if (!a.day) return 1;
      if (!b.day) return -1;
      return b.day.localeCompare(a.day);
    }
    // Same Beijing minute: preserve AIHOT feedOrder ascending when both have it
    if (a.minuteKey === b.minuteKey) {
      const hasA = typeof a.event.feedOrder === 'number';
      const hasB = typeof b.event.feedOrder === 'number';
      if (hasA && hasB && a.event.feedOrder !== b.event.feedOrder) {
        return a.event.feedOrder! - b.event.feedOrder!;
      }
      if (hasA !== hasB) return hasA ? -1 : 1;
    }
    if (a.ts !== b.ts) {
      return b.ts - a.ts;
    }
    const hasA = typeof a.event.feedOrder === 'number';
    const hasB = typeof b.event.feedOrder === 'number';
    if (hasA && hasB && a.event.feedOrder !== b.event.feedOrder) {
      return a.event.feedOrder! - b.event.feedOrder!;
    }
    return a.index - b.index;
  });

  return indexed.map(({ event }) => event);
}

/**
 * Collect all AIHOT official hot-ranked items without truncation or intersection with briefing articles.
 * Supports both optional separated data.hotEvents[] and origin=aihot + hotRank inside data.events[].
 */
function collectHotRanking(data: WorkbenchFeaturesData | null): WorkbenchFeatureEvent[] {
  const byId = new Map<string, WorkbenchFeatureEvent>();
  const order = new Map<string, number>();
  let seq = 0;

  if (Array.isArray(data?.hotEvents) && data.hotEvents.length > 0) {
    for (const raw of data.hotEvents) {
      if (!raw?.id) continue;
      const ev = raw.origin ? raw : { ...raw, origin: 'aihot' };
      byId.set(ev.id, ev);
      order.set(ev.id, seq++);
    }
  }

  // A separate official list supersedes any ranks on older timeline cards.
  for (const ev of byId.size ? [] : data?.events ?? []) {
    if (!isAihotFeature(ev)) continue;
    if (!Number.isInteger(ev.hotRank) || (ev.hotRank ?? 0) <= 0) continue;
    const existing = byId.get(ev.id);
    if (!existing) {
      byId.set(ev.id, ev);
      order.set(ev.id, seq++);
    } else if (existing.hotRank === undefined) {
      byId.set(ev.id, { ...existing, hotRank: ev.hotRank, heat: existing.heat ?? ev.heat });
    }
  }

  return [...byId.values()].sort((a, b) => {
    const rankA = Number.isInteger(a.hotRank) ? a.hotRank! : Number.isInteger(a.rank) ? a.rank! : 9999;
    const rankB = Number.isInteger(b.hotRank) ? b.hotRank! : Number.isInteger(b.rank) ? b.rank! : 9999;
    if (rankA !== rankB) return rankA - rankB;
    return (order.get(a.id) ?? 0) - (order.get(b.id) ?? 0);
  });
}

export function WorkbenchHome({
  selectedIndex,
  data,
  eventIndex,
  loading,
  filters,
  onFilterChange,
  savedFeatureIds,
  readFeatureIds,
  onToggleSaveFeature,
  onOpenFeature,
  onOpenBriefing,
  onRefresh,
}: WorkbenchHomeProps) {
  const search = useRef<HTMLInputElement | null>(null);
  const [failedPhotos, setFailedPhotos] = useState<Set<string>>(() => new Set());

  // Strict AIHOT curated timeline (format=article only; hot format=event aggregates never mixed in)
  const curatedTimeline = useMemo(() => collectCuratedTimeline(data), [data]);

  // Official AIHOT hot list (HotTopics displays top 5 official items; all hot items remain searchable)
  const hotEvents = useMemo(() => collectHotRanking(data), [data]);
  const visibleHot = filters.hotExpanded ? hotEvents : hotEvents.slice(0, 5);
  const sync = data?.sync;
  const hasSelectedManifest = data?.timelineComplete !== undefined;
  const hotCheckedAt = sync?.hotCheckedAt ?? sync?.checkedAt;
  const hotDay = extractBeijingDay(hotCheckedAt);
  const hotClock = formatBeijingClock(hotCheckedAt);
  const hotLabel = hotDay && hotClock
    ? (selectedIndex || hasSelectedManifest ? '热榜同步于北京时间 ' : '热榜与精选时间轴同步于北京时间 ') + hotDay + ' ' + hotClock
    : '';
  const timelineCheckedAt = sync?.timelineCheckedAt ?? (hasSelectedManifest ? sync?.checkedAt : undefined);
  const timelineDay = extractBeijingDay(timelineCheckedAt);
  const timelineClock = formatBeijingClock(timelineCheckedAt);
  const timelinePartial = data?.timelineComplete === false;
  const timelineVerifiedCount = sync?.timelineVerifiedCount;

  // Combined deduplicated pool used when searching so separated hot events are searchable without duplicates.
  const searchablePool = useMemo(() => {
    const byId = new Map<string, WorkbenchFeatureEvent>();
    for (const ev of curatedTimeline) byId.set(ev.id, ev);
    for (const ev of hotEvents) {
      if (!byId.has(ev.id)) byId.set(ev.id, ev);
    }
    return [...byId.values()];
  }, [curatedTimeline, hotEvents]);

  const categories = useMemo(() => {
    const topics = curatedTimeline.map((event) => topicOf(event)).filter(Boolean);
    return [...new Set(topics)];
  }, [curatedTimeline]);

  const query = filters.query.toLocaleLowerCase().trim();
  const hasFilter = Boolean(filters.category || query);

  // Regular timeline strictly uses curated source order (feedOrder); search includes hot events deduplicated.
  const filtered = useMemo(() => {
    const base = query ? searchablePool : curatedTimeline;
    const terms = query ? query.split(/\s+/).filter(Boolean) : [];
    return base.filter((event) => {
      if (filters.category && ![event.category, topicOf(event)].includes(filters.category)) {
        return false;
      }
      if (!terms.length) return true;
      const blob = eventSearchBlob(event);
      return terms.every((word) => blob.includes(word));
    });
  }, [curatedTimeline, filters.category, query, searchablePool]);

  // Group by Beijing calendar date in source order, then group consecutive same-minute slots ("同一时刻可多卡").
  const dayGroups = useMemo(() => {
    const byDay = new Map<string, WorkbenchFeatureEvent[]>();
    for (const event of filtered) {
      const day = extractBeijingDay(feedTime(event));
      const list = byDay.get(day) ?? [];
      list.push(event);
      byDay.set(day, list);
    }

    return [...byDay.entries()].map(([day, entries]) => {
      const slots: TimelineSlot[] = [];
      for (const event of entries) {
        const raw = feedTime(event);
        const clock = formatBeijingClock(raw, feedTimeIsExact(event));
        const basisLabel = event.selectedPage && event.format === 'article' ? '列表' : timeBasisPrefix(event.timeBasis);
        const slotKey = `${clock || 'date-only'}-${basisLabel}`;
        const previous = slots[slots.length - 1];
        if (previous && previous.slotKey === slotKey) {
          previous.items.push(event);
        } else {
          slots.push({
            slotKey,
            timeLabel: clock,
            rawTime: raw,
            timeBasisLabel: basisLabel || undefined,
            items: [event],
          });
        }
      }
      return { day, count: entries.length, slots };
    });
  }, [filtered]);

  useEffect(() => {
    const handleShortcut = (event: KeyboardEvent) => {
      if (event.key !== '/' || event.metaKey || event.ctrlKey || event.altKey) return;
      if ((event.target as HTMLElement | null)?.closest('input,textarea,select,[contenteditable]')) return;
      event.preventDefault();
      search.current?.focus();
    };
    window.addEventListener('keydown', handleShortcut);
    return () => window.removeEventListener('keydown', handleShortcut);
  }, []);

  return (
    <div className="wb-shell wb-feed">
      <header className="wb-masthead">
        <div className="wb-masthead-row wb-top-safe-left">
          <h1 className="wb-display-mark" aria-label="Shaken Workbench">
            <WorkbenchWordmark />
          </h1>
          <a
            href={editionHref()}
            onClick={(event) => followLink(event, onOpenBriefing)}
            className="wb-feed-edition-link"
          >
            晨间简报 <ArrowRight size={16} aria-hidden="true" />
          </a>
        </div>
      </header>

      <main id="main" tabIndex={-1} className="wb-feed-main">
        <div className="wb-feed-tools">
          <div className="wb-feed-title-group">
            <h2 className="wb-feed-title">精选</h2>
            <span className="wb-feed-kicker">SHAKEN CURATED FOLIO</span>
          </div>
          <form role="search" className="wb-feed-search" onSubmit={(event) => event.preventDefault()}>
            <Search size={16} aria-hidden="true" />
            <input
              ref={search}
              type="search"
              aria-label="检索精选与热点标题、摘要或来源"
              placeholder="检索标题、摘要或来源"
              value={filters.query}
              onChange={(event) => onFilterChange({ ...filters, query: event.target.value })}
              onKeyDown={(event) => {
                if (event.key === 'Escape') {
                  if (filters.query) {
                    event.stopPropagation();
                    onFilterChange({ ...filters, query: '' });
                  } else {
                    search.current?.blur();
                  }
                }
              }}
            />
            {filters.query ? (
              <button
                type="button"
                aria-label="清空检索"
                onClick={() => {
                  onFilterChange({ ...filters, query: '' });
                  search.current?.focus();
                }}
              >
                <X size={15} />
              </button>
            ) : (
              <kbd aria-hidden="true">/</kbd>
            )}
          </form>
          <button type="button" className="wb-feed-refresh" onClick={onRefresh} aria-label="刷新精选">
            <RefreshCw size={16} />
          </button>
        </div>

        {categories.length > 1 && (
          <div className="wb-feed-categories" role="group" aria-label="按主题筛选精选">
            {['', ...categories].map((category) => (
              <button
                key={category}
                type="button"
                aria-pressed={filters.category === category}
                onClick={() => onFilterChange({ ...filters, category })}
              >
                {category || '全部'}
              </button>
            ))}
          </div>
        )}

        {data?.aihotStatus === 'unavailable' && (
          <p className="wb-feed-status" role="status">{selectedIndex ? '本站全文与热榜暂不可用。' : 'AIHOT 精选暂不可用。'}</p>
        )}

        {!hasFilter && hotEvents.length > 0 && (
          <section aria-labelledby="wb-hot-heading" className="wb-hot">
            <div className="wb-hot-head">
              <div className="wb-hot-title-wrap">
                <Flame size={15} className="wb-hot-icon" aria-hidden="true" />
                <h2 id="wb-hot-heading">当前热点</h2>
                {hotLabel ? (
                  <time className="wb-hot-count wb-sync-time" dateTime={hotCheckedAt}
                    title={hotLabel} aria-label={hotLabel}>
                    {hotDay.slice(5).replace('-', '/')} {hotClock} 同步
                  </time>
                ) : (
                  <span className="wb-hot-count">官方 {hotEvents.length} 项</span>
                )}
              </div>
              <a href="https://aihot.news/hot" target="_blank" rel="noreferrer">
                <span>AIHOT<span className="wb-hot-source-label"> 热点榜</span></span>
                <ArrowUpRight size={13} aria-hidden="true" />
              </a>
            </div>
            <ol id="wb-hot-list" className="wb-hot-list">
              {visibleHot.map((event) => {
                const rankValue = Number.isInteger(event.hotRank) ? event.hotRank : event.rank;
                const isTopThree = typeof rankValue === 'number' && rankValue <= 3;
                const saved = hasFeatureMark(savedFeatureIds, event);
                return (
                  <li key={event.id}>
                    <a
                      data-selected-id={event.selectedPage ? event.id : undefined}
                      href={event.selectedPage ? selectedHref(event) : featuredEntryHref(event, eventIndex)}
                      target={event.selectedPage && !event.hasReaderFile ? '_blank' : undefined}
                      rel="noopener noreferrer"
                      onClick={event.selectedPage && !event.hasReaderFile ? undefined : (click) => followLink(click, () => onOpenFeature(event))}
                      className="wb-hot-item"
                    >
                      <span
                        className={`wb-hot-rank${isTopThree ? ' is-top' : ''}`}
                        aria-label={rankValue !== undefined ? `AIHOT 第 ${rankValue} 名` : 'AIHOT 热点'}
                      >
                        {rankValue !== undefined ? `#${rankValue}` : '·'}
                      </span>
                      <span className="wb-hot-text">{event.title}
                        {event.selectedPage && !event.hasReaderFile && <small className="wb-selected-pending">详情待补 · AIHOT ↗</small>}
                      </span>
                      <span className="wb-hot-trail">
                        {typeof event.heat === 'number' && (
                          <span className="wb-hot-heat">{event.heat} 热度</span>
                        )}
                        {saved && <Bookmark size={12} fill="currentColor" aria-label="已收藏" />}
                        <ArrowRight size={13} className="wb-hot-arrow" aria-hidden="true" />
                      </span>
                    </a>
                  </li>
                );
              })}
            </ol>
            {hotEvents.length > 5 && (
              <button type="button" className="wb-hot-toggle" aria-controls="wb-hot-list"
                aria-expanded={Boolean(filters.hotExpanded)}
                onClick={() => onFilterChange({ ...filters, hotExpanded: !filters.hotExpanded })}>
                {filters.hotExpanded ? '收起榜单' : `展开其余 ${hotEvents.length - 5} 条`}
                <ChevronDown size={15} aria-hidden="true" />
              </button>
            )}
          </section>
        )}

        {selectedIndex && !filters.category && (
          <SelectedTimeline index={selectedIndex} query={query}
            events={data?.events ?? []} />
        )}
        <section aria-label={selectedIndex ? '本站全文与盘中' : '精选时间轴'} className="wb-news-flow">
          {((timelineDay && timelineClock) || timelinePartial) && (
            <p className="wb-selected-note" role={timelinePartial ? 'status' : undefined}>
              {timelineDay && timelineClock && (
                <time className="wb-sync-time" dateTime={timelineCheckedAt}
                  title={`精选时间轴同步于北京时间 ${timelineDay} ${timelineClock}`}>
                  精选时间轴 {timelineDay.slice(5).replace('-', '/')} {timelineClock} 同步
                </time>
              )}
              {timelinePartial && (
                <>{timelineDay && timelineClock && ' · '}
                  {timelineVerifiedCount ? `已核对前 ${timelineVerifiedCount} 条，较早内容待核对`
                    : '时间轴未能完整载入，较早内容待核对'}
                </>
              )}
            </p>
          )}
          {loading && !data ? (
            <p role="status" className="wb-feed-status">正在载入精选…</p>
          ) : !data ? (
            <p role="status" className="wb-feed-status">
              {selectedIndex ? '本站全文暂时无法载入。' : '精选暂时无法载入。'}<button type="button" onClick={onRefresh}>重新载入</button>
            </p>
          ) : dayGroups.length === 0 ? (
            <p role="status" className="wb-feed-status">
              {hasFilter ? '没有符合条件的精选或热点。' : '暂无精选。'}
            </p>
          ) : (
            dayGroups.map(({ day, count, slots }) => {
              const collapsed = filters.collapsedDays.includes(day);
              const groupId = `feed-day-${day || 'unknown'}`;
              return (
                <section key={day || 'unknown'} className="wb-day-section" aria-labelledby={`${groupId}-heading`}>
                  <h2 id={`${groupId}-heading`} className="wb-feed-day">
                    <button
                      type="button"
                      aria-expanded={!collapsed}
                      aria-controls={groupId}
                      onClick={() =>
                        onFilterChange({
                          ...filters,
                          collapsedDays: collapsed
                            ? filters.collapsedDays.filter((date) => date !== day)
                            : [...filters.collapsedDays, day],
                        })
                      }
                    >
                      <span className="wb-feed-day-label">
                        {day ? formatMastheadDate(day) : '未标注日期'}
                      </span>
                      <small>
                        {count} 条 {collapsed ? '＋' : '－'}
                      </small>
                    </button>
                  </h2>

                  <ol id={groupId} hidden={collapsed} className="wb-timeline-stream">
                    {slots.map((slot, slotIdx) => {
                      const isMulti = slot.items.length > 1;
                      return (
                        <li
                          key={`${day}-${slot.slotKey}-${slotIdx}`}
                          className="wb-tl-slot"
                          data-multi={isMulti ? 'true' : undefined}
                        >
                          <div className="wb-tl-axis">
                            {slot.timeLabel ? (
                              <div className="wb-tl-stamp">
                                <time
                                  dateTime={slot.rawTime}
                                  className="wb-tl-time"
                                  title={
                                    slot.timeBasisLabel === '列表'
                                      ? `AIHOT 列表时间（北京时间 ${slot.timeLabel}）`
                                      : slot.timeBasisLabel
                                        ? `${slot.timeBasisLabel}于北京时间 ${slot.timeLabel}`
                                        : `北京时间 ${slot.timeLabel}`
                                  }
                                >
                                  {slot.timeLabel}
                                </time>
                                {slot.timeBasisLabel && (
                                  <span className="wb-tl-basis">{slot.timeBasisLabel}</span>
                                )}
                              </div>
                            ) : (
                              <span className="wb-tl-time is-date-only" aria-label="仅标注日期">
                                当日
                              </span>
                            )}
                            <span className="wb-tl-node" aria-hidden="true" />
                          </div>

                          <div className={`wb-tl-cards${isMulti ? ' is-multi' : ' is-single'}`}>
                            {slot.items.map((event) => {
                              const pending = event.selectedPage && !event.hasReaderFile;
                              const href = event.selectedPage ? selectedHref(event) : featuredEntryHref(event, eventIndex);
                              const reason = event.reason?.trim();
                              const showReason =
                                Boolean(reason) &&
                                reason !== event.title &&
                                reason !== event.summary &&
                                reason !== 'AIHOT 精选事件';
                              const sources = collectFeatureSources(event).filter(
                                ({ name }) => name.toUpperCase() !== 'AIHOT',
                              );
                              const primarySource = event.sourceName || sources[0]?.name || event.attribution?.name;
                              const topic = topicOf(event);
                              const isSpecial = event.format === 'event';
                              const rawPhoto = selectEditorialPhoto(event.media, 'feed');
                              const photo = rawPhoto && !failedPhotos.has(rawPhoto.src) ? rawPhoto : undefined;
                              const saved = hasFeatureMark(savedFeatureIds, event);
                              const isRead = readFeatureIds ? hasFeatureMark(readFeatureIds, event) : false;
                              const summaryText = event.selectedPage ? event.summary : buildConciseAbstract(event.summary, {
                                title: event.title,
                                maxChars: 175,
                                maxSentences: 3,
                              });

                              return (
                                <article
                                  key={event.id}
                                  data-selected-id={event.selectedPage ? event.id : undefined}
                                  className={`wb-folio-card wb-stretched-card${isRead ? ' is-read' : ''}${photo ? ' has-photo' : ''}`}
                                >
                                  <header className="wb-folio-head">
                                    <div className="wb-folio-meta">
                                      {primarySource && (
                                        <span className="wb-folio-source">{primarySource}</span>
                                      )}
                                      {topic && <span className="wb-folio-tag">{topic}</span>}
                                      {isSpecial && <span className="wb-folio-badge">专题</span>}
                                      {Number.isInteger(event.hotRank) && (
                                        <span className="wb-folio-hot-pill">热 #{event.hotRank}</span>
                                      )}
                                    </div>
                                    <div className="wb-folio-actions wb-card-control">
                                      {isRead && (
                                        <span className="wb-folio-read" aria-label="已读">
                                          <Check size={12} aria-hidden="true" />
                                        </span>
                                      )}
                                      {onToggleSaveFeature ? (
                                        <button
                                          type="button"
                                          className={`wb-folio-bookmark${saved ? ' is-saved' : ''}`}
                                          aria-pressed={saved}
                                          aria-label={saved ? '取消收藏' : '收藏'}
                                          onClick={() => onToggleSaveFeature(event)}
                                        >
                                          <Bookmark size={14} fill={saved ? 'currentColor' : 'none'} aria-hidden="true" />
                                        </button>
                                      ) : saved ? (
                                        <Bookmark size={13} fill="currentColor" aria-label="已收藏" className="wb-folio-saved-icon" />
                                      ) : null}
                                    </div>
                                  </header>

                                  <div className="wb-folio-body">
                                    <div className="wb-folio-copy">
                                      <h3>
                                        <a
                                          href={href}
                                          className="wb-stretched-link"
                                          target={pending ? '_blank' : undefined}
                                          rel="noopener noreferrer"
                                          onClick={pending ? undefined : (click) => followLink(click, () => onOpenFeature(event))}
                                        >
                                          {event.title}
                                          {pending && <span className="sr-only">详情待补，直接前往 AIHOT</span>}
                                        </a>
                                      </h3>
                                      {summaryText && (
                                        <p className="wb-folio-summary">{summaryText}</p>
                                      )}
                                    </div>
                                    {photo && (
                                      <SafeStoryPhoto
                                        photo={photo}
                                        className="wb-folio-photo"
                                        aspectClassName="aspect-[16/9]"
                                        card
                                        compactCredit
                                        onAvailabilityChange={(available) => {
                                          if (!available) {
                                            setFailedPhotos((prev) => {
                                              if (prev.has(photo.src)) return prev;
                                              const next = new Set(prev);
                                              next.add(photo.src);
                                              return next;
                                            });
                                          }
                                        }}
                                      />
                                    )}
                                  </div>

                                  {showReason && (
                                    <p className="wb-folio-reason">
                                      <strong>{event.selectedPage ? '推荐理由' : '编选注'}</strong>
                                      <span>{reason}</span>
                                    </p>
                                  )}

                                  <footer className="wb-folio-foot">
                                    <span className="wb-folio-foot-meta">
                                      {folioMeta(event, sources.length)}
                                    </span>
                                    <span className="wb-folio-open" aria-hidden="true">
                                      {pending ? '详情待补 · AIHOT ↗' : <>阅读 <ArrowRight size={13} /></>}
                                    </span>
                                  </footer>
                                </article>
                              );
                            })}
                          </div>
                        </li>
                      );
                    })}
                  </ol>
                </section>
              );
            })
          )}
        </section>
      </main>
    </div>
  );
}
