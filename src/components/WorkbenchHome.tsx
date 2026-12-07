import { useState, type MouseEvent } from 'react';
import { ArrowRight, ArrowUpRight, Bookmark, RefreshCw, Search } from 'lucide-react';
import type { WorkbenchFeatureEvent, WorkbenchFeaturesData } from '../types/news';
import { formatFlexibleTime } from '../utils/edition';
import {
  collectFeatureSources,
  editionHref,
  featureHref,
  hasFeatureMark,
} from '../utils/reading';

interface WorkbenchHomeProps {
  data: WorkbenchFeaturesData | null;
  loading: boolean;
  savedFeatureIds: Set<string>;
  onOpenFeature: (event: WorkbenchFeatureEvent) => void;
  onOpenBriefing: () => void;
  onOpenSearch: () => void;
  onRefresh: () => void;
}

function followLink(e: MouseEvent<HTMLAnchorElement>, action: () => void) {
  if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  action();
}

function FeatureMeta({
  event,
  saved,
}: {
  event: WorkbenchFeatureEvent;
  saved: boolean;
}) {
  const isAihot = event.origin?.toLowerCase() === 'aihot' || event.attribution?.name?.toUpperCase() === 'AIHOT';
  const origin = isAihot ? 'AIHOT 综述' : event.origin === 'briefing' ? '晨间简报采编' : event.attribution?.name;
  const sampleNames = [...new Set(collectFeatureSources(event)
    .map((source) => source.name)
    .filter((name) => !isAihot || name.toUpperCase() !== 'AIHOT'))].slice(0, 2);
  const timeText = formatFlexibleTime(event.updatedAt);

  return (
    <div className="wb-meta-line">
      {origin && (
        <span className="font-medium text-[var(--ink-strong)]">{origin}</span>
      )}
      {timeText && <time dateTime={event.updatedAt}>{timeText}</time>}
      {sampleNames.length > 0 && <span>报道来源 {sampleNames.join('、')}</span>}
      {saved && (
        <span className="inline-flex items-center gap-1 text-[var(--accent-coral-deep)]">
          <Bookmark className="h-3 w-3 fill-current" />
          已收藏
        </span>
      )}
    </div>
  );
}

function usefulReason(reason: string | undefined, title: string, summary?: string): string | undefined {
  if (!reason?.trim()) return undefined;
  // The card already shows the title and most recent fact. Leave repeated copy for the dossier.
  const normalize = (text: string) => text.toLowerCase().replace(/[\p{P}\p{Z}]/gu, '');
  const existing = normalize(title + (summary ?? ''));
  return reason.split(/(?<=[。！？])/u)
    .map((sentence) => sentence.trim())
    .filter((sentence) => {
      const text = normalize(sentence);
      return text && !existing.includes(text) &&
        !/^(?:AIHOT 精选事件|原文完整记录|报道梳理了)/u.test(sentence);
    })
    .join('') || undefined;
}

