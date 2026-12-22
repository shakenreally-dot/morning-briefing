import { Fragment, type MouseEvent, type ReactNode } from 'react';
import {
  Archive,
  ArrowLeft,
  ArrowRight,
  ArrowUpRight,
  Bookmark,
  Check,
  CircleDot,
  Link2,
  List,
  RefreshCw,
  Search,
} from 'lucide-react';
import type {
  EditionUpdates,
  IssueData,
  ReadingArticle,
  ReadingParagraph,
  RelatedEvent,
  SectionCode,
  Story,
  StorySource,
  WorkbenchFeatureEvent,
} from '../types/news';
import {
  formatCoverageWindow,
  formatMastheadDate,
  formatStoryTime,
  getBriefingSectionMeta,
  getSectionMeta,
  getSectionStories,
  mapStoryToBriefingSection,
  SECTIONS,
} from '../utils/edition';
import {
  countMedia,
  dedupeWorkbenchSources,
  hasStoryMark,
  normalizeUrlKey,
  safeLink,
  sourcesForStory,
  storyHref,
  storySources,
} from '../utils/reading';
import {
  buildConciseAbstract,
  isSubstantiveText,
  normalizeCompareText,
  segmentNaturalParagraphs,
} from '../utils/prose';
import { DataGraphicCard } from './DataGraphicCard';
import { readerBlocks } from '../utils/translatedLists';
import { ImportanceBadge } from './ImportanceBadge';
import { EvidenceTimeline } from './EvidenceTimeline';
import { JumpToBody, PicturePreview, ReaderPhotos } from './ReaderPhotos';
import { photosByParagraph, SafeStoryPhoto, selectEditorialPhoto } from './SafeStoryPhoto';
import {
  AihotPageReader,
  collectBlockImageKeys,
  isMediaDuplicateOfKeys,
  OrderedBodyBlocks,
} from './AihotPageReader';

export type ReadingView = 'paper' | 'saved' | 'archive';
/** Keep two short, balanced Chinese headline clauses together at a natural pause. */
export function ArticleTitle({ title }: { title: string }) {
  const pair = title.match(/^([^，。！？]{6,10}，)([^，。！？]{6,11})$/u);
  if (!pair) return title;
  return <><span className="min-[360px]:inline-block max-w-full">{pair[1]}</span><wbr /><span className="min-[360px]:inline-block max-w-full">{pair[2]}</span></>;
}

export type OpenStory = (story: Story, edition: string, update?: boolean) => void;

export interface StoryItem {
  story: Story;
  edition: string;
  update?: boolean;
}

interface MastheadProps {
  issue: IssueData;
  section: SectionCode;
  view: ReadingView;
  readCount: number;
  savedCount: number;
  onSection: (section: SectionCode) => void;
  onView: (view: ReadingView) => void;
  onSearch: () => void;
  onRefresh: () => void;
}

export function ReadingMasthead({
  issue,
  section,
  view,
  readCount,
  savedCount,
  onSection,
  onView,
  onSearch,
  onRefresh,
}: MastheadProps) {
  return (
    <header className="reading-header">
      <div className="reading-utility">
        <time dateTime={issue.date}>{formatMastheadDate(issue.date)}</time>
        <div className="reading-utility-actions">
          <button type="button" onClick={onSearch} aria-label="搜索本期">
            <Search size={16} />
            <span>搜索</span>
          </button>
          <button
            type="button"
            onClick={() => onView('saved')}
            aria-current={view === 'saved' ? 'page' : undefined}
            aria-label={`收藏（${savedCount}）`}
          >
            <Bookmark size={16} />
            <span>收藏{savedCount > 0 ? ` ${savedCount}` : ''}</span>
          </button>
          <button
            type="button"
            onClick={() => onView('archive')}
            aria-current={view === 'archive' ? 'page' : undefined}
            aria-label="往期报刊"
          >
            <Archive size={16} />
            <span>往期</span>
          </button>
          <button type="button" onClick={onRefresh} aria-label="检查更新">
            <RefreshCw size={16} />
            <span>刷新</span>
          </button>
        </div>
      </div>
      <div className="reading-nameplate">
        <button
          type="button"
          onClick={() => onSection('A1')}
          className="reading-wordmark"
          aria-label="晨间简报 · 当期头版"
        >
          晨间简报
        </button>
        <div className="reading-edition-mark">
          <b>{issue.preview ? '试刊' : issue.issueNumber}</b>
          <span>
            已读 {readCount} / {issue.storyCount}
          </span>
        </div>
      </div>
      <nav className="reading-nav" aria-label="报纸版面">
        {SECTIONS.map((item) => (
          <button
            key={item.code}
            type="button"
            aria-current={view === 'paper' && section === item.code ? 'page' : undefined}
            onClick={() => onSection(item.code)}
          >
            {item.code === 'A1' ? '头版' : item.name}
          </button>
        ))}
      </nav>
    </header>
  );
}

function follow(event: MouseEvent<HTMLAnchorElement>, action: () => void) {
  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  action();
}

function StoryLink({
  item,
  onOpen,
  className,
  children,
}: {
  item: StoryItem;
  onOpen: OpenStory;
  className?: string;
  children: ReactNode;
}) {
  return (
    <a
      href={storyHref(item.edition, item.story, item.update)}
      className={className}
      onClick={(event) => follow(event, () => onOpen(item.story, item.edition, item.update))}
    >
      {children}
    </a>
  );
}

function updateLabel(story: Story) {
  if (story.financeSourceDigest) return '财经精选';
  if (story.updateKind === 'supplement') return '日报补录';
  return story.updateKind === 'breaking' ? '突发' : '最新进展';
}

