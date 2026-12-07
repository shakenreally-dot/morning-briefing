import { useEffect, useRef, type MouseEvent } from 'react';
import { ArrowRight, Bookmark, RefreshCw, Search, X } from 'lucide-react';
import { BrandMark } from './BrandMark';
import { SafeStoryPhoto, selectEditorialPhoto } from './SafeStoryPhoto';
import type { WorkbenchFeatureEvent, WorkbenchFeaturesData } from '../types/news';
import { formatMastheadDate, formatStoryTime } from '../utils/edition';
import { collectFeatureSources, editionHref, featuredReadingHref, hasFeatureMark, shanghaiDate } from '../utils/reading';

export interface FeaturedFilters {
  category: string;
  query: string;
  collapsedDays: string[];
}

interface WorkbenchHomeProps {
  data: WorkbenchFeaturesData | null;
  loading: boolean;
  filters: FeaturedFilters;
  onFilterChange: (filters: FeaturedFilters) => void;
  savedFeatureIds: Set<string>;
  onOpenFeature: (event: WorkbenchFeatureEvent) => void;
  onOpenBriefing: () => void;
  onRefresh: () => void;
}

function followLink(event: MouseEvent<HTMLAnchorElement>, action: () => void) {
  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  action();
}

const topicNames: Record<string, string> = {
  'ai-models': '模型', 'ai-products': '产品', industry: '产业', paper: '论文', tip: '教程', opinion: '观点',
};

function topicOf(event: WorkbenchFeatureEvent) {
  return (event.upstreamCategory && topicNames[event.upstreamCategory]) || event.category || '';
}

function feedTime(event: WorkbenchFeatureEvent) {
  return event.updatedAt || event.publishedAt || '';
}

