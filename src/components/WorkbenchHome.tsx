import { useState, type MouseEvent } from 'react';
import { ArrowRight, Bookmark, RefreshCw, Search } from 'lucide-react';
import { NewspaperColumns } from './NewspaperColumns';
import { SafeStoryPhoto } from './SafeStoryPhoto';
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

  const firstPhoto = filteredEvents.find((event) => event.media?.src);
  const frontPage = firstPhoto && filteredEvents.indexOf(firstPhoto) > 1
    ? [filteredEvents[0], firstPhoto, ...filteredEvents.slice(1).filter((event) => event !== firstPhoto)]
    : filteredEvents;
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
            <h2 id="workbench-feed-heading" className="font-serif-headline press-feed-heading">跨领域精选</h2>
            <NewspaperColumns>
              {frontPage.map((event, index) => {
                const reason = usefulReason(event.reason, event.title, event.summary);
                const href = featureHref(event.id);
                const open = (e: MouseEvent<HTMLAnchorElement>) => followLink(e, () => onOpenFeature(event));
                return (
                  <li key={event.id}>
                    <article className="press-cell">
                      {event.category && <span className="press-kicker">{event.category}</span>}
                      <h3 className={index === 0 ? 'press-title-lead' : ''}>
                        <a href={href} onClick={open}>{event.title}</a>
                      </h3>
                      {event.media && (
                        <SafeStoryPhoto
                          photo={event.media}
                          priority={index < 2}
                          articleLink={{ href, label: `阅读：${event.title}`, onClick: open }}
                        />
                      )}
                      {event.summary && event.summary !== event.title && <p className="press-abstract">{event.summary}</p>}
                      {reason && (
                        <p className="font-ui mb-2.5 text-[12.5px] leading-relaxed text-[var(--ink-muted)]">
                          <span className="mr-1.5 font-medium text-[var(--ink-strong)]">为何值得看</span>{reason}
                        </p>
                      )}
                      <FeatureMeta event={event} saved={hasFeatureMark(savedFeatureIds, event)} />
                    </article>
                  </li>
                );
              })}
            </NewspaperColumns>
          </section>
        )}
      </main>
    </div>
  );
}