function StoryMetaLine({
  story,
  read,
  sourceCount,
}: {
  story: Story;
  read?: boolean;
  sourceCount?: number;
}) {
  const label = story.researchMeta?.institution || story.authority?.label;
  const time = formatStoryTime(story.published, story.exact_time).replace('北京时间 ', '');
  const addedTime = story.addedAt
    ? formatStoryTime(story.addedAt, story.addedAt.includes('T')).replace('北京时间 ', '')
    : '';
  return (
    <div className="reading-story-meta">
      {story.updateKind && <span className="reading-update-label">{updateLabel(story)}</span>}
      {label && <span>{label}</span>}
      {addedTime && <time dateTime={story.addedAt}>补入 {addedTime}</time>}
      {time && (
        <time dateTime={story.published}>
          {addedTime ? `原报 ${time}` : time}
        </time>
      )}
      {typeof sourceCount === 'number' && sourceCount > 1 && <span>{sourceCount} 个独立来源</span>}
      {read && (
        <span className="reading-read-label">
          <Check size={13} />
          已读
        </span>
      )}
    </div>
  );
}

export function ScanList({
  items,
  readIds,
  skippedIds,
  getSources,
  onOpen,
}: {
  items: StoryItem[];
  readIds: Set<string>;
  skippedIds?: Set<string>;
  getSources?: (item: StoryItem) => StorySource[];
  onOpen: OpenStory;
}) {
  return (
    <ul className="reading-rows">
      {items.map((item) => {
        const { story } = item;
        const seen = hasStoryMark(readIds, story);
        const muted = skippedIds && hasStoryMark(skippedIds, story);
        return (
          <li
            key={storyHref(item.edition, story, item.update)}
            id={item.update ? 'update-' + story.id : 'story-' + story.id}
            className={muted ? 'reading-row is-muted' : 'reading-row'}
          >
            <StoryLink item={item} onOpen={onOpen} className="reading-row-link">
              <div className="reading-row-content">
                <span className={'reading-row-title' + (seen ? ' is-read' : '')}>{story.title}</span>
                <StoryMetaLine
                  story={story}
                  read={seen}
                  sourceCount={countMedia(getSources?.(item) ?? storySources(story))}
                />
              </div>
              <ArrowUpRight className="reading-row-arrow" size={16} aria-hidden="true" />
            </StoryLink>
          </li>
        );
      })}
    </ul>
  );
}

export function MorningHero({
  issue,
  updates,
  readIds,
  onOpen,
}: {
  issue: IssueData;
  updates: EditionUpdates | null;
  readIds: Set<string>;
  onOpen: OpenStory;
}) {
  const priorities = getSectionStories(issue.events, 'A1');
  const [lead, ...others] = priorities.length ? priorities : issue.events;
  if (!lead) return null;
  const companions = others.slice(0, 3);
  const leadPhoto = selectEditorialPhoto(lead.media, 'lead');
  const highlighted = !leadPhoto
    ? companions.find((story) => Boolean(selectEditorialPhoto(story.media, 'feed')))
    : undefined;
  const highlightedPhoto = highlighted ? selectEditorialPhoto(highlighted.media, 'feed') : undefined;
  const leadAbstract = buildConciseAbstract(lead.summary, {
    title: lead.title,
    maxChars: 210,
    maxSentences: 3,
  });
  return (
    <section className="reading-hero" aria-label="本期要闻">
      <div className="reading-hero-main">
        <div className="reading-kicker">
          <span>本期头条</span>
          <span>{getSectionMeta(lead.section).name}</span>
        </div>
        <h1>
          <StoryLink item={{ story: lead, edition: issue.id }} onOpen={onOpen}>
            {lead.title}
          </StoryLink>
        </h1>
        {leadAbstract && <p className="reading-hero-excerpt">{leadAbstract}</p>}
        <StoryMetaLine
          story={lead}
          sourceCount={countMedia(sourcesForStory(updates, lead))}
          read={hasStoryMark(readIds, lead)}
        />
        <StoryLink
          item={{ story: lead, edition: issue.id }}
          onOpen={onOpen}
          className="reading-lead-action"
        >
          阅读详情 <ArrowRight size={17} />
        </StoryLink>
        {leadPhoto && (
          <SafeStoryPhoto
            photo={leadPhoto}
            card
            priority
            className={
              leadPhoto.editorialValue?.placement === 'small'
                ? 'mt-4 max-w-[320px]'
                : 'mt-4 max-w-[710px]'
            }
            aspectClassName={
              leadPhoto.editorialValue?.placement === 'small' ? 'aspect-[4/3]' : 'aspect-[16/10]'
            }
          />
        )}
      </div>
      {companions.length > 0 && (
        <aside className="reading-hero-rail" aria-label="重点速览">
          <h2>重点速览</h2>
          {highlighted && (
            <StoryLink
              item={{ story: highlighted, edition: issue.id }}
              onOpen={onOpen}
              className="reading-rail-feature"
            >
              {highlightedPhoto && (
                <SafeStoryPhoto
                  photo={highlightedPhoto}
                  card
                  priority
                  aspectClassName="aspect-[16/9]"
                />
              )}
              <span>{highlighted.title}</span>
            </StoryLink>
          )}
          <ul className="reading-rail-rows">
            {companions
              .filter((story) => story !== highlighted)
              .map((story) => (
                <li key={story.id}>
                  <StoryLink item={{ story, edition: issue.id }} onOpen={onOpen}>
                    <span>{story.title}</span>
                    <ArrowUpRight size={14} aria-hidden="true" />
                  </StoryLink>
                </li>
              ))}
          </ul>
        </aside>
      )}
    </section>
  );
}