export function WorkbenchHome({
  data,
  loading,
  filters,
  onFilterChange,
  savedFeatureIds,
  onOpenFeature,
  onOpenBriefing,
  onRefresh,
}: WorkbenchHomeProps) {
  const search = useRef<HTMLInputElement | null>(null);
  const events = data?.events ?? [];
  const categories = [...new Set(events.flatMap((event) => {
    const category = event.category || '';
    const topic = topicOf(event);
    return [category, topic].filter(Boolean);
  }))];
  const query = filters.query.toLocaleLowerCase().trim();
  const filtered = events.filter((event) => {
    if (filters.category && ![event.category, topicOf(event)].includes(filters.category)) return false;
    if (!query) return true;
    const searchable = [event.title, event.summary, ...collectFeatureSources(event).map((source) => source.name)]
      .filter(Boolean).join(' ').toLocaleLowerCase();
    return query.split(/\s+/).every((word) => searchable.includes(word));
  }).sort((a, b) => feedTime(b).localeCompare(feedTime(a)));
  const byDate = new Map<string, WorkbenchFeatureEvent[]>();
  for (const event of filtered) {
    const raw = feedTime(event);
    const date = new Date(raw);
    const day = !raw || Number.isNaN(date.valueOf()) ? '' : shanghaiDate(date);
    const group = byDate.get(day) ?? [];
    group.push(event);
    byDate.set(day, group);
  }
  const hasFilter = Boolean(filters.category || query);
  const hot = events.filter((event) => Number.isInteger(event.hotRank))
    .sort((a, b) => a.hotRank! - b.hotRank!).slice(0, 5);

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
            <BrandMark size={42} />
            <span><strong>Shaken</strong><small>Workbench</small></span>
          </h1>
          <a href={editionHref()} onClick={(event) => followLink(event, onOpenBriefing)} className="wb-feed-edition-link">
            晨间简报 <ArrowRight size={16} aria-hidden="true" />
          </a>
        </div>
      </header>

      <main id="main" tabIndex={-1} className="wb-feed-main">
        <div className="wb-feed-tools">
          <h2 className="wb-feed-title">精选</h2>
          <form role="search" className="wb-feed-search" onSubmit={(event) => event.preventDefault()}>
            <Search size={16} aria-hidden="true" />
            <input
              ref={search}
              type="search"
              aria-label="检索精选标题、摘要或来源"
              placeholder="检索标题、摘要或来源"
              value={filters.query}
              onChange={(event) => onFilterChange({ ...filters, query: event.target.value })}
            />
            {filters.query ? (
              <button
                type="button"
                aria-label="清空检索"
                onClick={() => {
                  onFilterChange({ ...filters, query: '' });
                  search.current?.focus();
                }}
              ><X size={15} /></button>
            ) : <kbd aria-hidden="true">/</kbd>}
          </form>
          <button type="button" className="wb-feed-refresh" onClick={onRefresh} aria-label="刷新精选">
            <RefreshCw size={16} />
          </button>
        </div>
        {categories.length > 1 && (
          <div className="wb-feed-categories" role="group" aria-label="按主题筛选精选">
            {['', ...categories].map((category) => (
              <button key={category} type="button" aria-pressed={filters.category === category}
                onClick={() => onFilterChange({ ...filters, category })}>
                {category || '全部'}
              </button>
            ))}
          </div>
        )}

        {data?.aihotStatus === 'unavailable' && <p className="wb-feed-status" role="status">AIHOT 精选暂不可用。</p>}

        {!hasFilter && hot.length > 0 && (
          <section aria-labelledby="wb-hot-heading" className="wb-hot">
            <div className="wb-hot-head">
              <h2 id="wb-hot-heading">当前热点</h2>
              <a href="https://aihot.news/hot" target="_blank" rel="noreferrer">AIHOT 热点榜 <ArrowRight size={13} aria-hidden="true" /></a>
            </div>
            <ol>
              {hot.map((event) => (
                <li key={event.id}>
                  <a href={featuredReadingHref(event)} onClick={(click) => followLink(click, () => onOpenFeature(event))}>
                    <span className="wb-hot-rank" aria-label={`AIHOT 第 ${event.hotRank} 名`}>{event.hotRank}</span>
                    <span>{event.title}</span>
                    {typeof event.heat === 'number' && <span className="wb-hot-heat">{event.heat} 热度</span>}
                  </a>
                </li>
              ))}
            </ol>
          </section>
        )}

        <section aria-label="精选新闻流" className="wb-news-flow">
          {loading && !data ? (
            <p role="status" className="wb-feed-status">正在载入精选…</p>
          ) : filtered.length === 0 ? (
            <p role="status" className="wb-feed-status">{hasFilter ? '没有符合条件的精选。' : data ? '暂无精选。' : '暂时无法载入精选。'}</p>
          ) : [...byDate].map(([day, entries]) => {
            const collapsed = filters.collapsedDays.includes(day);
            const groupId = `feed-day-${day || 'unknown'}`;
            return (
              <section key={day} aria-labelledby={`${groupId}-heading`}>
                <h2 id={`${groupId}-heading`} className="wb-feed-day">
                  <button type="button" aria-expanded={!collapsed} aria-controls={groupId}
                    onClick={() => onFilterChange({
                      ...filters,
                      collapsedDays: collapsed ? filters.collapsedDays.filter((date) => date !== day)
                        : [...filters.collapsedDays, day],
                    })}>
                    <span>{day ? formatMastheadDate(day) : '未标注日期'}</span><small>{entries.length} 条 {collapsed ? '＋' : '－'}</small>
                  </button>
                </h2>
                <ol id={groupId} hidden={collapsed}>
                  {entries.map((event) => {
                    const href = featuredReadingHref(event);
                    const reason = event.reason?.trim();
                    const sources = collectFeatureSources(event).filter(({ name }) => name.toUpperCase() !== 'AIHOT');
                    const source = sources[0]?.name || event.attribution?.name;
                    const at = feedTime(event);
                    const photo = selectEditorialPhoto(event.media, 'feed');
                    return (
                      <li key={event.id}>
                        <article className="wb-flow-story">
                          <div className="wb-flow-copy">
                            <div className="wb-meta-line">
                              {source && <span>{source}</span>}
                              {at && <time dateTime={at}>{formatStoryTime(at, event.exactTime !== false).replace('北京时间 ', '')}</time>}
                              {topicOf(event) && <span>{topicOf(event)}</span>}
                              {(event.format === 'event' || (!event.format && (event.timeline?.length ?? 0) > 1)) && <span>专题</span>}
                              {event.origin === 'aihot' && <span>AIHOT</span>}
                              {hasFeatureMark(savedFeatureIds, event) && <Bookmark size={13} fill="currentColor" aria-label="已收藏" />}
                            </div>
                            <h3><a href={href} onClick={(click) => followLink(click, () => onOpenFeature(event))}>{event.title}</a></h3>
                            {event.summary && event.summary !== event.title && <p className="wb-flow-summary">{event.summary}</p>}
                            {reason && reason !== event.title && reason !== event.summary && reason !== 'AIHOT 精选事件' &&
                              <p className="wb-flow-reason"><strong>推荐理由</strong>{reason}</p>}
                          </div>
                          {photo && <SafeStoryPhoto photo={photo} className="wb-flow-photo" />}
                        </article>
                      </li>
                    );
                  })}
                </ol>
              </section>
            );
          })}
        </section>
      </main>
    </div>
  );
}
