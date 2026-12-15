import { Fragment, useMemo, type MouseEvent } from 'react';
import {
  ArrowLeft,
  ArrowUpRight,
  Bookmark,
  ChevronDown,
  ChevronRight,
  ChevronUp,
  Link2,
  RotateCw,
} from 'lucide-react';
import type {
  ReadingParagraph,
  WorkbenchEventDetail,
  WorkbenchEventIndex,
  WorkbenchFeatureEvent,
} from '../types/news';
import { formatFlexibleTime } from '../utils/edition';
import { isSubstantiveText, segmentNaturalParagraphs } from '../utils/prose';
import {
  buildVerifiedTimelineDevelopments,
  dedupeWorkbenchSources,
  featureHref,
  homeHref,
  isValidFeatureId,
  normalizeUrlKey,
  safeLink,
} from '../utils/reading';
import {
  AihotPageReader,
  collectBlockImageKeys,
  isMediaDuplicateOfKeys,
  OrderedBodyBlocks,
} from './AihotPageReader';
import { AihotStoryReader, hasStoryDevelopments, hasUsableHeatData } from './AihotStoryReader';
import { SafeStoryPhoto, photosByParagraph, selectEditorialPhoto } from './SafeStoryPhoto';
import { StickyEventNav, type StickyEventNavItem } from './StickyEventNav';

export type EventOrderValue = 'desc' | 'asc';
export type PrimaryArticleStatus = 'loading' | 'ready' | 'error' | 'none';

interface EventDetailProps {
  event: WorkbenchEventDetail;
  primaryArticle?: WorkbenchFeatureEvent;
  primaryArticleStatus: PrimaryArticleStatus;
  onRetryPrimaryArticle?: () => void;
  allEvents: WorkbenchFeatureEvent[];
  eventIndex?: WorkbenchEventIndex | null;
  saved: boolean;
  order: EventOrderValue;
  developmentsExpanded: boolean;
  onOrderChange: (order: EventOrderValue) => void;
  onDevelopmentsExpandedChange: (expanded: boolean) => void;
  onBack: () => void;
  onHome: () => void;
  onToggleSave?: () => void;
  onCopyLink: () => void;
  onOpenArticle: (articleId: string) => void;
  onOpenEvent: (eventId: string) => void;
}

function followInternal(e: MouseEvent<HTMLAnchorElement>, action: () => void) {
  if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  action();
}

function aihotUrl(value?: string): string | undefined {
  const href = safeLink(value);
  if (!href) return undefined;
  try {
    const url = new URL(href);
    if (url.hostname !== 'aihot.news' && url.hostname !== 'www.aihot.news') return undefined;
    return href;
  } catch {
    return undefined;
  }
}

function normalizeStructuredParagraphs(paragraphs?: Array<ReadingParagraph | string>) {
  if (!Array.isArray(paragraphs)) return [];
  const out: Array<{ text: string; sources: ReturnType<typeof dedupeWorkbenchSources> }> = [];
  for (const item of paragraphs) {
    if (typeof item === 'string' && item.trim()) {
      out.push({ text: item.trim(), sources: [] });
    } else if (item && typeof item === 'object' && typeof item.text === 'string' && item.text.trim()) {
      out.push({
        text: item.text.trim(),
        sources: dedupeWorkbenchSources(item.sources),
      });
    }
  }
  return out;
}

function normalizeGuide(guide?: string | string[], title?: string): string[] {
  if (!guide) return [];
  const raw = Array.isArray(guide) ? guide.join('\n') : guide;
  return segmentNaturalParagraphs(raw, { title });
}