export function DailyUpdates({
  updates,
  readIds,
  onOpen,
}: {
  updates: EditionUpdates;
  readIds: Set<string>;
  onOpen: OpenStory;
}) {
  if (!updates.events.length) return null;
  return (
    <section className="reading-updates" aria-labelledby="daily-updates-title">
      <div className="reading-updates-heading">
        <h2 id="daily-updates-title">
          <CircleDot size={16} />
          出刊后新进展
        </h2>
        <time dateTime={updates.updatedAt}>{formatStoryTime(updates.updatedAt, true)}</time>
      </div>
      <ScanList
        items={updates.events.map((story) => ({ story, edition: updates.date, update: true }))}
        readIds={readIds}
        onOpen={onOpen}
      />
    </section>
  );
}

function normalizeGuideParagraphs(guide?: string | string[]): string[] {
  if (!guide) return [];
  if (Array.isArray(guide)) {
    return guide.map((g) => g.trim()).filter(Boolean);
  }
  return guide
    .split(/\n\s*\n|\n/)
    .map((g) => g.trim())
    .filter(Boolean);
}

function normalizeReadingParagraphs(
  paragraphs?: Array<ReadingParagraph | string>,
) {
  if (!Array.isArray(paragraphs)) return [];
  const out: Array<{
    text: string;
    sources: ReturnType<typeof dedupeWorkbenchSources>;
    role?: 'judgment' | 'reason';
  }> = [];
  for (const p of paragraphs) {
    if (typeof p === 'string' && p.trim()) {
      out.push({ text: p.trim(), sources: [] });
    } else if (p && typeof p === 'object' && typeof p.text === 'string' && p.text.trim()) {
      out.push({
        text: p.text.trim(),
        sources: dedupeWorkbenchSources(p.sources),
        role: 'role' in p && (p.role === 'judgment' || p.role === 'reason') ? p.role : undefined,
      });
    }
  }
  return out;
}

function mergeArticleSources(
  baseSources: StorySource[],
  readingArticle?: ReadingArticle,
): StorySource[] {
  const merged = new Map<string, StorySource>();
  for (const src of baseSources) {
    const url = safeLink(src.url);
    if (!url) continue;
    merged.set(normalizeUrlKey(url), { ...src, url });
  }

  if (readingArticle) {
    const extraRefs = [
      ...(readingArticle.guideSources ?? []),
      ...(readingArticle.paragraphs ?? []).flatMap((p) =>
        typeof p === 'object' && p && Array.isArray(p.sources) ? p.sources : [],
      ),
      ...(readingArticle.sourceUrl
        ? [
            {
              name: readingArticle.sourceName,
              url: readingArticle.sourceUrl,
            },
          ]
        : []),
    ];
    for (const ref of dedupeWorkbenchSources(extraRefs)) {
      const key = normalizeUrlKey(ref.url);
      const previous = merged.get(key);
      merged.set(key, {
        label: previous?.label || ref.name,
        url: previous?.url || ref.url,
        publishedAt: previous?.publishedAt || ref.publishedAt,
        angle: previous?.angle || (ref.locator ? `原文定位 · ${ref.locator}` : undefined),
      });
    }
  }

  return [...merged.values()];
}

