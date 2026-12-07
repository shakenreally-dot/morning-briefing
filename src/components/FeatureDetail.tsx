import { Fragment, type MouseEvent } from 'react';
import { ArrowLeft, ArrowRight, ArrowUpRight, Bookmark, Link2 } from 'lucide-react';
import type {
  WorkbenchCanonicalRef,
  WorkbenchFeatureEvent,
  WorkbenchRelatedItem,
} from '../types/news';
import { formatFlexibleTime } from '../utils/edition';
import {
  collectFeatureSources,
  dedupeWorkbenchSources,
  featureHref,
  findFeatureEvent,
  homeHref,
  safeLink,
  storyHref,
} from '../utils/reading';
import { photosByParagraph, SafeStoryPhoto } from './SafeStoryPhoto';

interface FeatureDetailProps {
  event: WorkbenchFeatureEvent;
  allEvents: WorkbenchFeatureEvent[];
  saved: boolean;
  onBack: () => void;
  onHome: () => void;
  onToggleSave: () => void;
  onCopyLink: () => void;
  onOpenFeature: (id: string) => void;
  onOpenCanonicalStory: (date: string, id: string, isUpdate?: boolean) => void;
}

function followLink(e: MouseEvent<HTMLAnchorElement>, action: () => void) {
  if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  action();
}

function paragraphs(text?: string): string[] {
  return text?.split(/\r?\n/).map((line) => line.trim()).filter(Boolean) ?? [];
}

function overviewSections(event: WorkbenchFeatureEvent) {
  const overview = event.overview;
  if (typeof overview === 'string' && overview.trim()) {
    return [{ title: '', paragraphs: paragraphs(overview) }];
  }
  const structured = typeof overview === 'object' ? overview : undefined;
  const sections = [
    { title: '背景', paragraphs: paragraphs(structured?.background?.trim() || event.background) },
    { title: '近况', paragraphs: paragraphs(structured?.recent?.trim() || structured?.current?.trim() || event.recent) },
  ].filter((section) => section.paragraphs.length);
  if (sections.length) return sections;
  const summary = paragraphs(structured?.summary?.trim() || event.summary);
  return summary.length ? [{ title: '', paragraphs: summary }] : [];
}

function validBriefing(ref?: WorkbenchCanonicalRef): ref is WorkbenchCanonicalRef {
  return Boolean(ref && /^\d{4}-\d{2}-\d{2}$/.test(ref.date) && /^[\w-]{1,100}$/.test(ref.id));
}

function relatedBriefing(item: WorkbenchRelatedItem): WorkbenchCanonicalRef | undefined {
  if (validBriefing(item.canonical)) return item.canonical;
  const match = /^#\/?(story|update)\/(\d{4}-\d{2}-\d{2})\/([\w-]{1,100})$/.exec(item.url?.trim() ?? '');
  if (match) return { kind: match[1], date: match[2], id: match[3] };
  if (safeLink(item.url)) return undefined;
  const ref = { date: item.date ?? '', id: item.id ?? '' };
  return validBriefing(ref) ? ref : undefined;
}

function aihotUrl(value?: string, storyOnly = false): string | undefined {
  const href = safeLink(value);
  if (!href) return undefined;
  const url = new URL(href);
  if (url.hostname !== 'aihot.news' && url.hostname !== 'www.aihot.news') return undefined;
  if (storyOnly && !/^\/story\/[^/]+\/?$/.test(url.pathname)) return undefined;
  return href;
}

