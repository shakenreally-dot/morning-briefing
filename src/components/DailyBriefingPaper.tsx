import { useMemo, useState, type MouseEvent } from 'react';
import { ArrowRight, ArrowUpRight, Check, CircleDot } from 'lucide-react';
import type {
  BrokerBriefsData,
  EditionUpdates,
  IssueData,
  IssueMeta,
  Story,
  StorySource,
} from '../types/news';
import {
  formatStoryTime,
  getBriefingSectionMeta,
  mapStoryToBriefingSection,
  selectDailyLeadAndTop3,
  sortDailyStories,
} from '../utils/edition';
import { buildConciseAbstract } from '../utils/prose';
import { countMedia, hasStoryMark, storyHref } from '../utils/reading';
import { NewspaperColumns } from './NewspaperColumns';
import { resolveBrokerLedger } from './BrokerMorningPanel';
import { ImportanceBadge } from './ImportanceBadge';
import { PageTurner } from './PageTurner';
import { type OpenStory, type StoryItem } from './ReadingPaper';
import { SafeStoryPhoto, selectEditorialPhoto } from './SafeStoryPhoto';

interface DailyBriefingPaperProps {
  issue: IssueData;
  issueUpdates: EditionUpdates | null;
  isTodayLatest: boolean;
  sheetRef: React.RefObject<HTMLDivElement | null>;
  previousEdition?: IssueMeta;
  nextEdition?: IssueMeta;
  brokerData: BrokerBriefsData | null;
  readIds: Set<string>;
  skippedIds: Set<string>;
  getSources: (item: StoryItem) => StorySource[];
  onTurnEdition: (edition: IssueMeta, direction: 'next' | 'prev') => void;
  onOpenStory: OpenStory;
}

function followLink(e: MouseEvent<HTMLAnchorElement>, action: () => void) {
  if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  action();
}

function storyKeys(story: Story) {
  return [story.id, ...(story.eventId ? [story.eventId] : []), ...(story.aliases ?? [])];
}

function StoryRowMeta({
  story,
  read,
  sourceCount,
}: {
  story: Story;
  read: boolean;
  sourceCount: number;
}) {
  const outlet = story.researchMeta?.institution || story.authority?.label;
  const timeText = formatStoryTime(story.published, story.exact_time).replace('北京时间 ', '');
  return (
    <div className="font-ui mt-1.5 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[11.5px] text-[var(--ink-muted)]">
      <span>{getBriefingSectionMeta(mapStoryToBriefingSection(story)).name}</span>
      <ImportanceBadge story={story} size="sm" />
      {story.researchMeta && (
        <span className="font-medium text-[var(--accent-coral-deep)]">
          {story.researchMeta.kind === 'cn_on_us'
            ? '中资看美'
            : story.researchMeta.kind === 'us_on_cn'
              ? '美资看中'
              : '机构观点'}
        </span>
      )}
      {outlet && <span className="text-[var(--ink-strong)]">{outlet}</span>}
      {story.researchMeta?.stance && (
        <span className="border border-[var(--rule-hairline)] bg-[var(--paper-soft)] px-1.5 py-0.2 text-[10.5px]">
          {story.researchMeta.stance}
        </span>
      )}
      {timeText && <time dateTime={story.published}>{timeText}</time>}
      {sourceCount > 1 && <span>{sourceCount} 个独立来源</span>}
      {read && (
        <span className="inline-flex items-center gap-0.5 text-[var(--ink-soft)]">
          <Check className="h-3 w-3 text-[var(--accent-coral)]" />
          已读
        </span>
      )}
    </div>
  );
}

function BriefingStoryGrid({
  stories,
  editionId,
  readIds,
  skippedIds,
  getSources,
  onOpenStory,
}: {
  stories: Story[];
  editionId: string;
  readIds: Set<string>;
  skippedIds: Set<string>;
  getSources: (item: StoryItem) => StorySource[];
  onOpenStory: OpenStory;
}) {
  return (
    <NewspaperColumns>
      {stories.map((story) => {
        const href = storyHref(editionId, story);
        const seen = hasStoryMark(readIds, story);
        const muted = hasStoryMark(skippedIds, story);
        const preview = buildConciseAbstract(story.research?.judgment || story.summary, {
          title: story.title,
          maxChars: 155,
          maxSentences: 3,
        });
        const photo = selectEditorialPhoto(story.media, 'feed');
        return (
          <li key={story.id} id={`story-${story.id}`} className="reading-row">
            <article className={`press-cell wb-stretched-card ${seen ? 'is-read' : ''} ${muted ? 'is-muted' : ''}`}>
              {photo && <SafeStoryPhoto photo={photo} alt={photo.caption || story.title} className={photo.editorialValue?.placement === 'large' ? '' : 'max-w-sm'} />}
              <h3><a href={href} className="wb-stretched-link" onClick={(e) => followLink(e, () => onOpenStory(story, editionId))}>{story.title}</a></h3>
              {preview && <p className="press-abstract">{preview}</p>}
              <StoryRowMeta story={story} read={seen} sourceCount={countMedia(getSources({ story, edition: editionId }))} />
            </article>
          </li>
        );
      })}
    </NewspaperColumns>
  );
}