export function StoryDetail({
  item,
  rawStory,
  sources,
  readingArticle,
  allFeatures = [],
  onOpenFeature,
  read,
  saved,
  skipped,
  backLabel = '返回',
  onBack,
  onSave,
  onRead,
  onSkip,
  onCopy,
  related,
  progress,
  onRelated,
  onOpen,
}: {
  item: StoryItem;
  rawStory?: Story;
  sources: StorySource[];
  readingArticle?: ReadingArticle;
  allFeatures?: WorkbenchFeatureEvent[];
  onOpenFeature?: (id: string) => void;
  read: boolean;
  saved: boolean;
  skipped: boolean;
  backLabel?: string;
  related: RelatedEvent[];
  progress: StoryItem[];
  onBack: () => void;
  onSave: () => void;
  onRead: () => void;
  onSkip: () => void;
  onCopy: () => void;
  onRelated: (related: RelatedEvent) => void;
  onOpen: OpenStory;
}) {
  const { story } = item;

  // Strict 1:1 AIHOT page when readingArticle carries aihotPage
  if (readingArticle?.aihotPage) {
    const aihotOriginal = safeLink(
      readingArticle.aihotPage.source?.url ||
        readingArticle.originalUrl ||
        readingArticle.sourceUrl ||
        story.authority?.url,
    );
    return (
      <div className="px-4 py-4 sm:px-8 sm:py-6 lg:px-11">
        <div className="reading-detail-tools wb-story-desktop-tools mb-2">
          <button type="button" className="reading-return" onClick={onBack}>
            <ArrowLeft size={17} />
            {backLabel}
          </button>
          <div className="reading-detail-actions">
            <button
              type="button"
              onClick={onRead}
              aria-pressed={read}
              title={read ? '标为未读' : '标为已读'}
            >
              <Check size={17} />
              {read ? '已读' : '标为已读'}
            </button>
            <button type="button" onClick={onSave} aria-pressed={saved}>
              <Bookmark size={16} />
              {saved ? '已收藏' : '收藏'}
            </button>
            <button type="button" onClick={onCopy}>
              <Link2 size={17} />
              复制链接
            </button>
          </div>
        </div>

        <AihotPageReader
          page={readingArticle.aihotPage}
          headingId="reading-story-heading"
          allEvents={allFeatures}
          onOpenFeature={onOpenFeature ?? (() => {})}
          originalUrl={aihotOriginal}
          aihotEntryUrl={readingArticle.detailUrl}
          fullTextStatus={readingArticle.fullTextStatus}
          fullTextReason={readingArticle.fullTextReason}
          sourceName={readingArticle.sourceName}
          byline={readingArticle.byline}
          translationByline={readingArticle.translationByline}
          supplementBodyBlocks={readingArticle.bodyBlocks}
          leadMedia={readingArticle.primaryMedia ?? story.media}
        />

        <nav className="wb-mobile-reader-tools" aria-label="报道阅读工具">
          <button type="button" onClick={onBack}>
            <ArrowLeft size={17} aria-hidden="true" />
            {backLabel}
          </button>
          <button type="button" onClick={onSave} aria-pressed={saved}>
            <Bookmark size={17} aria-hidden="true" />
            {saved ? '已收藏' : '收藏'}
          </button>
          <button type="button" onClick={onCopy}>
            <Link2 size={17} aria-hidden="true" />
            分享链接
          </button>
          {aihotOriginal && (
            <a href={aihotOriginal} target="_blank" rel="noopener noreferrer">
              <ArrowUpRight size={17} aria-hidden="true" />
              原文
            </a>
          )}
        </nav>
      </div>
    );
  }

  const mainPhoto =
    selectEditorialPhoto(readingArticle?.primaryMedia, 'detail') ??
    selectEditorialPhoto(story.media, 'detail');
  const research = story.research;
  const researchMeta = story.researchMeta;
  const evidenceUrl = safeLink(research?.evidenceUrl);
  const evidenceType = research?.evidenceType || readingArticle?.evidenceType || researchMeta?.sourceType;
  const hasResearchCopy = Boolean(research?.judgment || research?.reasons?.length);
  const evidenceLocators = [
    ...new Set([research?.evidenceLocator, ...(research?.judgmentLocators ?? [])].filter(Boolean)),
  ];
  const update = item.update ? updateLabel(story) : null;

  const unifiedSectionName = getBriefingSectionMeta(mapStoryToBriefingSection(story)).name;
  const bodyType = readingArticle?.bodyType;
  const isLicensed = bodyType === 'licensed';
  const isBrief =
    bodyType === 'brief' ||
    bodyType === 'synthesis' ||
    readingArticle?.method === 'archive-brief' ||
    readingArticle?.method === 'newsroom-brief' ||
    readingArticle?.method === 'verified-guide';
  const isHumanEdited = Boolean(
    readingArticle?.method === 'editor-reviewed' ||
      readingArticle?.method === 'verified-guide' ||
      /编辑部|编订|采编/.test(readingArticle?.byline ?? ''),
  );
  const guideHeading = isBrief
    ? readingArticle?.readingKind ||
      (readingArticle?.method === 'archive-brief'
        ? '原刊要点'
        : bodyType === 'synthesis'
          ? '编订导读'
          : '记者导读')
    : readingArticle?.readingKind || (bodyType === 'limited' || isHumanEdited ? '编订导读' : '记者导读');
  const guideParagraphs = normalizeGuideParagraphs(readingArticle?.guide);
  const guideSources = dedupeWorkbenchSources(readingArticle?.guideSources);
  const hasLicensedFullText = isLicensed || readingArticle?.fullTextStatus === 'complete';
  const licensedBodyBlocks =
    hasLicensedFullText && Array.isArray(readingArticle?.bodyBlocks) && readingArticle.bodyBlocks.length > 0
      ? readerBlocks(readingArticle)
      : [];
  const readingParagraphs = hasLicensedFullText && licensedBodyBlocks.length === 0
    ? normalizeReadingParagraphs(readingArticle?.paragraphs)
    : [];
  const effectiveCompiledParagraphs = readingParagraphs;
  const coverInBodyBlocks =
    Boolean(mainPhoto) &&
    licensedBodyBlocks.length > 0 &&
    isMediaDuplicateOfKeys(mainPhoto, collectBlockImageKeys(licensedBodyBlocks));

  // For brief / historical synthesis / limited / missing reading articles:
  // Never project synthesis paragraphs as a second body or republish full crawled third-party text.
  // Show compiled guide/guideSources if available, or a concise length-capped 1-2 sentence abstract.
  const briefFallbackText =
    licensedBodyBlocks.length === 0 &&
    effectiveCompiledParagraphs.length === 0 &&
    guideParagraphs.length === 0
      ? buildConciseAbstract(
          readingArticle?.summary || story.summary,
          { title: story.title, maxChars: 170, maxSentences: 2 },
        )
      : '';
  const leadNoteParagraphs =
    licensedBodyBlocks.length === 0 &&
    effectiveCompiledParagraphs.length === 0 &&
    !isBrief &&
    isSubstantiveText(story.leadNote, story.title) &&
    normalizeCompareText(story.leadNote) !== normalizeCompareText(briefFallbackText)
      ? segmentNaturalParagraphs(story.leadNote, { title: story.title })
      : [];

  const bodyParagraphTexts =
    effectiveCompiledParagraphs.length > 0
      ? effectiveCompiledParagraphs.map(({ text }) => text)
      : briefFallbackText
        ? [briefFallbackText]
        : [];
  const inlinePhotos = photosByParagraph(
    bodyParagraphTexts,
    story.photos,
    effectiveCompiledParagraphs.length > 0
      ? effectiveCompiledParagraphs.map(({ sources: paraSources }) => paraSources)
      : [],
  );

  const hasJudgmentParagraph = effectiveCompiledParagraphs.some(({ role }) => role === 'judgment');
  const hasReasonParagraphs = effectiveCompiledParagraphs.some(({ role }) => role === 'reason');
  const consolidatedSources = mergeArticleSources(sources, readingArticle);
  const hasTimeline = Boolean(story.evidenceTimeline?.length || story.timeline?.length);
  const hasKeyPoints = Boolean(readingArticle?.keyPoints?.length);
  const hasSubstantiveContent = Boolean(
    guideParagraphs.length > 0 ||
      licensedBodyBlocks.length > 0 ||
      effectiveCompiledParagraphs.length > 0 ||
      briefFallbackText ||
      leadNoteParagraphs.length > 0 ||
      hasResearchCopy ||
      hasTimeline ||
      hasKeyPoints,
  );

  const articleSourceUrl = safeLink(readingArticle?.originalUrl || readingArticle?.sourceUrl);
  const primaryOriginalUrl = articleSourceUrl || safeLink(story.authority?.url) || consolidatedSources[0]?.url;
  const licenseName = readingArticle?.licenseName || readingArticle?.licenseNote;
  const licenseUrl = safeLink(readingArticle?.licenseEvidenceUrl);
  const sourceLabel =
    readingArticle?.sourceName ||
    consolidatedSources.find((source) =>
      primaryOriginalUrl && normalizeUrlKey(source.url) === normalizeUrlKey(primaryOriginalUrl),
    )?.label;
  const bodyBadgeLabel =
    (hasLicensedFullText && isLicensed ? (readingArticle?.translationByline ? '完整中文译文' : '来源全文') : readingArticle?.readingKind) ||
    (isLicensed
      ? '授权全文'
      : isBrief
        ? readingArticle?.method === 'archive-brief'
          ? '原刊要点'
          : bodyType === 'synthesis'
            ? '编订导读'
            : '记者导读'
        : undefined);

  return (
    <div className="reading-detail px-4 py-6 sm:px-8 sm:py-8 lg:px-11">
      <div className="reading-detail-tools wb-story-desktop-tools">
        <button type="button" className="reading-return" onClick={onBack}>
          <ArrowLeft size={17} />
          {backLabel}
        </button>
        <div className="reading-detail-actions">
          <button
            type="button"
            onClick={onRead}
            aria-pressed={read}
            title={read ? '标为未读' : '标为已读'}
          >
            <Check size={17} />
            {read ? '已读' : '标为已读'}
          </button>
          <button type="button" onClick={onSave} aria-pressed={saved}>
            <Bookmark size={16} />
            {saved ? '已收藏' : '收藏'}
          </button>
          <button type="button" onClick={onCopy}>
            <Link2 size={17} />
            复制链接
          </button>
        </div>
      </div>

      <header className="reading-detail-heading">
        <div className="reading-kicker">
          <span>{unifiedSectionName}</span>
          {story.section === 'A3' && <span>研报与观点</span>}
          {update && !story.financeSourceDigest && <span>{update}</span>}
          {story.replay && <span>{story.replay.label}</span>}
          {!story.financeSourceDigest && <ImportanceBadge story={story} size="sm" />}
        </div>
        <h1 id="reading-story-heading" className="text-balance" tabIndex={-1}>
          <ArticleTitle title={story.title} />
        </h1>
        <StoryMetaLine story={story} sourceCount={countMedia(consolidatedSources)} />
      </header>

      <div className="reading-detail-grid">
        <ReaderPhotos blocks={licensedBodyBlocks} key={story.id}>
        <article className="reading-detail-prose" aria-labelledby="reading-story-heading">
          {mainPhoto && !coverInBodyBlocks && (
            <SafeStoryPhoto
              photo={mainPhoto}
              priority
              className={mainPhoto.aspect === 'portrait' || mainPhoto.editorialValue?.placement !== 'large' ? 'mb-6 max-w-sm' : 'mb-6'}
            />
          )}

          {/* Compiled Guide / Brief Key Points (also shown on limited/brief/synthesis when authored) */}
          {guideParagraphs.length > 0 && (
            <section className="reading-guide-card" aria-labelledby="story-ai-guide-heading">
              <div className="font-ui mb-2 flex flex-wrap items-center justify-between gap-2">
                <h2
                  id="story-ai-guide-heading"
                  className="text-[12px] font-bold tracking-[0.1em] uppercase text-[var(--accent-coral-deep)]"
                >
                  {hasLicensedFullText ? '本篇重点' : guideHeading}
                </h2>
                {licensedBodyBlocks.length > 0 && <JumpToBody />}
                {(readingArticle?.guideByline || (isBrief && readingArticle?.byline)) && (
                  <span className="text-[11.5px] text-[var(--ink-muted)]">
                    {readingArticle?.guideByline || readingArticle?.byline}
                  </span>
                )}
              </div>
              <div className="reading-prose reading-guide-prose">
                {guideParagraphs.map((line, i) => (
                  <p key={i}>{line}</p>
                ))}
              </div>
              {(!mainPhoto || coverInBodyBlocks) && <PicturePreview />}
              {guideSources.length > 0 && (
                <div className="mt-3 flex flex-wrap items-center gap-1.5 border-t border-[var(--rule-hairline)] pt-2.5">
                  <span className="font-ui text-[11px] text-[var(--ink-soft)]">
                    {hasLicensedFullText ? '原始出处' : isBrief ? '要点依据' : '导读依据'}
                  </span>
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

          {isBrief && !hasLicensedFullText && readingArticle?.notice && guideParagraphs.length > 0 && (
            <div className="reading-limited-banner" role="note" aria-label="全文状态说明">
              <p>{readingArticle.notice}</p>
            </div>
          )}

          {/* Authorized ordered bodyBlocks (e.g. SEC public domain / licensed translation) */}
          {licensedBodyBlocks.length > 0 ? (
            <section className="reading-section-block" tabIndex={-1} data-reader-body
              aria-label={bodyType === 'reported' ? '原创报道正文' : '授权正文'}>
              <div className="reading-body-header">
                <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
                  {readingArticle?.byline && (
                    <span className="font-semibold text-[var(--ink-primary)]">
                      {readingArticle.byline}
                    </span>
                  )}
                  {readingArticle?.translationByline && (
                    <span className="text-[var(--ink-muted)]">
                      {readingArticle.translationByline}
                    </span>
                  )}
                  {bodyBadgeLabel && (
                    <span className="border border-[var(--rule-hairline)] bg-[var(--paper-soft)] px-2 py-0.5 text-[11px] text-[var(--ink-strong)]">
                      {bodyBadgeLabel}
                    </span>
                  )}
                  {licenseName && (
                    <details className="reader-credits">
                      <summary>来源说明</summary>
                      {licenseUrl ? (
                        <a href={licenseUrl} target="_blank" rel="noopener noreferrer"
                          title={readingArticle?.licenseEvidenceLocator} className="hover:underline">
                          {licenseName} <ArrowUpRight size={12} aria-hidden="true" />
                        </a>
                      ) : <span title={readingArticle?.licenseEvidenceLocator}>{licenseName}</span>}
                    </details>
                  )}
                </div>

                {primaryOriginalUrl && (
                  <a
                    href={primaryOriginalUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1 font-semibold text-[var(--accent-coral-deep)] hover:underline"
                  >
                    <span>{sourceLabel ? `查看 ${sourceLabel} 原文` : '查看原报道'}</span>
                    <ArrowUpRight size={14} />
                  </a>
                )}
              </div>

              <div className="aihot-reader-root">
                <div className="aihot-prose">
                  <OrderedBodyBlocks
                    blocks={licensedBodyBlocks}
                    keyPrefix="story-blk"
                    allEvents={allFeatures}
                    onOpenFeature={onOpenFeature}
                    showImageCredit
                  />
                </div>
              </div>
              {readingArticle?.originalBodyBlocks?.length && readingArticle.translationByline ? (
                <details className="mt-6 border-t border-[var(--rule-hairline)] pt-3">
                  <summary className="cursor-pointer font-medium text-[var(--accent-coral-deep)]">对照英文原文</summary>
                  <div className="aihot-reader-root mt-4" lang="en">
                    <div className="aihot-prose">
                      <OrderedBodyBlocks blocks={readingArticle.originalBodyBlocks} keyPrefix="original"
                        allEvents={allFeatures} onOpenFeature={onOpenFeature} showImageCredit />
                    </div>
                  </div>
                </details>
              ) : null}
            </section>
          ) : effectiveCompiledParagraphs.length > 0 ? (
            <section className="reading-section-block" aria-label={isBrief ? '编订要点' : '报道正文'}>
              <div className="reading-body-header">
                <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
                  {readingArticle?.byline && (
                    <span className="font-semibold text-[var(--ink-primary)]">
                      {readingArticle.byline}
                    </span>
                  )}
                  {bodyBadgeLabel && (
                    <span className="border border-[var(--rule-hairline)] bg-[var(--paper-soft)] px-2 py-0.5 text-[11px] text-[var(--ink-strong)]">
                      {bodyBadgeLabel}
                    </span>
                  )}
                  {bodyType === 'licensed' && licenseName && (
                    licenseUrl ? (
                      <a href={licenseUrl} target="_blank" rel="noreferrer" className="hover:underline">
                        {licenseName}
                      </a>
                    ) : <span>{licenseName}</span>
                  )}
                </div>

                {primaryOriginalUrl && (
                  <a
                    href={primaryOriginalUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1 font-semibold text-[var(--accent-coral-deep)] hover:underline"
                  >
                    <span>{bodyType === 'licensed' ? '查看转载原文' : '查阅主要来源'}</span>
                    <ArrowUpRight size={14} />
                  </a>
                )}
              </div>

              <div className="reading-prose">
                {effectiveCompiledParagraphs.map((para, idx) => (
                  <Fragment key={idx}>
                    <p className="reading-para-block">
                      {para.role && para.role !== effectiveCompiledParagraphs[idx - 1]?.role && (
                        <strong className="mr-2 text-[var(--ink-primary)]">
                          {para.role === 'judgment' ? '机构判断' : '判断理由'}
                        </strong>
                      )}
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
                              aria-label={`打开段落来源：${src.name}`}
                              className="reading-para-source-link"
                            >
                              <span>{src.name}</span>
                              <ArrowUpRight size={11} aria-hidden="true" />
                            </a>
                          ))}
                        </span>
                      )}
                    </p>
                    {inlinePhotos.get(idx)?.map((photo) => (
                      <SafeStoryPhoto
                        key={photo.src}
                        photo={photo}
                        className={photo.aspect === 'portrait' || photo.editorialValue?.placement !== 'large' ? 'my-5 max-w-sm' : 'my-5'}
                      />
                    ))}
                  </Fragment>
                ))}
              </div>
            </section>
          ) : isBrief && guideParagraphs.length > 0 ? (
            /* Brief with all independent points in guide + guideSources: clean attribution bar, no empty warning */
            <div className="reading-body-header">
              <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
                {readingArticle?.byline && (
                  <span className="font-semibold text-[var(--ink-primary)]">
                    {readingArticle.byline}
                  </span>
                )}
                {bodyBadgeLabel && (
                  <span className="border border-[var(--rule-hairline)] bg-[var(--paper-soft)] px-2 py-0.5 text-[11px] text-[var(--ink-strong)]">
                    {bodyBadgeLabel}
                  </span>
                )}
              </div>
              {primaryOriginalUrl && (
                <a
                  href={primaryOriginalUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 font-semibold text-[var(--accent-coral-deep)] hover:underline"
                >
                  <span>{sourceLabel ? `查看 ${sourceLabel} 原文` : '查看原报道'}</span>
                  <ArrowUpRight size={14} />
                </a>
              )}
            </div>
          ) : (
            <>
              {/* Real concise archived summary when full compilation is absent/limited (never dumps crawled full third-party body) */}
              {leadNoteParagraphs.length > 0 && (
                <section className="reading-guide-card" aria-labelledby="story-lead-note-heading">
                  <h2
                    id="story-lead-note-heading"
                    className="font-ui mb-2 text-[12px] font-bold tracking-[0.1em] uppercase text-[var(--accent-coral-deep)]"
                  >
                    核心提示
                  </h2>
                  <div className="reading-prose reading-guide-prose">
                    {leadNoteParagraphs.map((line, i) => (
                      <p key={i}>{line}</p>
                    ))}
                  </div>
                </section>
              )}

              {briefFallbackText && !hasResearchCopy && guideParagraphs.length === 0 && (
                <section className="reading-section-block" aria-labelledby="story-archive-body-heading">
                  <div className="reading-body-header">
                    <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
                      <h2
                        id="story-archive-body-heading"
                        className="font-serif-headline text-[1.15rem] font-semibold text-[var(--ink-primary)]"
                      >
                        报道简述
                      </h2>
                      {story.authority?.label && (
                        <span>来源：{story.authority.label}</span>
                      )}
                    </div>
                    {primaryOriginalUrl && (
                      <a
                        href={primaryOriginalUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1 font-semibold text-[var(--accent-coral-deep)] hover:underline"
                      >
                        <span>{sourceLabel ? `查看 ${sourceLabel} 原文` : '查看原报道'}</span>
                        <ArrowUpRight size={14} />
                      </a>
                    )}
                  </div>
                  <div className="reading-prose">
                    <p className="reading-para-block">{briefFallbackText}</p>
                    {inlinePhotos.get(0)?.map((photo) => (
                      <SafeStoryPhoto
                        key={photo.src}
                        photo={photo}
                        className={photo.aspect === 'portrait' || photo.editorialValue?.placement !== 'large' ? 'my-5 max-w-sm' : 'my-5'}
                      />
                    ))}
                  </div>
                </section>
              )}

              {readingArticle?.keyPoints && readingArticle.keyPoints.length > 0 && (
                <section className="reading-section-block" aria-labelledby="story-keypoints-heading">
                  <h2 id="story-keypoints-heading" className="reading-section-title">
                    关键要点
                  </h2>
                  <ul className="reading-bullet-list">
                    {readingArticle.keyPoints.map((point, idx) => (
                      <li key={idx}>{point}</li>
                    ))}
                  </ul>
                </section>
              )}

              {/* Honest scope note: calm footnote alongside concise summary/guide/timeline, or concise notice when only title exists */}
              {(!hasSubstantiveContent || bodyType === 'limited') && (
                <div className="reading-limited-banner" role="note">
                  <p>
                    {!hasSubstantiveContent
                      ? '当期档案仅收录标题与来源线索，暂缺可供展开的正文内容。'
                      : readingArticle?.limitation ||
                        readingArticle?.limitationNote ||
                        readingArticle?.notice ||
                        '以上为当期可核实的简述与依据，完整多源编订待补充，可前往原报道查看全文。'}
                  </p>
                  {primaryOriginalUrl && (
                    <a
                      href={primaryOriginalUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="mt-2 inline-flex items-center gap-1 font-semibold text-[var(--accent-coral-deep)] hover:underline"
                    >
                      <span>{sourceLabel ? `查看 ${sourceLabel} 原文` : '查看原报道'}</span>
                      <ArrowUpRight size={15} />
                    </a>
                  )}
                </div>
              )}
            </>
          )}

          {/* Research Verification Block (Always Readable for Research Articles) */}
          {(research || researchMeta) && (
            <section className="reading-research" aria-labelledby="story-research-heading">
              <h2 id="story-research-heading">
                {hasJudgmentParagraph && hasReasonParagraphs ? '研报核验依据' : '研报判断与核验依据'}
              </h2>
              <div className="reading-story-meta">
                {[
                  researchMeta?.institution,
                  researchMeta?.targetEconomy,
                  researchMeta?.stance,
                ]
                  .filter(Boolean)
                  .map((value) => (
                    <span key={value}>{value}</span>
                  ))}
              </div>
              {!hasJudgmentParagraph && research?.judgment && (
                <p className="reading-judgment">{research.judgment}</p>
              )}
              {!hasReasonParagraphs && research?.reasons && research.reasons.length > 0 && (
                <div className="reading-reasons">
                  <h3>判断理由</h3>
                  <ul>
                    {research.reasons.map((reason, index) => (
                      <li key={index}>
                        {reason}
                        {research.reasonLocators?.[index] && (
                          <small>原文定位 · {research.reasonLocators[index]}</small>
                        )}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {(evidenceType || evidenceUrl) && (
                <div className="reading-research-evidence">
                  <h3>核验依据</h3>
                  {evidenceType && <span>{evidenceType}</span>}
                  {evidenceUrl && (
                    <a href={evidenceUrl} target="_blank" rel="noreferrer">
                      核对出处 <ArrowUpRight size={15} />
                    </a>
                  )}
                  {evidenceLocators.length > 0 && (
                    <p>原文定位 · {evidenceLocators.join(' · ')}</p>
                  )}
                  {research?.corroboratingSources?.map((source) => {
                    const url = safeLink(source.url);
                    return (
                      url && (
                        <a key={url} href={url} target="_blank" rel="noreferrer">
                          {source.label}
                          <ArrowUpRight size={15} />
                        </a>
                      )
                    );
                  })}
                </div>
              )}
            </section>
          )}

          {story.graphic && <DataGraphicCard graphic={story.graphic} />}

          <EvidenceTimeline entries={story.evidenceTimeline} id="story-evidence" />

          {!story.evidenceTimeline?.length && story.timeline?.length > 0 && (
            <section
              className="reading-timeline"
              id="story-timeline"
              aria-labelledby="story-timeline-heading"
            >
              <h2 id="story-timeline-heading">事件进展</h2>
              <ol>
                {story.timeline.map((entry, index) => (
                  <li key={`${entry.date}-${index}`}>
                    <span>{entry.date}</span>
                    <p>{entry.text}</p>
                  </li>
                ))}
              </ol>
            </section>
          )}

          {(related.length > 0 || progress.length > 0) && (
            <section className="reading-related" aria-labelledby="story-related-heading">
              <h2 id="story-related-heading">相关报道</h2>
              <ul>
                {related.map((entry) => {
                  const href =
                    '#story/' +
                    encodeURIComponent(entry.date) +
                    '/' +
                    encodeURIComponent(entry.id);
                  return (
                    <li key={href}>
                      <a href={href} onClick={(event) => follow(event, () => onRelated(entry))}>
                        <span>
                          <small>{entry.date}</small>
                          {entry.title}
                        </span>
                        <ArrowUpRight size={17} />
                      </a>
                    </li>
                  );
                })}
                {progress.map((entry) => (
                  <li key={storyHref(entry.edition, entry.story, true)}>
                    <StoryLink item={entry} onOpen={onOpen}>
                      <span>
                        <small>{updateLabel(entry.story)}</small>
                        {entry.story.title}
                      </span>
                      <ArrowUpRight size={17} />
                    </StoryLink>
                  </li>
                ))}
              </ul>
            </section>
          )}

          <button
            type="button"
            className="reading-less"
            aria-pressed={skipped}
            onClick={onSkip}
          >
            {skipped ? '撤销少看此类' : '少看此类'}
          </button>
        </article>
        </ReaderPhotos>

        <aside className="reading-sources" aria-labelledby="story-sources-heading">
          <div className="reading-sources-heading">
            <h2 id="story-sources-heading">来源</h2>
            {consolidatedSources.length > 0 && <span>{consolidatedSources.length} 个链接</span>}
          </div>
          {consolidatedSources.length ? (
            <ul>
              {consolidatedSources.map((source) => (
                <li key={source.url}>
                  <a href={source.url} target="_blank" rel="noreferrer">
                    {source.label}
                    <ArrowUpRight size={16} aria-hidden="true" />
                  </a>
                  {source.publishedAt && (
                    <time dateTime={source.publishedAt}>
                      {formatStoryTime(source.publishedAt, source.publishedAt.includes('T'))}
                    </time>
                  )}
                  {source.angle && <p>{source.angle}</p>}
                  {source.url === safeLink(story.authority?.url) && story.authority?.keyword &&
                    source.angle?.trim() !== `原文定位 · ${story.authority.keyword}` && (
                    <p>原文定位 · {story.authority.keyword}</p>
                  )}
                </li>
              ))}
            </ul>
          ) : (
            <p>本条暂无可打开的来源链接。</p>
          )}
        </aside>
      </div>
      <nav className="wb-mobile-reader-tools" aria-label="日报阅读工具">
        <button type="button" onClick={onBack}><ArrowLeft size={17} aria-hidden="true" />{backLabel}</button>
        <button type="button" onClick={onSave} aria-pressed={saved}><Bookmark size={17} aria-hidden="true" />{saved ? '已收藏' : '收藏'}</button>
        {(story.evidenceTimeline?.length || story.timeline?.length) ? (
          <button type="button" onClick={() => {
            (document.getElementById('story-evidence') ?? document.getElementById('story-timeline'))?.scrollIntoView({ block: 'start' });
          }}><List size={17} aria-hidden="true" />时间线</button>
        ) : null}
        <button type="button" onClick={onCopy}><Link2 size={17} aria-hidden="true" />分享链接</button>
        {primaryOriginalUrl && <a href={primaryOriginalUrl} target="_blank" rel="noreferrer"><ArrowUpRight size={17} aria-hidden="true" />原文</a>}
      </nav>
    </div>
  );
}

export function fallbackSources(item: StoryItem, updates: EditionUpdates | null) {
  return item.update ? storySources(item.story) : sourcesForStory(updates, item.story);
}

export function editionCoverage(issue: IssueData) {
  if (!issue.since?.trim() || !issue.cutoff?.trim()) {
    return '股市行情与券商晨会 · 当日晨间简报尚未出刊';
  }
  return formatCoverageWindow(issue.since, issue.cutoff);
}