export function FeatureDetail({
  event,
  allEvents,
  saved,
  onBack,
  onHome,
  onToggleSave,
  onCopyLink,
  onOpenFeature,
  onOpenCanonicalStory,
}: FeatureDetailProps) {
  const sections = overviewSections(event);
  const inlinePhotos = photosByParagraph(sections.flatMap((section) => section.paragraphs), event.photos);
  let paragraphOffset = 0;
  const isAihot = event.origin?.toLowerCase() === 'aihot' ||
    event.attribution?.name?.toUpperCase() === 'AIHOT';
  const originLabel = isAihot ? 'AIHOT 综述' : event.origin === 'briefing' ? '晨间简报采编' : event.attribution?.name;
  const externalCandidates = [event.sourceUrl, event.attribution?.url, event.canonicalUrl, event.url];
  const originalUrl = isAihot
    ? externalCandidates.map((url) => aihotUrl(url, true)).find(Boolean)
    : externalCandidates.map(safeLink).find(Boolean);
  const canonical = validBriefing(event.canonical) ? event.canonical : undefined;
  const timeline = event.timeline ?? [];
  const coverInTimeline = isAihot && event.media?.src && timeline.some(
    (row) => (row.media?.src || row.media?.url) === event.media?.src,
  );
  const sources = collectFeatureSources(event).filter((source) => !isAihot || !aihotUrl(source.url));
  const updatedLabel = formatFlexibleTime(event.updatedAt);

  const related = (event.related ?? []).flatMap((item) => {
    const title = item.title?.trim();
    if (!title) return [];
    const linkedFeature = item.id ? findFeatureEvent(allEvents, item.id) : undefined;
    if (linkedFeature?.id === event.id) return [];
    const fromBriefing = relatedBriefing(item);
    const externalUrl = safeLink(item.url);
    const briefingHref = fromBriefing && storyHref(
      fromBriefing.date, { id: fromBriefing.id }, fromBriefing.kind === 'update',
    );
    const href = linkedFeature ? featureHref(linkedFeature.id) : briefingHref || externalUrl;
    if (!href) return [];
    const open = linkedFeature
      ? () => onOpenFeature(linkedFeature.id)
      : fromBriefing
        ? () => onOpenCanonicalStory(fromBriefing.date, fromBriefing.id, fromBriefing.kind === 'update')
        : undefined;
    const label = fromBriefing
      ? `${fromBriefing.kind === 'update' ? '日间更新' : '晨间简报'} · ${fromBriefing.date}`
      : item.reason;
    return [{ title, href, open, label }];
  });
  const relatedLinks = [...new Map(related.map((item) => [item.href, item])).values()];

  return (
    <div className="wb-shell">
      <header className="wb-masthead">
        <div className="wb-masthead-row wb-top-safe-left">
          <button
            type="button"
            onClick={onBack}
            className="font-ui inline-flex items-center gap-1.5 text-[12.5px] font-semibold text-[var(--accent-coral-deep)] hover:underline"
          >
            <ArrowLeft className="h-4 w-4" aria-hidden="true" />
            返回
          </button>
          <a
            href={homeHref()}
            onClick={(e) => followLink(e, onHome)}
            className="font-serif-headline font-semibold text-[var(--ink-primary)] hover:underline"
          >
            Shaken Workbench
          </a>
          <div className="font-ui flex items-center gap-2 text-[12px]">
            <button
              type="button"
              onClick={onToggleSave}
              aria-pressed={saved}
              className={`inline-flex items-center gap-1.5 border px-2.5 py-1.5 transition-colors ${
                saved
                  ? 'border-[var(--accent-coral)] bg-[var(--accent-coral-tint)] font-medium text-[var(--accent-coral-deep)]'
                  : 'border-[var(--rule-hairline)] bg-[var(--paper-canvas)] text-[var(--ink-strong)] hover:border-[var(--accent-coral)]'
              }`}
            >
              <Bookmark className={`h-3.5 w-3.5 ${saved ? 'fill-current' : ''}`} aria-hidden="true" />
              {saved ? '已收藏' : '收藏'}
            </button>
            <button
              type="button"
              onClick={onCopyLink}
              className="inline-flex items-center gap-1.5 border border-[var(--rule-hairline)] px-2.5 py-1.5 text-[var(--ink-strong)] hover:border-[var(--accent-coral)]"
            >
              <Link2 className="h-3.5 w-3.5" aria-hidden="true" />
              复制链接
            </button>
          </div>
        </div>
      </header>

      <main id="main" tabIndex={-1} className="px-4 py-6 sm:px-8 sm:py-8 lg:px-12">
        <header className="border-b border-[var(--rule-hairline)] pb-5">
          {event.category && <span className="wb-kicker-label">{event.category}</span>}
          <h1
            id="feature-detail-heading"
            tabIndex={-1}
            className="font-serif-headline mt-1.5 break-words text-[1.85rem] font-semibold leading-tight text-[var(--ink-primary)] sm:text-[2.5rem]"
          >
            {event.title}
          </h1>
          <div className="wb-meta-line mt-3">
            {originLabel && <span className="font-semibold text-[var(--ink-strong)]">{originLabel}</span>}
            {updatedLabel && <time dateTime={event.updatedAt}>更新于北京时间 {updatedLabel}</time>}
            {originalUrl && (
              <a
                href={originalUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 font-medium text-[var(--accent-coral-deep)] hover:underline"
              >
                {isAihot ? '阅读 AIHOT 原文' : '阅读原文'}
                <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
              </a>
            )}
            {canonical && (
              <a
                href={storyHref(canonical.date, canonical, canonical.kind === 'update')}
                onClick={(e) => followLink(e, () => onOpenCanonicalStory(canonical.date, canonical.id, canonical.kind === 'update'))}
                className="inline-flex items-center gap-1 font-medium text-[var(--accent-coral-deep)] hover:underline"
              >
                {canonical.kind === 'update' ? '阅读日间更新' : '阅读晨间简报'} · {canonical.date}
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </a>
            )}
          </div>
        </header>

        <div className="mt-6 grid grid-cols-1 gap-8 lg:grid-cols-[minmax(0,1fr)_17.5rem] lg:gap-10">
          <article className="min-w-0 space-y-8" aria-labelledby="feature-detail-heading">
            {event.media?.src && !coverInTimeline && (
              <SafeStoryPhoto
                photo={event.media}
                className={event.media.aspect === 'portrait' ? 'max-w-xs' : ''}
                priority
              />
            )}

            {sections.length > 0 && (
              <section aria-labelledby="feature-overview-heading">
                <h2 id="feature-overview-heading" className="font-serif-headline mb-3 border-b border-[var(--rule-ink)] pb-2 text-[1.25rem] font-semibold text-[var(--ink-primary)]">
                  事件综述
                </h2>
                {sections.map((section) => {
                  const start = paragraphOffset;
                  paragraphOffset += section.paragraphs.length;
                  return (
                    <div key={section.title} className="reading-prose">
                      {section.title && <h3>{section.title}</h3>}
                      {section.paragraphs.map((paragraph, index) => (
                        <Fragment key={index}>
                          <p>{paragraph}</p>
                          {inlinePhotos.get(start + index)?.map((photo) => (
                            <SafeStoryPhoto key={photo.src} photo={photo} className="my-4" />
                          ))}
                        </Fragment>
                      ))}
                    </div>
                  );
                })}
              </section>
            )}

            {timeline.length > 0 && (
              <section id="feature-timeline" aria-labelledby="feature-timeline-heading">
                <h2 id="feature-timeline-heading" className="font-serif-headline mb-4 border-b border-[var(--rule-ink)] pb-2 text-[1.25rem] font-semibold text-[var(--ink-primary)]">
                  事件时间线
                </h2>
                <div className="timeline-rail">
                  <span className="timeline-rail-line" aria-hidden="true" />
                  <ol className="space-y-5 pl-5">
                    {timeline.map((entry, index) => {
                      const timestamp = entry.at?.trim() || entry.date;
                      const timeLabel = formatFlexibleTime(timestamp);
                      const entrySources = dedupeWorkbenchSources(entry.sources);
                      const sourceUrl = safeLink(entry.sourceUrl);
                      const mediaSrc = entry.media?.src || entry.media?.url;
                      const entryCanonical = validBriefing(entry.canonical) ? entry.canonical : undefined;
                      const showSourceUrl = sourceUrl && !entrySources.some((source) => source.url === sourceUrl);

                      return (
                        <li key={index} className="relative min-w-0">
                          <span className="absolute -left-[19px] top-[7px] h-2 w-2 rounded-full border-2 border-[var(--accent-coral)] bg-[var(--paper-canvas)]" aria-hidden="true" />
                          {timeLabel && (
                            <time dateTime={timestamp} className="font-ui block text-[11.5px] font-semibold text-[var(--accent-coral-deep)]">
                              {timeLabel}
                            </time>
                          )}
                          {entry.title && (
                            <h3 className="font-serif-headline mt-0.5 text-[1.08rem] font-semibold text-[var(--ink-primary)]">{entry.title}</h3>
                          )}
                          {paragraphs(entry.summary?.trim() || entry.text).map((paragraph, paragraphIndex) => (
                            <p key={paragraphIndex} className="mt-1.5 text-[15px] leading-relaxed text-[var(--ink-body)]">{paragraph}</p>
                          ))}
                          {mediaSrc && (
                            <SafeStoryPhoto
                              photo={{ ...entry.media, src: mediaSrc }}
                              className="mt-3"
                            />
                          )}
                          {(entrySources.length > 0 || showSourceUrl || entryCanonical) && (
                            <div className="mt-2 flex flex-wrap gap-1.5">
                              {entrySources.map((source) => (
                                <a key={source.url} href={source.url} target="_blank" rel="noopener noreferrer" className="reading-para-source-link" title={source.locator || source.angle}>
                                  {aihotUrl(source.url) && isAihot ? 'AIHOT 条目' : source.name}
                                  <ArrowUpRight className="h-3 w-3" aria-hidden="true" />
                                </a>
                              ))}
                              {showSourceUrl && (
                                <a href={sourceUrl} target="_blank" rel="noopener noreferrer" className="reading-para-source-link">
                                  {aihotUrl(sourceUrl) ? 'AIHOT 条目' : '报道原文'}
                                  <ArrowUpRight className="h-3 w-3" aria-hidden="true" />
                                </a>
                              )}
                              {entryCanonical && (
                                <a
                                  href={storyHref(entryCanonical.date, entryCanonical, entryCanonical.kind === 'update')}
                                  onClick={(e) => followLink(e, () => onOpenCanonicalStory(entryCanonical.date, entryCanonical.id, entryCanonical.kind === 'update'))}
                                  className="reading-para-source-link"
                                >
                                  {entryCanonical.kind === 'update' ? '日间更新' : '晨间简报'} · {entryCanonical.date}
                                  <ArrowRight className="h-3 w-3" aria-hidden="true" />
                                </a>
                              )}
                            </div>
                          )}
                        </li>
                      );
                    })}
                  </ol>
                </div>
              </section>
            )}

            {relatedLinks.length > 0 && (
              <section aria-labelledby="feature-related-heading">
                <h2 id="feature-related-heading" className="font-serif-headline border-b border-[var(--rule-ink)] pb-2 text-[1.25rem] font-semibold text-[var(--ink-primary)]">
                  相关事件
                </h2>
                <ul className="divide-y divide-[var(--rule-hairline)]">
                  {relatedLinks.map(({ title, label, href, open }) => (
                    <li key={href}>
                      <a
                        href={href}
                        onClick={open ? (e) => followLink(e, open) : undefined}
                        target={open ? undefined : '_blank'}
                        rel={open ? undefined : 'noopener noreferrer'}
                        className="group flex items-center justify-between gap-3 py-2.5"
                      >
                        <span>
                          <span className="font-serif-headline block font-semibold text-[var(--ink-primary)] group-hover:text-[var(--accent-coral-deep)]">{title}</span>
                          {label && <span className="font-ui block text-[12px] text-[var(--ink-muted)]">{label}</span>}
                        </span>
                        {open
                          ? <ArrowRight className="h-4 w-4 shrink-0 text-[var(--accent-coral)]" aria-hidden="true" />
                          : <ArrowUpRight className="h-4 w-4 shrink-0 text-[var(--accent-coral)]" aria-hidden="true" />}
                      </a>
                    </li>
                  ))}
                </ul>
              </section>
            )}
          </article>

          {sources.length > 0 && (
            <aside className="min-w-0 border-t border-[var(--rule-ink)] pt-2" aria-labelledby="feature-sources-heading">
              <h2 id="feature-sources-heading" className="font-serif-headline pb-1 text-[1.15rem] font-semibold text-[var(--ink-primary)]">
                报道来源
              </h2>
              <ul className="divide-y divide-[var(--rule-hairline)]">
                {sources.map((source) => {
                  const published = formatFlexibleTime(source.publishedAt);
                  const evidence = [...new Set([source.angle, source.locator].filter(Boolean))].join(' · ');
                  return (
                    <li key={source.url} className="py-2.5">
                      <a
                        href={source.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="flex items-baseline justify-between gap-2 break-words text-[13.5px] font-medium text-[var(--ink-strong)] hover:text-[var(--accent-coral-deep)] hover:underline"
                      >
                        {source.name}
                        <ArrowUpRight className="h-3.5 w-3.5 shrink-0 text-[var(--accent-coral)]" aria-hidden="true" />
                      </a>
                      {evidence && <p className="font-ui mt-0.5 text-[12px] text-[var(--ink-muted)]">{evidence}</p>}
                      {published && <time dateTime={source.publishedAt} className="font-ui mt-0.5 block text-[11px] text-[var(--ink-muted)]">{published}</time>}
                    </li>
                  );
                })}
              </ul>
            </aside>
          )}
        </div>
      </main>
    </div>
  );
}
