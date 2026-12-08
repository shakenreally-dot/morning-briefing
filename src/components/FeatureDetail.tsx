import { Fragment, type MouseEvent } from 'react';
import { ArrowLeft, ArrowRight, ArrowUpRight, Bookmark, Link2, List } from 'lucide-react';
import type {
  ReadingParagraph,
  WorkbenchCanonicalRef,
  WorkbenchFeatureEvent,
  WorkbenchRelatedItem,
} from '../types/news';
import { formatFlexibleTime } from '../utils/edition';
import {
  isSubstantiveText,
  normalizeCompareText,
  segmentNaturalParagraphs,
} from '../utils/prose';
import {
  collectFeatureSources,
  dedupeWorkbenchSources,
  featureHref,
  findFeatureEvent,
  homeHref,
  safeLink,
  storyHref,
} from '../utils/reading';
import { EvidenceTimeline } from './EvidenceTimeline';
import { photosByParagraph, SafeStoryPhoto, selectEditorialPhoto } from './SafeStoryPhoto';
import { AihotPageReader, OrderedBodyBlocks } from './AihotPageReader';
import { AihotStoryReader } from './AihotStoryReader';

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

function overviewSections(event: WorkbenchFeatureEvent) {
  const title = event.title;
  const bodyCandidate = event.body?.trim() || event.content?.trim();
  if (bodyCandidate && isSubstantiveText(bodyCandidate, title)) {
    return [{ title: '', paragraphs: segmentNaturalParagraphs(bodyCandidate, { title }) }];
  }

  const overview = event.overview;
  if (typeof overview === 'string' && isSubstantiveText(overview, title)) {
    return [{ title: '', paragraphs: segmentNaturalParagraphs(overview, { title }) }];
  }
  const structured = typeof overview === 'object' ? overview : undefined;
  const sections = [
    {
      title: '背景',
      paragraphs: segmentNaturalParagraphs(structured?.background?.trim() || event.background, { title }),
    },
    {
      title: '近况',
      paragraphs: segmentNaturalParagraphs(
        structured?.recent?.trim() || structured?.current?.trim() || event.recent,
        { title },
      ),
    },
  ].filter((section) => section.paragraphs.length > 0);
  if (sections.length) return sections;

  const summaryCandidate = structured?.summary?.trim() || event.summary;
  const summary = segmentNaturalParagraphs(summaryCandidate, { title });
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
  const article = event.format === 'article';
  const guideParagraphs = normalizeGuide(event.guide, event.title);
  const compiledParagraphs = normalizeStructuredParagraphs(event.paragraphs);
  const sections = compiledParagraphs.length > 0 ? [] : overviewSections(event);
  const allBodyParagraphs =
    compiledParagraphs.length > 0
      ? compiledParagraphs.map((p) => p.text)
      : sections.flatMap((section) => section.paragraphs);
  const inlinePhotos = photosByParagraph(
    allBodyParagraphs,
    event.photos,
    compiledParagraphs.length > 0 ? compiledParagraphs.map((p) => p.sources) : [],
  );
  let paragraphOffset = 0;

  const isAihot =
    event.origin?.toLowerCase() === 'aihot' ||
    event.attribution?.name?.toUpperCase() === 'AIHOT' ||
    event.id.startsWith('aihot-');
  const originLabel = '精选';
  const externalCandidates = [
    event.originalUrl,
    event.upstreamOriginalUrl,
    event.sourceUrl,
    event.attribution?.url,
    event.canonicalUrl,
    event.url,
  ];
  const aihotEntryUrl = isAihot
    ? [event.detailUrl, event.sourceUrl, event.attribution?.url].map((u) => aihotUrl(u, !article)).find(Boolean)
    : undefined;
  const originalUrl = isAihot
    ? externalCandidates.map(safeLink).find((u) => Boolean(u && !aihotUrl(u))) ?? aihotEntryUrl
    : externalCandidates.map(safeLink).find(Boolean);

  // Strict 1:1 AIHOT single-item page: aihotPage is the sole visible content inside main
  if (event.aihotPage) {
    const mobileOriginal = safeLink(event.aihotPage.source?.url || originalUrl || aihotEntryUrl);
    return (
      <div className="wb-shell wb-feature-detail">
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

        <main id="main" tabIndex={-1}>
          <AihotPageReader
            page={event.aihotPage}
            headingId="feature-detail-heading"
            allEvents={allEvents}
            onOpenFeature={onOpenFeature}
            originalUrl={mobileOriginal}
          />
        </main>

        <nav className="wb-mobile-reader-tools" aria-label="精选阅读工具">
          <button type="button" onClick={onBack}>
            <ArrowLeft size={17} aria-hidden="true" />
            返回
          </button>
          <button type="button" onClick={onToggleSave} aria-pressed={saved}>
            <Bookmark size={17} aria-hidden="true" />
            {saved ? '已收藏' : '收藏'}
          </button>
          <button type="button" onClick={onCopyLink}>
            <Link2 size={17} aria-hidden="true" />
            分享链接
          </button>
          {mobileOriginal && (
            <a href={mobileOriginal} target="_blank" rel="noopener noreferrer">
              <ArrowUpRight size={17} aria-hidden="true" />
              原文
            </a>
          )}
        </nav>
      </div>
    );
  }

  // Native AIHOT Story Detail (story.tsx 1:1)
  if (event.storyDetail) {
    const storyOrigin = safeLink(aihotEntryUrl || event.sourceUrl);
    return (
      <div className="wb-shell wb-feature-detail">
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

        <main id="main" tabIndex={-1}>
          <AihotStoryReader
            story={event.storyDetail}
            headingId="feature-detail-heading"
            allEvents={allEvents}
            onOpenFeature={onOpenFeature}
            originalUrl={storyOrigin}
          />
        </main>

        <nav className="wb-mobile-reader-tools" aria-label="专题阅读工具">
          <button type="button" onClick={onBack}>
            <ArrowLeft size={17} aria-hidden="true" />
            返回
          </button>
          <button type="button" onClick={onToggleSave} aria-pressed={saved}>
            <Bookmark size={17} aria-hidden="true" />
            {saved ? '已收藏' : '收藏'}
          </button>
          <button type="button" onClick={onCopyLink}>
            <Link2 size={17} aria-hidden="true" />
            分享链接
          </button>
          {storyOrigin && (
            <a href={storyOrigin} target="_blank" rel="noopener noreferrer">
              <ArrowUpRight size={17} aria-hidden="true" />
              AIHOT
            </a>
          )}
        </nav>
      </div>
    );
  }
  const canonical = validBriefing(event.canonical) ? event.canonical : undefined;
  const timeline = event.timeline ?? [];
  const coverInTimeline =
    isAihot &&
    event.media?.src &&
    timeline.some((row) => (row.media?.src || row.media?.url) === event.media?.src);
  const sources = collectFeatureSources(event).filter((source) => !isAihot || !aihotUrl(source.url));
  const timelineLabel = formatFlexibleTime(
    event.exactTime === false ? event.timelineAt?.slice(0, 10) : event.timelineAt,
  );
  const updatedLabel = formatFlexibleTime(
    event.exactTime === false ? event.updatedAt?.slice(0, 10) : event.updatedAt,
  );
  const publishedLabel = formatFlexibleTime(
    event.exactTime === false ? event.publishedAt?.slice(0, 10) : event.publishedAt,
  );
  const timelineBasisText =
    event.timeBasis === 'timeline' || event.timeBasis === 'discovered' ? '收录' : '发表';
  const mainPhoto = selectEditorialPhoto(event.media, 'detail');
  const timelineHeading = event.evidenceTimeline?.length
    ? 'feature-evidence-heading'
    : 'feature-timeline-heading';
  const hasTimeline = Boolean(timeline.length || event.evidenceTimeline?.length);
  const reason = event.reason?.trim();
  const hasReason =
    Boolean(reason) &&
    isSubstantiveText(reason, event.title) &&
    normalizeCompareText(reason) !== normalizeCompareText(event.summary) &&
    reason !== 'AIHOT 精选事件';
  const hasSummarySupplement =
    Boolean(event.summary?.trim()) &&
    compiledParagraphs.length === 0 &&
    Boolean(event.body || event.content || event.overview) &&
    isSubstantiveText(event.summary, event.title) &&
    !allBodyParagraphs.some((p) => normalizeCompareText(p).includes(normalizeCompareText(event.summary)));
  const summarySupplementParagraphs = hasSummarySupplement
    ? segmentNaturalParagraphs(event.summary, { title: event.title })
    : [];
  const bodyBlocks = Array.isArray(event.bodyBlocks) ? event.bodyBlocks : [];
  const guideSources = dedupeWorkbenchSources(event.guideSources);
  const coverInBodyBlocks =
    Boolean(mainPhoto?.src) &&
    bodyBlocks.some(
      (b) => b.kind === 'image' && (b.photo?.src || b.photo?.url) === mainPhoto?.src,
    );
  const hasAnySubstantiveBody = Boolean(
    guideParagraphs.length > 0 ||
      bodyBlocks.length > 0 ||
      compiledParagraphs.length > 0 ||
      sections.length > 0 ||
      hasReason ||
      hasTimeline ||
      event.keyPoints?.length,
  );

  const jump = (id: string) => {
    const heading = document.getElementById(id);
    heading?.focus({ preventScroll: true });
    heading?.scrollIntoView({ block: 'start' });
  };

  const related = (event.related ?? []).flatMap((item) => {
    const title = item.title?.trim();
    if (!title) return [];
    const linkedFeature = item.id ? findFeatureEvent(allEvents, item.id) : undefined;
    if (linkedFeature?.id === event.id) return [];
    const fromBriefing = relatedBriefing(item);
    const externalUrl = safeLink(item.url);
    const briefingHref =
      fromBriefing &&
      storyHref(fromBriefing.date, { id: fromBriefing.id }, fromBriefing.kind === 'update');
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
    <div className="wb-shell wb-feature-detail">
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

      <main id="main" tabIndex={-1} className="reading-detail px-4 py-6 sm:px-8 sm:py-8 lg:px-11">
        <header className="border-b border-[var(--rule-hairline)] pb-5">
          <div className="reading-kicker">
            {originLabel && <span>{originLabel}</span>}
            {event.category && <span>{event.category}</span>}
            {Number.isInteger(event.hotRank) && <span>热点 #{event.hotRank}</span>}
            {typeof event.heat === 'number' && <span>{event.heat} 热度</span>}
          </div>
          <h1
            id="feature-detail-heading"
            tabIndex={-1}
            className="font-serif-headline mt-2 break-words text-[1.75rem] font-semibold leading-[1.28] text-[var(--ink-primary)] sm:text-[2.35rem]"
          >
            {event.title}
          </h1>
          {event.originalTitle && event.originalTitle !== event.title && (
            <p className="font-ui mt-2 text-[13.5px] leading-relaxed text-[var(--ink-muted)]">
              {event.originalTitle}
            </p>
          )}
          <div className="wb-meta-line mt-3">
            {timelineLabel && (
              <time dateTime={event.timelineAt}>
                {timelineBasisText} {timelineLabel}
              </time>
            )}
            {publishedLabel && publishedLabel !== timelineLabel && (
              <time dateTime={event.publishedAt}>
                {article ? '原文发表' : '首报'} {publishedLabel}
              </time>
            )}
            {!timelineLabel && updatedLabel && updatedLabel !== publishedLabel && (
              <time dateTime={event.updatedAt}>
                {article ? '更新' : '更新'} {updatedLabel}
              </time>
            )}
            {!article && typeof event.reportCount === 'number' && (
              <span>{event.reportCount} 篇报道</span>
            )}
            {!article && typeof event.sourceCount === 'number' && (
              <span>{event.sourceCount} 个来源</span>
            )}
            {originalUrl && (
              <a
                href={originalUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 font-medium text-[var(--accent-coral-deep)] hover:underline"
              >
                {isAihot ? (article ? 'AIHOT 条目' : '打开 AIHOT 专题') : '阅读原文'}
                <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
              </a>
            )}
            {canonical && (
              <a
                href={storyHref(canonical.date, canonical, canonical.kind === 'update')}
                onClick={(e) =>
                  followLink(e, () =>
                    onOpenCanonicalStory(canonical.date, canonical.id, canonical.kind === 'update'),
                  )
                }
                className="inline-flex items-center gap-1 font-medium text-[var(--accent-coral-deep)] hover:underline"
              >
                {canonical.kind === 'update' ? '阅读日间更新' : '阅读晨间简报'} · {canonical.date}
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </a>
            )}
          </div>
          {!article && hasTimeline && (
            <nav className="wb-feature-jump" aria-label="专题阅读位置">
              <button type="button" onClick={() => jump('feature-overview-heading')}>
                概览
              </button>
              <button type="button" onClick={() => jump(timelineHeading)}>
                时间线
              </button>
              {sources.length > 0 && (
                <button type="button" onClick={() => jump('feature-sources-heading')}>
                  报道来源
                </button>
              )}
            </nav>
          )}
        </header>

        <div className="reading-detail-grid mt-6">
          <article className="reading-detail-prose space-y-7" aria-labelledby="feature-detail-heading">
            {mainPhoto && !coverInTimeline && !coverInBodyBlocks && (
              <SafeStoryPhoto
                photo={mainPhoto}
                className={
                  mainPhoto.aspect === 'portrait' || mainPhoto.editorialValue?.placement !== 'large'
                    ? 'max-w-sm'
                    : ''
                }
                priority
              />
            )}

            {guideParagraphs.length > 0 && (
              <section className="reading-guide-card" aria-labelledby="feature-guide-heading">
                <div className="font-ui mb-2 flex flex-wrap items-center justify-between gap-2">
                  <h2
                    id="feature-guide-heading"
                    className="text-[12px] font-bold tracking-[0.1em] uppercase text-[var(--accent-coral-deep)]"
                  >
                    {event.readingKind || (isAihot ? 'AI 导读' : '记者导读')}
                  </h2>
                  {event.guideByline && (
                    <span className="text-[11.5px] text-[var(--ink-muted)]">{event.guideByline}</span>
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

            {hasReason && (
              <section className="reading-guide-card" aria-labelledby="feature-reason-heading">
                <h2
                  id="feature-reason-heading"
                  className="font-ui mb-2 text-[12px] font-bold tracking-[0.1em] uppercase text-[var(--accent-coral-deep)]"
                >
                  推荐理由
                </h2>
                <div className="reading-prose reading-guide-prose">
                  {segmentNaturalParagraphs(reason, { title: event.title }).map((para, i) => (
                    <p key={i}>{para}</p>
                  ))}
                </div>
              </section>
            )}

            {bodyBlocks.length > 0 ? (
              <section aria-labelledby="feature-overview-heading">
                <div className="reading-body-header">
                  <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
                    {event.byline && (
                      <span className="font-semibold text-[var(--ink-primary)]">{event.byline}</span>
                    )}
                    {event.translationByline && (
                      <span className="text-[var(--ink-muted)]">{event.translationByline}</span>
                    )}
                    {event.licenseName && (
                      safeLink(event.licenseEvidenceUrl) ? (
                        <a
                          href={safeLink(event.licenseEvidenceUrl)}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="hover:underline"
                          title={event.licenseEvidenceLocator}
                        >
                          {event.licenseName}
                        </a>
                      ) : (
                        <span>{event.licenseName}</span>
                      )
                    )}
                  </div>
                </div>
                <div className="aihot-reader-root">
                  <div className="aihot-prose">
                    <OrderedBodyBlocks
                      blocks={bodyBlocks}
                      keyPrefix="feat-blk"
                      allEvents={allEvents}
                      onOpenFeature={onOpenFeature}
                      showImageCredit
                    />
                  </div>
                </div>
              </section>
            ) : compiledParagraphs.length > 0 ? (
              <section aria-labelledby="feature-overview-heading">
                <h2
                  id="feature-overview-heading"
                  tabIndex={-1}
                  className="reading-section-title"
                >
                  {article ? '报道正文' : '事件综述'}
                </h2>
                <div className="reading-prose">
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
                          className={photo.editorialValue?.placement === 'large' ? 'my-4' : 'my-4 max-w-sm'}
                        />
                      ))}
                    </Fragment>
                  ))}
                </div>
              </section>
            ) : sections.length > 0 ? (
              <section aria-labelledby="feature-overview-heading">
                <h2
                  id="feature-overview-heading"
                  tabIndex={-1}
                  className="reading-section-title"
                >
                  {article ? (event.body || event.content ? '报道正文' : '报道摘要') : '事件综述'}
                </h2>
                {sections.map((section) => {
                  const start = paragraphOffset;
                  paragraphOffset += section.paragraphs.length;
                  return (
                    <div key={section.title || 'main'} className="reading-prose">
                      {section.title && (
                        <h3 className="font-serif-headline mb-2 mt-4 text-[1.08rem] font-semibold text-[var(--ink-primary)]">
                          {section.title}
                        </h3>
                      )}
                      {section.paragraphs.map((paragraph, index) => (
                        <Fragment key={index}>
                          <p className="reading-para-block">{paragraph}</p>
                          {inlinePhotos.get(start + index)?.map((photo) => (
                            <SafeStoryPhoto
                              key={photo.src}
                              photo={photo}
                              className={photo.editorialValue?.placement === 'large' ? 'my-4' : 'my-4 max-w-sm'}
                            />
                          ))}
                        </Fragment>
                      ))}
                    </div>
                  );
                })}
              </section>
            ) : null}

            {summarySupplementParagraphs.length > 0 && (
              <section aria-labelledby="feature-summary-heading">
                <h2 id="feature-summary-heading" className="reading-section-title">
                  摘要补充
                </h2>
                <div className="reading-prose">
                  {summarySupplementParagraphs.map((para, idx) => (
                    <p key={idx} className="reading-para-block">
                      {para}
                    </p>
                  ))}
                </div>
              </section>
            )}

            {event.keyPoints && event.keyPoints.length > 0 && (
              <section aria-labelledby="feature-keypoints-heading">
                <h2 id="feature-keypoints-heading" className="reading-section-title">
                  核心要点
                </h2>
                <ul className="reading-bullet-list">
                  {event.keyPoints.map((point, idx) => (
                    <li key={idx}>{point}</li>
                  ))}
                </ul>
              </section>
            )}

            {!hasAnySubstantiveBody && (
              <div className="reading-limited-banner" role="note">
                <p>当前档案仅收录标题与来源线索，暂缺可供展开的正文或综述内容。</p>
                {originalUrl && (
                  <a
                    href={originalUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="mt-2 inline-flex items-center gap-1 font-semibold text-[var(--accent-coral-deep)] hover:underline"
                  >
                    <span>{isAihot ? '前往 AIHOT 查看原条目' : '查看原文'}</span>
                    <ArrowUpRight size={15} />
                  </a>
                )}
              </div>
            )}

            <EvidenceTimeline entries={event.evidenceTimeline} id="feature-evidence" />

            {timeline.length > 0 && (
              <section id="feature-timeline" aria-labelledby="feature-timeline-heading">
                <h2 id="feature-timeline-heading" tabIndex={-1} className="reading-section-title">
                  {isAihot || event.evidenceTimeline?.length ? '报道时间线' : '事件时间线'}
                </h2>
                <div className="timeline-rail">
                  <span className="timeline-rail-line" aria-hidden="true" />
                  <ol className="space-y-6 pl-5">
                    {timeline.map((entry, index) => {
                      const timestamp = entry.at?.trim() || entry.date;
                      const timeLabel = formatFlexibleTime(timestamp);
                      const entrySources = dedupeWorkbenchSources(entry.sources);
                      const sourceUrl = safeLink(entry.sourceUrl);
                      const candidate = { ...entry.media, src: entry.media?.src || entry.media?.url };
                      const media = selectEditorialPhoto(candidate, 'detail');
                      const entryCanonical = validBriefing(entry.canonical) ? entry.canonical : undefined;
                      const showSourceUrl = sourceUrl && !entrySources.some((source) => source.url === sourceUrl);
                      const entryParas = segmentNaturalParagraphs(
                        entry.summary?.trim() || entry.text,
                        { title: entry.title },
                      );

                      return (
                        <li key={index} className="relative min-w-0">
                          <span
                            className="absolute -left-[19px] top-[7px] h-2 w-2 rounded-full border-2 border-[var(--accent-coral)] bg-[var(--paper-canvas)]"
                            aria-hidden="true"
                          />
                          {timeLabel && (
                            <time
                              dateTime={timestamp}
                              className="font-ui block text-[12px] font-semibold text-[var(--accent-coral-deep)]"
                            >
                              {timeLabel}
                            </time>
                          )}
                          {entry.title && (
                            <h3 className="font-serif-headline mt-1 text-[1.1rem] font-semibold leading-snug text-[var(--ink-primary)]">
                              {entry.title}
                            </h3>
                          )}
                          {entryParas.length > 0 && (
                            <div className="reading-prose mt-2">
                              {entryParas.map((paragraph, paragraphIndex) => (
                                <p key={paragraphIndex} className="reading-para-block">
                                  {paragraph}
                                </p>
                              ))}
                            </div>
                          )}
                          {media && (
                            <SafeStoryPhoto
                              photo={media}
                              className={media.editorialValue?.placement === 'large' ? 'mt-3' : 'mt-3 max-w-sm'}
                            />
                          )}
                          {(entrySources.length > 0 || showSourceUrl || entryCanonical) && (
                            <div className="mt-2.5 flex flex-wrap gap-1.5">
                              {entrySources.map((source) => (
                                <a
                                  key={source.url}
                                  href={source.url}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="reading-para-source-link"
                                  title={source.locator || source.angle}
                                >
                                  {aihotUrl(source.url) && isAihot ? 'AIHOT 条目' : source.name}
                                  <ArrowUpRight className="h-3 w-3" aria-hidden="true" />
                                </a>
                              ))}
                              {showSourceUrl && (
                                <a
                                  href={sourceUrl}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="reading-para-source-link"
                                >
                                  {aihotUrl(sourceUrl) ? 'AIHOT 条目' : '报道原文'}
                                  <ArrowUpRight className="h-3 w-3" aria-hidden="true" />
                                </a>
                              )}
                              {entryCanonical && (
                                <a
                                  href={storyHref(
                                    entryCanonical.date,
                                    entryCanonical,
                                    entryCanonical.kind === 'update',
                                  )}
                                  onClick={(e) =>
                                    followLink(e, () =>
                                      onOpenCanonicalStory(
                                        entryCanonical.date,
                                        entryCanonical.id,
                                        entryCanonical.kind === 'update',
                                      ),
                                    )
                                  }
                                  className="reading-para-source-link"
                                >
                                  {entryCanonical.kind === 'update' ? '日间更新' : '晨间简报'} ·{' '}
                                  {entryCanonical.date}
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
                <h2 id="feature-related-heading" className="reading-section-title">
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
                          <span className="font-serif-headline block font-semibold text-[var(--ink-primary)] group-hover:text-[var(--accent-coral-deep)]">
                            {title}
                          </span>
                          {label && (
                            <span className="font-ui block text-[12px] text-[var(--ink-muted)]">
                              {label}
                            </span>
                          )}
                        </span>
                        {open ? (
                          <ArrowRight className="h-4 w-4 shrink-0 text-[var(--accent-coral)]" aria-hidden="true" />
                        ) : (
                          <ArrowUpRight className="h-4 w-4 shrink-0 text-[var(--accent-coral)]" aria-hidden="true" />
                        )}
                      </a>
                    </li>
                  ))}
                </ul>
              </section>
            )}
          </article>

          {sources.length > 0 && (
            <aside className="reading-sources" aria-labelledby="feature-sources-heading">
              <div className="reading-sources-heading">
                <h2 id="feature-sources-heading" tabIndex={-1}>
                  报道来源
                </h2>
                <span>{sources.length} 个链接</span>
              </div>
              <ul>
                {sources.map((source) => {
                  const published = formatFlexibleTime(source.publishedAt);
                  const evidence = [...new Set([source.angle, source.locator].filter(Boolean))].join(' · ');
                  return (
                    <li key={source.url}>
                      <a href={source.url} target="_blank" rel="noopener noreferrer">
                        {source.name}
                        <ArrowUpRight size={15} aria-hidden="true" />
                      </a>
                      {evidence && <p>{evidence}</p>}
                      {published && <time dateTime={source.publishedAt}>{published}</time>}
                    </li>
                  );
                })}
              </ul>
            </aside>
          )}
        </div>
      </main>

      <nav className="wb-mobile-reader-tools" aria-label="精选阅读工具">
        <button type="button" onClick={onBack}>
          <ArrowLeft size={17} aria-hidden="true" />
          返回
        </button>
        <button type="button" onClick={onToggleSave} aria-pressed={saved}>
          <Bookmark size={17} aria-hidden="true" />
          {saved ? '已收藏' : '收藏'}
        </button>
        {hasTimeline && (
          <button type="button" onClick={() => jump(timelineHeading)}>
            <List size={17} aria-hidden="true" />
            时间线
          </button>
        )}
        <button type="button" onClick={onCopyLink}>
          <Link2 size={17} aria-hidden="true" />
          分享链接
        </button>
        {originalUrl && (
          <a href={originalUrl} target="_blank" rel="noreferrer">
            <ArrowUpRight size={17} aria-hidden="true" />
            {isAihot ? 'AIHOT' : '原文'}
          </a>
        )}
      </nav>
    </div>
  );
}