export function WorkbenchHome({
  data,
  loading,
  savedFeatureIds,
  onOpenFeature,
  onOpenBriefing,
  onOpenSearch,
  onRefresh,
}: WorkbenchHomeProps) {
  const [selectedCategory, setSelectedCategory] = useState<string>('');

  const events = data?.events ?? [];
  const categories = [...new Set(events.flatMap((event) => {
    const category = event.category?.trim();
    return category ? [category] : [];
  }))];
  const activeCategory = categories.includes(selectedCategory) ? selectedCategory : '';
  const filteredEvents = activeCategory
    ? events.filter((event) => event.category?.trim() === activeCategory)
    : events;

  const updatedLabel = formatFlexibleTime(data?.updatedAt);
  const aihotUnavailable = data?.aihotStatus === 'unavailable';

  return (
    <div className="wb-shell">
      <header className="wb-masthead">
        <div className="wb-masthead-row wb-top-safe-left">
          <div className="flex min-w-0 items-center gap-3">
            <div className="min-w-0">
              <h1 className="font-serif-headline text-[1.55rem] font-semibold leading-tight text-[var(--ink-primary)] sm:text-[1.85rem]">Shaken Workbench</h1>
              <div className="font-ui mt-0.5 flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[11.5px] text-[var(--ink-muted)]">
                {updatedLabel && (
                  <time dateTime={data?.updatedAt}>更新于北京时间 {updatedLabel}</time>
                )}
              </div>
            </div>
          </div>

          <div className="font-ui flex items-center gap-2 text-[12px]">
            {events.length > 0 && (
              <button
                type="button"
                onClick={onOpenSearch}
                className="inline-flex items-center gap-1.5 border border-[var(--rule-hairline)] bg-[var(--paper-canvas)] px-2.5 py-1.5 text-[var(--ink-strong)] transition-colors hover:border-[var(--accent-coral)] hover:text-[var(--accent-coral-deep)]"
              >
                <Search className="h-3.5 w-3.5" />
                <span>检索</span>
              </button>
            )}
            <button
              type="button"
              onClick={onRefresh}
              aria-label="刷新精选"
              className="inline-flex items-center gap-1.5 border border-[var(--rule-hairline)] bg-[var(--paper-canvas)] px-2.5 py-1.5 text-[var(--ink-strong)] transition-colors hover:border-[var(--accent-coral)] hover:text-[var(--accent-coral-deep)]"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">刷新</span>
            </button>
          </div>
        </div>

        {categories.length >= 2 && (
          <div
            className="font-ui mt-3 flex flex-wrap items-center gap-1.5 border-t border-[var(--rule-hairline)] pt-2.5 text-[12px]"
            role="group"
            aria-label="按领域筛选精选"
          >
            <button
              type="button"
              aria-pressed={activeCategory === ''}
              onClick={() => setSelectedCategory('')}
              className={`px-2.5 py-1 transition-colors ${
                activeCategory === ''
                  ? 'bg-[var(--ink-primary)] font-medium text-[var(--on-dark)]'
                  : 'text-[var(--ink-muted)] hover:bg-[var(--paper-soft)] hover:text-[var(--ink-primary)]'
              }`}
            >
              全部
            </button>
            {categories.map((cat) => {
              const active = activeCategory === cat;
              return (
                <button
                  key={cat}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setSelectedCategory(cat)}
                  className={`px-2.5 py-1 transition-colors ${
                    active
                      ? 'bg-[var(--ink-primary)] font-medium text-[var(--on-dark)]'
                      : 'text-[var(--ink-muted)] hover:bg-[var(--paper-soft)] hover:text-[var(--ink-primary)]'
                  }`}
                >
                  {cat}
                </button>
              );
            })}
          </div>
        )}
      </header>

      <main id="main" tabIndex={-1} className="px-4 pb-10 pt-5 sm:px-8 lg:px-12">
        {aihotUnavailable && (
          <p role="status" className="font-ui mb-4 text-[12.5px] text-[var(--ink-muted)]">
            AIHOT 精选暂不可用。
          </p>
        )}
        {loading && !data ? (
          <p role="status" className="py-10 text-center text-[var(--ink-muted)]">正在载入跨领域精选…</p>
        ) : filteredEvents.length === 0 ? (
          <section className="mx-auto max-w-xl border border-[var(--rule-hairline)] bg-[var(--paper-soft)] px-5 py-7">
            <h2 className="font-serif-headline text-[1.35rem] font-semibold text-[var(--ink-primary)]">
              {data ? '暂无精选事件' : '精选暂时无法载入'}
            </h2>
            <a
              href={editionHref()}
              onClick={(e) => followLink(e, onOpenBriefing)}
              className="font-ui mt-3 inline-flex items-center gap-1.5 text-[13px] font-medium text-[var(--accent-coral-deep)] hover:underline"
            >
              阅读晨间简报
              <ArrowRight className="h-4 w-4" aria-hidden="true" />
            </a>
          </section>
        ) : (
          <section aria-labelledby="workbench-feed-heading">
            <h2
              id="workbench-feed-heading"
              className="font-ui border-b border-[var(--rule-ink)] pb-2 text-[13px] font-semibold text-[var(--ink-strong)]"
            >
              跨领域精选
            </h2>
            <ul className="divide-y divide-[var(--rule-hairline)]">
              {filteredEvents.map((event, index) => {
                const latestFact = event.summary?.split(/(?<=[。！？])/u, 1)[0]?.trim();
                const reason = usefulReason(event.reason, event.title, latestFact);

                return (
                  <li key={event.id} className="min-w-0">
                    <a
                      href={featureHref(event.id)}
                      onClick={(e) => followLink(e, () => onOpenFeature(event))}
                      className="group grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1.5 py-3.5 sm:grid-cols-[minmax(0,1fr)_minmax(0,28%)_auto] sm:gap-x-6"
                    >
                      <div className="min-w-0">
                        {event.category && <span className="wb-kicker-label">{event.category}</span>}
                        <h3 className={
                          'font-serif-headline mt-0.5 font-semibold leading-snug text-[var(--ink-primary)] group-hover:text-[var(--accent-coral-deep)] ' +
                          (index === 0 ? 'text-[1.3rem] sm:text-[1.6rem]' : 'text-[1.12rem] sm:text-[1.3rem]')
                        }>
                          {event.title}
                        </h3>
                        {latestFact && latestFact !== event.title && (
                          <p className="mt-1 line-clamp-2 text-[14px] leading-relaxed text-[var(--ink-body)]">
                            {latestFact}
                          </p>
                        )}
                        {reason && (
                          <p className="font-ui mt-1 line-clamp-2 text-[12.5px] leading-relaxed text-[var(--ink-muted)]">
                            <span className="mr-1.5 font-medium text-[var(--ink-strong)]">为何值得看</span>
                            {reason}
                          </p>
                        )}
                      </div>
                      <div className="col-start-1 row-start-2 sm:col-start-2 sm:row-start-1">
                        <FeatureMeta event={event} saved={hasFeatureMark(savedFeatureIds, event)} />
                      </div>
                      <ArrowUpRight
                        className="col-start-2 row-start-1 h-4 w-4 text-[var(--accent-coral)] transition-transform sm:col-start-3 group-hover:translate-x-0.5 group-hover:-translate-y-0.5"
                        aria-hidden="true"
                      />
                    </a>
                  </li>
                );
              })}
            </ul>
          </section>
        )}
      </main>
    </div>
  );
}