export function EventDetail({
  event,
  primaryArticle,
  primaryArticleStatus,
  onRetryPrimaryArticle,
  allEvents,
  eventIndex,
  saved,
  order,
  developmentsExpanded,
  onOrderChange,
  onDevelopmentsExpandedChange,
  onBack,
  onHome,
  onToggleSave,
  onCopyLink,
  onOpenArticle,
  onOpenEvent,
}: EventDetailProps) {
  const reportArticleMap = useMemo(() => {
    const map = new Map<string, string>();
    for (const report of event.reports ?? []) {
      if (report.id && report.fullTextStatus === 'complete' && isValidFeatureId(report.articleId)) {
        map.set(report.id, report.articleId);
      }
    }
    return map;
  }, [event.reports]);

  const reportSourceMap = useMemo(() => {
    const map = new Map<string, string>();
    for (const report of event.reports ?? []) {
      if (!report.id) continue;
      const href = safeLink(report.originalUrl || report.sourceUrl);
      if (href) map.set(report.id, href);
    }
    return map;
  }, [event.reports]);

  const reportArticleByUrl = useMemo(() => {
    const map = new Map<string, string>();
    for (const report of event.reports ?? []) {
      if (report.fullTextStatus !== 'complete' || !isValidFeatureId(report.articleId)) continue;
      const urls = [report.originalUrl, report.sourceUrl]
        .map(safeLink)
        .filter((u): u is string => Boolean(u));
      for (const url of urls) {
        const key = normalizeUrlKey(url);
        if (!map.has(key)) map.set(key, report.articleId);
      }
    }
    return map;
  }, [event.reports]);

  const uniqueSources = useMemo(() => {
    const map = new Map<string, { name: string; url: string }>();
    const add = (rawUrl?: string, rawName?: string) => {
      const url = safeLink(rawUrl);
      if (!url) return;
      const key = normalizeUrlKey(url);
      if (!map.has(key)) {
        let fallbackName = rawName?.trim() || '';
        if (!fallbackName) {
          try {
            fallbackName = new URL(url).hostname.replace(/^www\./, '');
          } catch {
            fallbackName = '原来源';
          }
        }
        map.set(key, { name: fallbackName, url });
      }
    };
    if (primaryArticle) {
      add(primaryArticle.originalUrl, primaryArticle.sourceName);
      add(primaryArticle.upstreamOriginalUrl, primaryArticle.sourceName);
      add(primaryArticle.sourceUrl, primaryArticle.sourceName);
      add(primaryArticle.aihotPage?.source?.url, primaryArticle.aihotPage?.source?.name || primaryArticle.sourceName);
    }
    for (const report of event.reports ?? []) {
      add(report.originalUrl || report.sourceUrl, report.sourceName);
    }
    add(event.sourceUrl, undefined);
    return [...map.values()];
  }, [event.reports, event.sourceUrl, primaryArticle]);

  const safeOrigin = useMemo(() => {
    const candidates = [
      primaryArticle?.originalUrl,
      primaryArticle?.upstreamOriginalUrl,
      primaryArticle?.aihotPage?.source?.url,
      primaryArticle?.sourceUrl,
      event.reports?.[0]?.originalUrl,
      event.reports?.[0]?.sourceUrl,
      event.sourceUrl,
    ];
    const nonAihot = candidates.map(safeLink).find((u) => Boolean(u && !aihotUrl(u)));
    return nonAihot ?? candidates.map(safeLink).find(Boolean);
  }, [event.reports, event.sourceUrl, primaryArticle]);

  const firstReport = event.reports?.[0];

  const primaryContent = useMemo(() => {
    // 1. Primary article is loading (initial load without stale data)
    if (primaryArticleStatus === 'loading' && !primaryArticle) {
      return (
        <article className="wb-event-article" aria-labelledby="event-detail-heading">
          <header className="wb-event-article-header">
            {firstReport?.sourceName && (
              <div className="wb-event-article-meta">
                <span className="wb-event-article-source">{firstReport.sourceName}</span>
                {firstReport.publishedAt && (
                  <time dateTime={firstReport.publishedAt}>
                    {formatFlexibleTime(firstReport.publishedAt)}
                  </time>
                )}
              </div>
            )}
            <h1 id="event-detail-heading" tabIndex={-1} className="wb-event-article-title">
              {event.title}
            </h1>
          </header>
          <p className="mt-6 text-[14px] text-[var(--aihot-ink-4)]" role="status">
            正在载入正文…
          </p>
        </article>
      );
    }

    // 2. Primary article is ready (or stale-while-revalidate)
    if (primaryArticle) {
      const isAihotArticle =
        primaryArticle.origin?.toLowerCase() === 'aihot' ||
        primaryArticle.attribution?.name?.toUpperCase() === 'AIHOT' ||
        primaryArticle.id.startsWith('aihot-');
      const aihotEntryUrl = isAihotArticle
        ? [primaryArticle.detailUrl, primaryArticle.sourceUrl, primaryArticle.attribution?.url]
            .map((u) => aihotUrl(u))
            .find(Boolean)
        : undefined;
      const articleOriginal =
        [
          primaryArticle.originalUrl,
          primaryArticle.upstreamOriginalUrl,
          primaryArticle.aihotPage?.source?.url,
          primaryArticle.sourceUrl,
          primaryArticle.canonicalUrl,
          primaryArticle.url,
          firstReport?.originalUrl,
          firstReport?.sourceUrl,
          event.sourceUrl,
        ]
          .map(safeLink)
          .find((u) => Boolean(u && (!isAihotArticle || !aihotUrl(u)))) ?? aihotEntryUrl;

      // 2a. AIHOT structured page (preserves AIHOT guide vs publisher full-text separation)
      if (primaryArticle.aihotPage) {
        return (
          <AihotPageReader
            page={primaryArticle.aihotPage}
            headingId="event-detail-heading"
            allEvents={allEvents}
            eventIndex={eventIndex}
            onOpenFeature={onOpenArticle}
            onOpenEvent={onOpenEvent}
            originalUrl={articleOriginal}
            aihotEntryUrl={aihotEntryUrl}
            fullTextStatus={primaryArticle.fullTextStatus}
            fullTextReason={primaryArticle.fullTextReason}
            sourceName={primaryArticle.sourceName}
            byline={primaryArticle.byline}
            translationByline={primaryArticle.translationByline}
            supplementBodyBlocks={primaryArticle.bodyBlocks}
            warmPaperTheme
            embedded
            leadMedia={event.primaryMedia ?? primaryArticle.media}
          />
        );
      }

      // 2b. Standard warm-paper publisher article (e.g., EU Commission press release, NPR, daily briefing)
      const articleTitle = primaryArticle.title?.trim() || event.title;
      const publisherName = primaryArticle.sourceName?.trim() || firstReport?.sourceName?.trim();
      const authorByline = primaryArticle.byline?.trim();
      const translationByline = primaryArticle.translationByline?.trim();
      const publishedRaw =
        primaryArticle.publishedAt ||
        primaryArticle.timelineAt ||
        primaryArticle.updatedAt ||
        firstReport?.publishedAt;
      const publishedLabel = publishedRaw
        ? formatFlexibleTime(primaryArticle.exactTime === false ? publishedRaw.slice(0, 10) : publishedRaw)
        : '';

      const bodyBlocks = Array.isArray(primaryArticle.bodyBlocks) ? primaryArticle.bodyBlocks : [];
      const compiledParagraphs = bodyBlocks.length === 0
        ? normalizeStructuredParagraphs(primaryArticle.paragraphs)
        : [];
      const rawBodyText = primaryArticle.body?.trim() || primaryArticle.content?.trim();
      const rawOverviewText =
        typeof primaryArticle.overview === 'string'
          ? primaryArticle.overview.trim()
          : primaryArticle.overview?.summary?.trim();
      const fallbackTextParagraphs =
        bodyBlocks.length === 0 && compiledParagraphs.length === 0
          ? rawBodyText && isSubstantiveText(rawBodyText, articleTitle)
            ? segmentNaturalParagraphs(rawBodyText, { title: articleTitle })
            : rawOverviewText && isSubstantiveText(rawOverviewText, articleTitle)
              ? segmentNaturalParagraphs(rawOverviewText, { title: articleTitle })
              : primaryArticle.summary && isSubstantiveText(primaryArticle.summary, articleTitle)
                ? segmentNaturalParagraphs(primaryArticle.summary, { title: articleTitle })
                : []
          : [];

      const guideParagraphs = normalizeGuide(primaryArticle.guide, articleTitle);
      const guideSources = dedupeWorkbenchSources(primaryArticle.guideSources);
      const allTextParagraphs =
        compiledParagraphs.length > 0
          ? compiledParagraphs.map((p) => p.text)
          : fallbackTextParagraphs;
      const inlinePhotos = photosByParagraph(
        allTextParagraphs,
        primaryArticle.photos,
        compiledParagraphs.length > 0 ? compiledParagraphs.map((p) => p.sources) : [],
      );

      // Deduplicate lead photo against in-body images so original media order is preserved without duplicates
      const leadCandidate =
        selectEditorialPhoto(event.primaryMedia, 'detail') ??
        selectEditorialPhoto(primaryArticle.media, 'detail');
      const bodyImageKeys = collectBlockImageKeys(bodyBlocks);
      for (const photos of inlinePhotos.values()) {
        for (const p of photos) {
          if (p.src) {
            bodyImageKeys.add(p.src);
            const safe = safeLink(p.src);
            if (safe) bodyImageKeys.add(normalizeUrlKey(safe));
          }
        }
      }
      const leadPhoto =
        leadCandidate && !isMediaDuplicateOfKeys(leadCandidate, bodyImageKeys)
          ? leadCandidate
          : undefined;

      const hasCompleteBody =
        bodyBlocks.length > 0 ||
        compiledParagraphs.length > 0 ||
        Boolean(rawBodyText && isSubstantiveText(rawBodyText, articleTitle));
      const bodyStatusLabel = primaryArticle.bodyType === 'reported'
        ? '本站独立报道'
        : translationByline ? '完整中文译文' : '出版方原文';
      const licenseHref = safeLink(primaryArticle.licenseEvidenceUrl);
      const showUnavailableNotice =
        (!hasCompleteBody && fallbackTextParagraphs.length === 0) ||
        (primaryArticle.fullTextStatus === 'unavailable' && bodyBlocks.length === 0);

      return (
        <article className="wb-event-article" aria-labelledby="event-detail-heading">
          <header className="wb-event-article-header">
            {(publisherName || publishedLabel || primaryArticle.category) && (
              <div className="wb-event-article-meta">
                {publisherName && <span className="wb-event-article-source">{publisherName}</span>}
                {authorByline && authorByline !== publisherName && <span>{authorByline}</span>}
                {publishedLabel && (
                  <time dateTime={publishedRaw} className="wb-event-article-time">
                    {publishedLabel}
                  </time>
                )}
              </div>
            )}

            <h1 id="event-detail-heading" tabIndex={-1} className="wb-event-article-title">
              {articleTitle}
            </h1>

            {primaryArticle.originalTitle && primaryArticle.originalTitle !== articleTitle && (
              <p className="wb-event-article-orig-title">{primaryArticle.originalTitle}</p>
            )}

            <div className="wb-event-article-bar">
              <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
                {hasCompleteBody && <span className="wb-event-body-badge">{bodyStatusLabel}</span>}
                {translationByline && (
                  <span className="text-[12px] text-[var(--aihot-ink-4)]">{translationByline}</span>
                )}
                {primaryArticle.licenseName && (
                  licenseHref ? (
                    <a
                      href={licenseHref}
                      target="_blank"
                      rel="noopener noreferrer"
                      title={primaryArticle.licenseEvidenceLocator}
                      className="text-[12px] text-[var(--aihot-ink-4)] hover:text-[var(--aihot-accent)] hover:underline"
                    >
                      {primaryArticle.licenseName}
                    </a>
                  ) : (
                    <span className="text-[12px] text-[var(--aihot-ink-4)]">
                      {primaryArticle.licenseName}
                    </span>
                  )
                )}
              </div>
              {articleOriginal && (
                <a
                  href={articleOriginal}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="wb-event-origin-link"
                >
                  <span>查看原文</span>
                  <ArrowUpRight size={13} aria-hidden="true" />
                </a>
              )}
            </div>
          </header>

          {leadPhoto && (
            <div className="my-5">
              <SafeStoryPhoto
                photo={leadPhoto}
                className={
                  leadPhoto.aspect === 'portrait' ||
                  leadPhoto.editorialValue?.placement === 'small'
                    ? 'max-w-sm'
                    : ''
                }
                priority
              />
            </div>
          )}

          {guideParagraphs.length > 0 && (
            <section className="reading-guide-card my-6" aria-labelledby="event-guide-heading">
              <div className="font-ui mb-2 flex flex-wrap items-center justify-between gap-2">
                <h2
                  id="event-guide-heading"
                  className="text-[12px] font-bold tracking-[0.08em] uppercase text-[var(--accent-coral-deep)]"
                >
                  {primaryArticle.readingKind || (isAihotArticle ? 'AIHOT 导读' : '导读')}
                </h2>
                {primaryArticle.guideByline && (
                  <span className="text-[11.5px] text-[var(--ink-muted)]">
                    {primaryArticle.guideByline}
                  </span>
                )}
              </div>
              <div className="reading-prose reading-guide-prose">
                {guideParagraphs.map((line, i) => (
                  <p key={i}>{line}</p>
                ))}
              </div>
              {guideSources.length > 0 && (
                <div className="mt-3 flex flex-wrap items-center gap-1.5 border-t border-[var(--rule-hairline)] pt-2.5">
                  <span className="font-ui text-[11px] text-[var(--ink-soft)]">导读依据：</span>
                  {guideSources.map((src) => (
                    <a
                      key={src.url}
                      href={src.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      title={src.locator ? `原文定位：${src.locator}` : src.name}
                      className="reading-para-source-link"
                    >
                      <span>{src.name}</span>
                      <ArrowUpRight size={11} aria-hidden="true" />
                    </a>
                  ))}
                </div>
              )}
            </section>
          )}

          {bodyBlocks.length > 0 ? (
            <div className="aihot-prose wb-event-prose">
              <OrderedBodyBlocks
                blocks={bodyBlocks}
                keyPrefix="ev-blk"
                allEvents={allEvents}
                onOpenFeature={onOpenArticle}
                showImageCredit
              />
            </div>
          ) : compiledParagraphs.length > 0 ? (
            <div className="reading-prose wb-event-prose">
              {compiledParagraphs.map((para, index) => (
                <Fragment key={index}>
                  <p className="reading-para-block">
                    <span>{para.text}</span>
                    {para.sources.length > 0 && (
                      <span className="reading-para-sources">
                        {para.sources.map((src) => (
                          <a
                            key={src.url}
                            href={src.url}
                            target="_blank"
                            rel="noopener noreferrer"
                            title={src.locator ? `原文定位：${src.locator}` : src.name}
                            className="reading-para-source-link"
                          >
                            <span>{src.name}</span>
                            <ArrowUpRight size={11} aria-hidden="true" />
                          </a>
                        ))}
                      </span>
                    )}
                  </p>
                  {inlinePhotos.get(index)?.map((photo) => (
                    <SafeStoryPhoto
                      key={photo.src}
                      photo={photo}
                      className={photo.editorialValue?.placement === 'large' ? 'my-5' : 'my-5 max-w-sm'}
                    />
                  ))}
                </Fragment>
              ))}
            </div>
          ) : fallbackTextParagraphs.length > 0 ? (
            <div className="reading-prose wb-event-prose">
              {fallbackTextParagraphs.map((para, index) => (
                <Fragment key={index}>
                  <p className="reading-para-block">{para}</p>
                  {inlinePhotos.get(index)?.map((photo) => (
                    <SafeStoryPhoto
                      key={photo.src}
                      photo={photo}
                      className={photo.editorialValue?.placement === 'large' ? 'my-5' : 'my-5 max-w-sm'}
                    />
                  ))}
                </Fragment>
              ))}
            </div>
          ) : null}

          {showUnavailableNotice && (
            <section className="aihot-fulltext-notice" role="note" aria-label="全文状态说明">
              <p className="m-0">
                {primaryArticle.fullTextReason?.trim() ||
                  '当前档案暂未收录原发布方完整正文，请通过下方链接前往原发布方阅读完整内容。'}
              </p>
              {(articleOriginal || aihotEntryUrl) && (
                <div className="aihot-fulltext-notice-actions">
                  {articleOriginal && (
                    <a href={articleOriginal} target="_blank" rel="noopener noreferrer">
                      <span>前往{publisherName ? ` ${publisherName} ` : ''}阅读原文</span>
                      <ArrowUpRight size={14} aria-hidden="true" />
                    </a>
                  )}
                  {aihotEntryUrl && aihotEntryUrl !== articleOriginal && (
                    <a href={aihotEntryUrl} target="_blank" rel="noopener noreferrer">
                      <span>查看 AIHOT 条目</span>
                      <ArrowUpRight size={14} aria-hidden="true" />
                    </a>
                  )}
                </div>
              )}
            </section>
          )}
        </article>
      );
    }

    // 3. Primary article failed to load
    if (primaryArticleStatus === 'error') {
      const overviewParagraphs = event.overview
        ? segmentNaturalParagraphs(event.overview, { title: event.title })
        : [];
      const fallbackLead = selectEditorialPhoto(event.primaryMedia, 'detail');
      return (
        <article className="wb-event-article" aria-labelledby="event-detail-heading">
          <header className="wb-event-article-header">
            {firstReport?.sourceName && (
              <div className="wb-event-article-meta">
                <span className="wb-event-article-source">{firstReport.sourceName}</span>
                {firstReport.publishedAt && (
                  <time dateTime={firstReport.publishedAt}>
                    {formatFlexibleTime(firstReport.publishedAt)}
                  </time>
                )}
              </div>
            )}
            <h1 id="event-detail-heading" tabIndex={-1} className="wb-event-article-title">
              {event.title}
            </h1>
          </header>

          {fallbackLead && (
            <div className="my-5">
              <SafeStoryPhoto
                photo={fallbackLead}
                className={
                  fallbackLead.aspect === 'portrait' ||
                  fallbackLead.editorialValue?.placement === 'small'
                    ? 'max-w-sm'
                    : ''
                }
                priority
              />
            </div>
          )}

          {overviewParagraphs.length > 0 && (
            <div className="reading-prose wb-event-prose">
              {overviewParagraphs.map((para, idx) => (
                <p key={idx} className="reading-para-block">
                  {para}
                </p>
              ))}
            </div>
          )}

          <section className="aihot-fulltext-notice" role="status" aria-label="正文载入状态">
            <p className="m-0">暂时无法载入完整正文，可重试载入或直接前往原发布方阅读。</p>
            <div className="aihot-fulltext-notice-actions">
              {onRetryPrimaryArticle && (
                <button
                  type="button"
                  onClick={onRetryPrimaryArticle}
                  className="wb-event-retry-btn"
                >
                  <RotateCw size={13} aria-hidden="true" />
                  <span>重试载入</span>
                </button>
              )}
              {uniqueSources.map((src) => (
                <a key={src.url} href={src.url} target="_blank" rel="noopener noreferrer">
                  <span>前往 {src.name} 阅读原文</span>
                  <ArrowUpRight size={14} aria-hidden="true" />
                </a>
              ))}
            </div>
          </section>
        </article>
      );
    }

    // 4. Non-AIHOT event with no primary article ID (legacy archive fallback)
    if (!event.storyDetail) {
      const overviewParagraphs = event.overview
        ? segmentNaturalParagraphs(event.overview, { title: event.title })
        : [];
      const fallbackLead = selectEditorialPhoto(event.primaryMedia, 'detail');
      return (
        <article className="wb-event-article" aria-labelledby="event-detail-heading">
          <header className="wb-event-article-header">
            {firstReport?.sourceName && (
              <div className="wb-event-article-meta">
                <span className="wb-event-article-source">{firstReport.sourceName}</span>
                {firstReport.publishedAt && (
                  <time dateTime={firstReport.publishedAt}>
                    {formatFlexibleTime(firstReport.publishedAt)}
                  </time>
                )}
              </div>
            )}
            <h1 id="event-detail-heading" tabIndex={-1} className="wb-event-article-title">
              {event.title}
            </h1>
            {safeOrigin && (
              <div className="wb-event-article-bar">
                <span className="text-[12px] text-[var(--aihot-ink-4)]">
                  {firstReport?.sourceName || '原发布方'}
                </span>
                <a
                  href={safeOrigin}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="wb-event-origin-link"
                >
                  <span>查看原文</span>
                  <ArrowUpRight size={13} aria-hidden="true" />
                </a>
              </div>
            )}
          </header>

          {fallbackLead && (
            <div className="my-5">
              <SafeStoryPhoto
                photo={fallbackLead}
                className={
                  fallbackLead.aspect === 'portrait' ||
                  fallbackLead.editorialValue?.placement === 'small'
                    ? 'max-w-sm'
                    : ''
                }
                priority
              />
            </div>
          )}

          {overviewParagraphs.length > 0 && (
            <div className="reading-prose wb-event-prose">
              {overviewParagraphs.map((para, idx) => (
                <p key={idx} className="reading-para-block">
                  {para}
                </p>
              ))}
            </div>
          )}

          <section className="aihot-fulltext-notice" role="note" aria-label="来源说明">
            <p className="m-0">
              当前档案仅收录摘要与来源链接，未保存原发布方完整正文。
            </p>
            {uniqueSources.length > 0 && (
              <div className="aihot-fulltext-notice-actions">
                {uniqueSources.map((src) => (
                  <a key={src.url} href={src.url} target="_blank" rel="noopener noreferrer">
                    <span>前往 {src.name} 阅读原文</span>
                    <ArrowUpRight size={14} aria-hidden="true" />
                  </a>
                ))}
              </div>
            )}
          </section>
        </article>
      );
    }

    // 5. AIHOT event without primary article -> let AihotStoryReader render real overview/developments/heat
    return undefined;
  }, [
    allEvents,
    event.overview,
    event.primaryMedia,
    event.sourceUrl,
    event.storyDetail,
    event.title,
    eventIndex,
    firstReport,
    onOpenArticle,
    onOpenEvent,
    onRetryPrimaryArticle,
    primaryArticle,
    primaryArticleStatus,
    safeOrigin,
    uniqueSources,
  ]);

  const shouldUseStoryShell = useMemo(() => {
    const story = event.storyDetail;
    if (!story) return false;
    if (!primaryContent) return true;
    const hasDevelopments = hasStoryDevelopments(story, reportArticleMap, event.primaryArticleId ?? primaryArticle?.id);
    const hasHeat = hasUsableHeatData(story.heat);
    const hasRelated = (story.related?.length ?? 0) > 0;
    const hasWhyHot = Boolean(
      story.whyHot &&
        (story.whyHot.participants48h > 0 ||
          story.whyHot.newParticipants6h > 0 ||
          story.whyHot.recentReports24h > 0 ||
          story.whyHot.rank != null),
    );
    const hasOfficial = (story.officialReports?.length ?? 0) > 0;
    const hasTopics = (story.topics?.length ?? 0) > 0;
    return hasDevelopments || hasHeat || hasRelated || hasWhyHot || hasOfficial || hasTopics;
  }, [event.storyDetail, event.primaryArticleId, primaryArticle?.id, reportArticleMap, primaryContent]);

  const verifiedTimelineDevelopments = useMemo(
    () => (event.storyDetail ? [] : buildVerifiedTimelineDevelopments(event.timeline)),
    [event.storyDetail, event.timeline],
  );
  const hasNonAihotDevelopments = !shouldUseStoryShell && verifiedTimelineDevelopments.length > 1;
  const latestTimelineDev = useMemo(() => {
    if (!hasNonAihotDevelopments) return undefined;
    return verifiedTimelineDevelopments.reduce((best, item) =>
      item.sortTime >= best.sortTime ? item : best,
    );
  }, [hasNonAihotDevelopments, verifiedTimelineDevelopments]);
  const sortedTimelineDevelopments = useMemo(() => {
    if (!hasNonAihotDevelopments) return [];
    return [...verifiedTimelineDevelopments].sort((a, b) =>
      order === 'desc' ? b.sortTime - a.sortTime : a.sortTime - b.sortTime,
    );
  }, [hasNonAihotDevelopments, order, verifiedTimelineDevelopments]);
  const nonAihotNavItems = useMemo<StickyEventNavItem[]>(() => {
    if (!hasNonAihotDevelopments) return [];
    return [
      {
        key: 'body',
        label: '正文',
        sectionId: 'event-body',
        headingId: 'event-detail-heading',
      },
      {
        key: 'developments',
        label: '事件进展',
        sectionId: 'event-developments',
        headingId: 'event-developments-heading',
      },
    ];
  }, [hasNonAihotDevelopments]);

  return (
    <div className="wb-shell wb-feature-detail wb-event-detail">
      <header className="wb-masthead wb-detail-topbar">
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
            onClick={(e) => followInternal(e, onHome)}
            className="font-serif-headline font-semibold text-[var(--ink-primary)] hover:underline"
          >
            Shaken Workbench
          </a>
          <div className="font-ui flex items-center gap-2 text-[12px]">
            {onToggleSave && (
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
            )}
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

      <main id="main" tabIndex={-1}>
        {shouldUseStoryShell && event.storyDetail ? (
          <AihotStoryReader
            story={event.storyDetail}
            headingId="event-detail-heading"
            allEvents={allEvents}
            reportArticleMap={reportArticleMap}
            primaryArticleId={event.primaryArticleId ?? primaryArticle?.id}
            reportSourceMap={reportSourceMap}
            eventIndex={eventIndex}
            onOpenFeature={onOpenArticle}
            onOpenEvent={onOpenEvent}
            originalUrl={safeOrigin}
            order={order}
            onOrderChange={onOrderChange}
            developmentsExpanded={developmentsExpanded}
            onDevelopmentsExpandedChange={onDevelopmentsExpandedChange}
            warmPaperTheme
            primaryContent={primaryContent}
            primaryMedia={event.primaryMedia}
          />
        ) : (
          <div className="aihot-reader-root wb-event-surface">
            <div className="wb-event-single-wrap">
              {hasNonAihotDevelopments && <StickyEventNav items={nonAihotNavItems} />}
              <section id="event-body" className="wb-event-primary-section">
                {primaryContent}
              </section>

              {hasNonAihotDevelopments && (
                <section
                  id="event-developments"
                  className="aihot-card mt-6"
                  aria-labelledby="event-developments-heading"
                >
                  <div className="aihot-card-head">
                    <div>
                      <h2 id="event-developments-heading" tabIndex={-1} className="aihot-card-title">
                        事件进展
                      </h2>
                      <p className="aihot-card-sub">{sortedTimelineDevelopments.length} 个进展</p>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      {developmentsExpanded && (
                        <select
                          className="aihot-select"
                          value={order}
                          onChange={(e) => onOrderChange(e.target.value as EventOrderValue)}
                          aria-label="事件进展排序"
                        >
                          <option value="desc">最新在前</option>
                          <option value="asc">最早在前</option>
                        </select>
                      )}
                      <button
                        type="button"
                        aria-expanded={developmentsExpanded}
                        onClick={() => onDevelopmentsExpandedChange(!developmentsExpanded)}
                        className="wb-dev-toggle-btn"
                      >
                        <span>
                          {developmentsExpanded
                            ? '收起进展'
                            : `展开全部 ${sortedTimelineDevelopments.length} 个进展`}
                        </span>
                        {developmentsExpanded ? (
                          <ChevronUp size={14} aria-hidden="true" />
                        ) : (
                          <ChevronDown size={14} aria-hidden="true" />
                        )}
                      </button>
                    </div>
                  </div>

                  {!developmentsExpanded && latestTimelineDev && (
                    <div className="wb-dev-collapsed-preview">
                      <span className="wb-dev-collapsed-badge">最新</span>
                      <time dateTime={latestTimelineDev.timeRaw} className="text-[12px] text-[var(--aihot-ink-4)]">
                        {latestTimelineDev.displayDate}
                      </time>
                      <span className="min-w-0 flex-1 truncate text-[13.5px] font-medium text-[var(--aihot-ink-2)]">
                        {latestTimelineDev.title}
                      </span>
                    </div>
                  )}

                  {developmentsExpanded && (
                    <ol className="aihot-dev-list">
                      {sortedTimelineDevelopments.map((item) => {
                        const isLatest = item.key === latestTimelineDev?.key;
                        return (
                          <li key={item.key} className="aihot-dev-item">
                            <span
                              className={`aihot-dev-dot${isLatest ? ' is-latest' : ''}`}
                              aria-hidden="true"
                            />
                            <time dateTime={item.timeRaw} className="block text-[12px] text-[var(--aihot-ink-4)]">
                              {item.displayDate}
                            </time>
                            <div className="mt-0.5 text-[15px] font-semibold leading-snug text-[var(--aihot-ink)]">
                              {item.title}
                            </div>
                            {item.summary && (
                              <p className="mt-1 text-[13.5px] leading-[1.68] text-[var(--aihot-ink-2)]">
                                {item.summary}
                              </p>
                            )}
                            <div className="mt-2 flex flex-wrap items-center gap-1.5">
                              {item.sources.map((src) => {
                                const matchedArticleId = reportArticleByUrl.get(normalizeUrlKey(src.url));
                                if (matchedArticleId) {
                                  return (
                                    <a
                                      key={src.url}
                                      href={featureHref(matchedArticleId)}
                                      onClick={(e) => followInternal(e, () => onOpenArticle(matchedArticleId))}
                                      title={src.angle || src.name}
                                      className="reading-para-source-link"
                                    >
                                      <span>{src.name}</span>
                                      <ChevronRight size={11} aria-hidden="true" />
                                    </a>
                                  );
                                }
                                return (
                                  <a
                                    key={src.url}
                                    href={src.url}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    title={src.angle || src.name}
                                    className="reading-para-source-link"
                                  >
                                    <span>{src.name}</span>
                                    <ArrowUpRight size={11} aria-hidden="true" />
                                  </a>
                                );
                              })}
                            </div>
                          </li>
                        );
                      })}
                    </ol>
                  )}
                </section>
              )}
            </div>
          </div>
        )}
      </main>

      <nav className="wb-mobile-reader-tools" aria-label="阅读工具">
        <button type="button" onClick={onBack}>
          <ArrowLeft size={17} aria-hidden="true" />
          返回
        </button>
        {onToggleSave && (
          <button type="button" onClick={onToggleSave} aria-pressed={saved}>
            <Bookmark size={17} aria-hidden="true" />
            {saved ? '已收藏' : '收藏'}
          </button>
        )}
        <button type="button" onClick={onCopyLink}>
          <Link2 size={17} aria-hidden="true" />
          分享链接
        </button>
        {safeOrigin && (
          <a href={safeOrigin} target="_blank" rel="noopener noreferrer">
            <ArrowUpRight size={17} aria-hidden="true" />
            原文
          </a>
        )}
      </nav>
    </div>
  );
}