export function DailyBriefingPaper({
  issue,
  issueUpdates,
  isTodayLatest,
  sheetRef,
  previousEdition,
  nextEdition,
  brokerData,
  readIds,
  skippedIds,
  getSources,
  onTurnEdition,
  onOpenStory,
}: DailyBriefingPaperProps) {
  const [failedLeadPhoto, setFailedLeadPhoto] = useState<string>();
  const { excludedStoryIds } = useMemo(
    () => resolveBrokerLedger(issue.date, issue.events, brokerData),
    [issue.date, issue.events, brokerData],
  );
  const { lead, top3, stories } = useMemo(() => {
    const newsroom = issue.events.filter((story) => !excludedStoryIds.has(story.id) && story.section !== 'A3');
    const front = selectDailyLeadAndTop3(newsroom);
    const featured = new Set([...(front.lead ? storyKeys(front.lead) : []), ...front.top3.flatMap(storyKeys)]);
    return {
      ...front,
      stories: sortDailyStories(newsroom.filter(
        (story) => !storyKeys(story).some((key) => featured.has(key)),
      )),
    };
  }, [issue.events, excludedStoryIds]);

  const leadPhoto = selectEditorialPhoto(lead?.media, 'lead');
  const leadPhotoAvailable = Boolean(leadPhoto && leadPhoto.src !== failedLeadPhoto);
  const leadPhotoIsSmall = leadPhoto?.editorialValue?.placement === 'small';
  const leadItem: StoryItem | null = lead ? { story: lead, edition: issue.id } : null;
  const leadSourcesCount = leadItem ? countMedia(getSources(leadItem)) : 0;
  const leadSectionName = lead ? getBriefingSectionMeta(mapStoryToBriefingSection(lead)).name : '';
  const leadExcerpt = lead
    ? buildConciseAbstract(lead.summary, { title: lead.title, maxChars: 210, maxSentences: 3 })
    : '';

  return (
    <div ref={sheetRef}>
      {/* ====================================================================
          TOP READING ORDER (Stationary above the flipping lower sheet)
          1. Full-Width Lead Headline
          2. Cross-Section Non-Repeating Top 3
         ==================================================================== */}
      <div className="px-4 pt-6 pb-6 sm:px-8 sm:pt-7 lg:px-11">
        {/* 1. Full-Width Current Edition Lead Headline */}
        {lead && (
          <section
            aria-label="当期头条"
            className="wb-stretched-card border-b-2 border-[var(--rule-ink)] pb-7"
          >
            <div className="grid grid-cols-1 gap-6 lg:grid-cols-12 lg:items-start lg:gap-8">
              <div
                className={
                  leadPhotoAvailable
                    ? leadPhotoIsSmall
                      ? 'min-w-0 lg:col-span-8'
                      : 'min-w-0 lg:col-span-7'
                    : 'min-w-0 lg:col-span-12'
                }
              >
                <div className="font-ui flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[12px]">
                  <span className="font-bold tracking-[0.08em] text-[var(--accent-coral-deep)]">
                    当期头条
                  </span>
                  <span className="text-[var(--rule-strong)]" aria-hidden="true">
                    ·
                  </span>
                  <span className="font-medium text-[var(--ink-muted)]">{leadSectionName}</span>
                  <ImportanceBadge story={lead} size="sm" />
                </div>

                <h2 className="font-serif-headline mt-2.5 text-[1.95rem] font-semibold leading-[1.2] tracking-[-0.02em] text-[var(--ink-primary)] sm:text-[2.5rem] lg:text-[2.95rem] break-words">
                  <a
                    href={storyHref(issue.id, lead)}
                    onClick={(e) => followLink(e, () => onOpenStory(lead, issue.id))}
                    className="wb-stretched-link transition-colors hover:text-[var(--accent-coral-deep)]"
                  >
                    {lead.title}
                  </a>
                </h2>

                {leadExcerpt && (
                  <p className="mt-3.5 line-clamp-4 max-w-[72ch] text-[16.5px] leading-[1.8] text-[var(--ink-body)] sm:text-[17.5px]">
                    {leadExcerpt}
                  </p>
                )}

                <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
                  <div className="font-ui flex flex-wrap items-center gap-x-3 gap-y-1 text-[12px] text-[var(--ink-muted)]">
                    {lead.authority?.label && (
                      <span className="font-medium text-[var(--ink-strong)]">
                        {lead.authority.label}
                      </span>
                    )}
                    <time dateTime={lead.published}>
                      {formatStoryTime(lead.published, lead.exact_time).replace('北京时间 ', '')}
                    </time>
                    {leadSourcesCount > 1 && <span>{leadSourcesCount} 个独立来源</span>}
                    {hasStoryMark(readIds, lead) && (
                      <span className="inline-flex items-center gap-0.5 text-[var(--ink-soft)]">
                        <Check className="h-3.5 w-3.5 text-[var(--accent-coral)]" />
                        已读
                      </span>
                    )}
                  </div>

                  <span
                    className="font-ui inline-flex items-center gap-1.5 text-[13px] font-semibold text-[var(--accent-coral-deep)]"
                    aria-hidden="true"
                  >
                    <span>打开报道</span>
                    <ArrowRight className="h-4 w-4" />
                  </span>
                </div>
              </div>

              {leadPhoto && leadPhotoAvailable && (
                <div
                  className={
                    leadPhotoIsSmall
                      ? 'min-w-0 max-w-[320px] lg:col-span-4 lg:justify-self-end'
                      : 'min-w-0 lg:col-span-5'
                  }
                >
                  <SafeStoryPhoto
                    photo={leadPhoto}
                    alt={leadPhoto.caption || lead.title}
                    priority
                    aspectClassName={leadPhotoIsSmall ? 'aspect-[4/3]' : 'aspect-[16/10]'}
                    onAvailabilityChange={(available) => { if (!available) setFailedLeadPhoto(leadPhoto.src); }}
                  />
                </div>
              )}
            </div>
          </section>
        )}

        {/* 2. Cross-Section Deduplicated Top 3 */}
        {top3.length > 0 && (
          <section aria-label="三条要闻" className="pt-6">
            <div className="mb-3.5 flex items-baseline justify-between gap-2">
              <span className="font-ui text-[11px] font-semibold tracking-[0.12em] uppercase text-[var(--ink-muted)]">
                三条要闻
              </span>
            </div>

            <div className="grid grid-cols-1 gap-5 md:grid-cols-3 md:gap-0">
              {top3.map((story, idx) => {
                const secMeta = getBriefingSectionMeta(mapStoryToBriefingSection(story));
                const seen = hasStoryMark(readIds, story);
                const srcCount = countMedia(getSources({ story, edition: issue.id }));
                const photo = selectEditorialPhoto(story.media, 'feed');
                const borderClass =
                  idx === 0
                    ? 'md:border-r md:border-[var(--rule-hairline)] md:pr-6'
                    : idx === 1
                      ? 'md:border-r md:border-[var(--rule-hairline)] md:px-6'
                      : 'md:pl-6';

                return (
                  <article
                    key={story.id}
                    className={`wb-stretched-card min-w-0 border-t border-[var(--rule-hairline)] pt-4 first:border-t-0 first:pt-0 md:border-t-0 md:pt-0 ${borderClass}`}
                  >
                    <div className="font-ui flex flex-wrap items-center gap-2 text-[11px]">
                      <span className="font-semibold text-[var(--accent-coral-deep)]">
                        0{idx + 1} · {secMeta.name}
                      </span>
                      <ImportanceBadge story={story} size="sm" />
                    </div>

                    {photo && (
                      <SafeStoryPhoto photo={photo} alt={photo.caption || story.title} className="mt-2.5" />
                    )}
                    <h3 className="font-serif-headline mt-2 text-[1.12rem] font-semibold leading-[1.36] break-words">
                      <a
                        href={storyHref(issue.id, story)}
                        onClick={(e) => followLink(e, () => onOpenStory(story, issue.id))}
                        className={`wb-stretched-link transition-colors hover:text-[var(--accent-coral-deep)] ${
                          seen ? 'text-[var(--ink-muted)]' : 'text-[var(--ink-primary)]'
                        }`}
                      >
                        {story.title}
                      </a>
                    </h3>

                    {(() => {
                      const top3Excerpt = buildConciseAbstract(
                        story.research?.judgment || story.summary,
                        { title: story.title, maxChars: 135, maxSentences: 3 },
                      );
                      return top3Excerpt ? (
                        <p className="mt-1.5 line-clamp-4 text-[13.5px] leading-[1.68] text-[var(--ink-muted)]">
                          {top3Excerpt}
                        </p>
                      ) : null;
                    })()}

                    <div className="font-ui mt-2 flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[11px] text-[var(--ink-soft)]">
                      <span>{story.researchMeta?.institution || story.authority?.label}</span>
                      {srcCount > 1 && <span>{srcCount} 个来源</span>}
                      {seen && (
                        <span className="inline-flex items-center gap-0.5">
                          <Check className="h-3 w-3 text-[var(--accent-coral)]" />
                          已读
                        </span>
                      )}
                    </div>
                  </article>
                );
              })}
            </div>
          </section>
        )}


      </div>

      <PageTurner
        previousEdition={previousEdition}
        nextEdition={nextEdition}
        onTurnEdition={onTurnEdition}
      >
        <h2 className="press-feed-heading font-serif-headline border-t border-[var(--rule-ink)] pt-4">本期报道</h2>
        {stories.length > 0 && (
          <BriefingStoryGrid
            stories={stories}
            editionId={issue.id}
            readIds={readIds}
            skippedIds={skippedIds}
            getSources={getSources}
            onOpenStory={onOpenStory}
          />
        )}
      </PageTurner>
      <div className="px-4 pb-6 sm:px-8 lg:px-11">
        {issueUpdates && issueUpdates.events.length > 0 && (
          <section
            aria-labelledby="briefing-updates-heading"
            className="mt-6 border-t-2 border-[var(--accent-coral)] bg-[#f6efe6] px-4 py-3 sm:px-5"
          >
            <div className="flex flex-wrap items-baseline justify-between gap-2 pb-2">
              <h3
                id="briefing-updates-heading"
                className="font-serif-headline inline-flex items-center gap-2 text-[1rem] font-semibold text-[var(--ink-primary)]"
              >
                <CircleDot className="h-4 w-4 text-[var(--accent-coral-deep)]" />
                <span>{isTodayLatest ? '出刊后新进展 · 日间更新' : '当日出刊后进展'}</span>
              </h3>
              <time
                dateTime={issueUpdates.updatedAt}
                className="font-ui text-[11px] text-[var(--ink-muted)]"
              >
                更新于 {formatStoryTime(issueUpdates.updatedAt, true).replace('北京时间 ', '')}
              </time>
            </div>

            <ul className="divide-y divide-[var(--rule-hairline)] border-t border-[var(--rule-hairline)]">
              {issueUpdates.events.map((story) => {
                const seen = hasStoryMark(readIds, story);
                const badgeText =
                  story.updateKind === 'supplement'
                    ? '日报补录'
                    : story.updateKind === 'breaking'
                      ? '突发'
                      : '进展';
                const addedLabel = story.addedAt
                  ? formatStoryTime(story.addedAt, story.addedAt.includes('T')).replace('北京时间 ', '')
                  : '';
                const publishedLabel = formatStoryTime(story.published, story.exact_time).replace(
                  '北京时间 ',
                  '',
                );
                return (
                  <li key={story.id} id={`update-${story.id}`} className="reading-row min-w-0">
                    <a
                      href={storyHref(issueUpdates.date, story, true)}
                      onClick={(e) =>
                        followLink(e, () => onOpenStory(story, issueUpdates.date, true))
                      }
                      className="group flex items-baseline justify-between gap-3 py-2.5"
                    >
                      <div className="min-w-0">
                        <span className="font-ui mr-2 text-[11px] font-bold text-[var(--accent-coral-deep)]">
                          {badgeText}
                        </span>
                        <span
                          className={`font-serif-headline text-[15px] font-semibold transition-colors group-hover:text-[var(--accent-coral-deep)] ${
                            seen ? 'text-[var(--ink-muted)]' : 'text-[var(--ink-primary)]'
                          }`}
                        >
                          {story.title}
                        </span>
                        <span className="font-ui ml-2.5 text-[11px] text-[var(--ink-muted)]">
                          {story.authority?.label}
                          {addedLabel ? ` · 补入 ${addedLabel}` : ''}
                          {publishedLabel ? ` · 原报 ${publishedLabel}` : ''}
                        </span>
                      </div>
                      <ArrowUpRight className="h-4 w-4 shrink-0 text-[var(--accent-coral)]" />
                    </a>
                  </li>
                );
              })}
            </ul>
          </section>
        )}
      </div>
    </div>
  );
}
