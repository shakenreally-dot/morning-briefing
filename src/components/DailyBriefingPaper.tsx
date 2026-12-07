import { lazy, Suspense, useEffect, useMemo, useState, type MouseEvent } from 'react';
import { ArrowRight, ArrowUpRight, Check, CircleDot } from 'lucide-react';
import type {
  ArenaSnapshot,
  BriefingSection,
  BrokerBriefsData,
  EditionUpdates,
  IssueData,
  MarketSnapshot,
  Region,
  Story,
  StorySource,
} from '../types/news';
import {
  BRIEFING_SECTIONS,
  extractLeadSentence,
  formatStoryTime,
  getBriefingSectionMeta,
  getBriefingSectionStories,
  mapStoryToBriefingSection,
  selectDailyLeadAndTop3,
} from '../utils/edition';
import { countMedia, hasStoryMark, storyHref } from '../utils/reading';
import { ArenaLeaderboardBoard } from './ArenaLeaderboardBoard';
import { BrokerMorningPanel, resolveBrokerLedger } from './BrokerMorningPanel';
import { ImportanceBadge } from './ImportanceBadge';
import { MarketCloseBoard } from './MarketCloseBoard';
import { PageTurner } from './PageTurner';
import { type OpenStory, type StoryItem } from './ReadingPaper';
import { SafeStoryPhoto } from './SafeStoryPhoto';

const loadWorldPoliticsMap = () =>
  import('./WorldPoliticsMap').then((m) => ({ default: m.WorldPoliticsMap }));
const WorldPoliticsMap = lazy(loadWorldPoliticsMap);

interface DailyBriefingPaperProps {
  issue: IssueData;
  issueUpdates: EditionUpdates | null;
  isTodayLatest: boolean;
  activeSection: BriefingSection;
  sheetRef: React.RefObject<HTMLDivElement | null>;
  market: MarketSnapshot | null;
  arena: ArenaSnapshot | null;
  brokerData: BrokerBriefsData | null;
  readIds: Set<string>;
  skippedIds: Set<string>;
  getSources: (item: StoryItem) => StorySource[];
  onTurnSection: (target: BriefingSection, direction: 'next' | 'prev') => void;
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

function BriefingStoryList({
  stories,
  editionId,
  readIds,
  skippedIds,
  getSources,
  onOpenStory,
  showExcerpt = true,
}: {
  stories: Story[];
  editionId: string;
  readIds: Set<string>;
  skippedIds: Set<string>;
  getSources: (item: StoryItem) => StorySource[];
  onOpenStory: OpenStory;
  showExcerpt?: boolean;
}) {
  return (
    <ul className="divide-y divide-[var(--rule-hairline)] border-t border-[var(--rule-hairline)]">
      {stories.map((story) => {
        const item: StoryItem = { story, edition: editionId };
        const seen = hasStoryMark(readIds, story);
        const muted = hasStoryMark(skippedIds, story);
        const sourceCount = countMedia(getSources(item));
        const previewText = story.research?.judgment || extractLeadSentence(story.summary);

        return (
          <li
            key={story.id}
            id={`story-${story.id}`}
            className={`reading-row min-w-0 ${muted ? 'is-muted' : ''}`}
          >
            <a
              href={storyHref(editionId, story)}
              onClick={(e) => followLink(e, () => onOpenStory(story, editionId))}
              className="group flex items-start justify-between gap-4 py-4 transition-colors hover:bg-[var(--paper-soft)]/55 sm:px-2"
            >
              <div className="min-w-0 flex-1">
                <span
                  className={`font-serif-headline block text-[1.06rem] font-semibold leading-[1.38] transition-colors group-hover:text-[var(--accent-coral-deep)] sm:text-[1.12rem] break-words ${
                    seen ? 'text-[var(--ink-muted)]' : 'text-[var(--ink-primary)]'
                  }`}
                >
                  {story.title}
                </span>
                {showExcerpt && previewText && (
                  <p className="mt-1 line-clamp-2 text-[13.5px] leading-relaxed text-[var(--ink-muted)]">
                    {previewText}
                  </p>
                )}
                <StoryRowMeta story={story} read={seen} sourceCount={sourceCount} />
              </div>
              <ArrowUpRight
                className="mt-1 h-4 w-4 shrink-0 text-[var(--accent-coral)] transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5"
                aria-hidden="true"
              />
            </a>
          </li>
        );
      })}
    </ul>
  );
}

export function DailyBriefingPaper({
  issue,
  issueUpdates,
  isTodayLatest,
  activeSection,
  sheetRef,
  market,
  arena,
  brokerData,
  readIds,
  skippedIds,
  getSources,
  onTurnSection,
  onOpenStory,
}: DailyBriefingPaperProps) {
  const [regionFilter, setRegionFilter] = useState<'' | Region>('');
  const [leadPhotoAvailable, setLeadPhotoAvailable] = useState(true);

  // Reset region filter cleanly when switching issue or section
  useEffect(() => {
    setRegionFilter('');
  }, [activeSection, issue.id]);

  // Quietly warm WorldPoliticsMap chunk so center-crease 3D flip captures rendered map on first turn
  useEffect(() => {
    const timer = window.setTimeout(() => {
      void loadWorldPoliticsMap();
    }, 450);
    return () => window.clearTimeout(timer);
  }, []);

  const { rows: brokerRows, excludedStoryIds } = useMemo(
    () => resolveBrokerLedger(issue.date, issue.events, brokerData),
    [issue.date, issue.events, brokerData],
  );
  const { lead, top3, sectionStories } = useMemo(() => {
    const archiveStories = issue.events.filter((story) => !excludedStoryIds.has(story.id));
    const front = selectDailyLeadAndTop3(archiveStories);
    const featured = new Set([...(front.lead ? storyKeys(front.lead) : []), ...front.top3.flatMap(storyKeys)]);
    return {
      ...front,
      sectionStories: archiveStories.filter(
        (story) => !storyKeys(story).some((key) => featured.has(key)),
      ),
    };
  }, [issue.events, excludedStoryIds]);

  const sectionCounts = useMemo(() => {
    const counts: Record<BriefingSection, { total: number; read: number }> = {
      finance: { total: 0, read: 0 },
      ai: { total: 0, read: 0 },
      world: { total: 0, read: 0 },
    };
    for (const sec of BRIEFING_SECTIONS) {
      const stories = getBriefingSectionStories(sectionStories, sec.key);
      counts[sec.key] = {
        total: stories.length,
        read: stories.filter((s) => hasStoryMark(readIds, s)).length,
      };
    }
    return counts;
  }, [sectionStories, readIds]);

  const activeMeta = getBriefingSectionMeta(activeSection);
  const activeSectionStories = getBriefingSectionStories(sectionStories, activeSection);
  const filteredStories = regionFilter
    ? activeSectionStories.filter((story) => story.region === regionFilter)
    : activeSectionStories;
  const marketStories = filteredStories.filter((story) => story.section !== 'A3');
  const researchStories = filteredStories.filter((story) => story.section === 'A3');

  const handleCardClick = (target: BriefingSection) => {
    if (target === activeSection) return;
    const currentIdx = BRIEFING_SECTIONS.findIndex((s) => s.key === activeSection);
    const targetIdx = BRIEFING_SECTIONS.findIndex((s) => s.key === target);
    onTurnSection(target, targetIdx > currentIdx ? 'next' : 'prev');
  };

  const leadItem: StoryItem | null = lead ? { story: lead, edition: issue.id } : null;
  const leadSourcesCount = leadItem ? countMedia(getSources(leadItem)) : 0;
  const leadSectionName = lead ? getBriefingSectionMeta(mapStoryToBriefingSection(lead)).name : '';

  return (
    <div>
      {/* ====================================================================
          TOP READING ORDER (Stationary above the flipping lower sheet)
          1. Full-Width Lead Headline
          2. Cross-Section Non-Repeating Top 3
          3. Intraday Updates Wire (never occupies the Lead Headline)
         ==================================================================== */}
      <div className="px-4 pt-6 pb-6 sm:px-8 sm:pt-7 lg:px-11">
        {/* 1. Full-Width Current Edition Lead Headline */}
        {lead && (
          <section
            aria-label="当期头条"
            className="border-b-2 border-[var(--rule-ink)] pb-7"
          >
            <div className="grid grid-cols-1 gap-6 lg:grid-cols-12 lg:items-start lg:gap-8">
              <div
                className={
                  lead.media?.src && leadPhotoAvailable
                    ? 'min-w-0 lg:col-span-7'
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
                    className="transition-colors hover:text-[var(--accent-coral-deep)]"
                  >
                    {lead.title}
                  </a>
                </h2>

                <p className="mt-3.5 max-w-[76ch] text-[16.5px] leading-[1.82] text-[var(--ink-body)] sm:text-[17.5px]">
                  {lead.summary}
                </p>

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

                  <a
                    href={storyHref(issue.id, lead)}
                    onClick={(e) => followLink(e, () => onOpenStory(lead, issue.id))}
                    className="font-ui inline-flex items-center gap-1.5 text-[13px] font-semibold text-[var(--accent-coral-deep)] hover:underline"
                  >
                    <span>打开报道</span>
                    <ArrowRight className="h-4 w-4" />
                  </a>
                </div>
              </div>

              {lead.media?.src && (
                <div className={leadPhotoAvailable ? 'min-w-0 lg:col-span-5' : 'hidden'}>
                  <SafeStoryPhoto
                    src={lead.media.src}
                    alt={lead.media.caption || lead.title}
                    caption={lead.media.caption}
                    credit={lead.media.credit}
                    priority
                    aspectClassName="aspect-[16/10]"
                    onAvailabilityChange={setLeadPhotoAvailable}
                  />
                </div>
              )}
            </div>
          </section>
        )}

        {/* 2. Cross-Section Deduplicated Top 3 */}
        {top3.length > 0 && (
          <section aria-label="跨版精选 Top 3" className="pt-6">
            <div className="mb-3.5 flex items-baseline justify-between gap-2">
              <span className="font-ui text-[11px] font-semibold tracking-[0.12em] uppercase text-[var(--ink-muted)]">
                CROSS-SECTION TOP 3 · 跨版要闻
              </span>
            </div>

            <div className="grid grid-cols-1 gap-5 md:grid-cols-3 md:gap-0">
              {top3.map((story, idx) => {
                const secMeta = getBriefingSectionMeta(mapStoryToBriefingSection(story));
                const seen = hasStoryMark(readIds, story);
                const srcCount = countMedia(getSources({ story, edition: issue.id }));
                const borderClass =
                  idx === 0
                    ? 'md:border-r md:border-[var(--rule-hairline)] md:pr-6'
                    : idx === 1
                      ? 'md:border-r md:border-[var(--rule-hairline)] md:px-6'
                      : 'md:pl-6';

                return (
                  <article
                    key={story.id}
                    className={`min-w-0 border-t border-[var(--rule-hairline)] pt-4 first:border-t-0 first:pt-0 md:border-t-0 md:pt-0 ${borderClass}`}
                  >
                    <div className="font-ui flex flex-wrap items-center gap-2 text-[11px]">
                      <span className="font-semibold text-[var(--accent-coral-deep)]">
                        0{idx + 1} · {secMeta.name}
                      </span>
                      <ImportanceBadge story={story} size="sm" />
                    </div>

                    <h3 className="font-serif-headline mt-2 text-[1.12rem] font-semibold leading-[1.36] break-words">
                      <a
                        href={storyHref(issue.id, story)}
                        onClick={(e) => followLink(e, () => onOpenStory(story, issue.id))}
                        className={`transition-colors hover:text-[var(--accent-coral-deep)] ${
                          seen ? 'text-[var(--ink-muted)]' : 'text-[var(--ink-primary)]'
                        }`}
                      >
                        {story.title}
                      </a>
                    </h3>

                    <p className="mt-1.5 line-clamp-2 text-[13.5px] leading-relaxed text-[var(--ink-muted)]">
                      {story.research?.judgment || extractLeadSentence(story.summary)}
                    </p>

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

        {/* 3. Intraday Updates Wire (appropriately below Lead & Top 3 — never takes Lead Headline) */}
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
                          {story.updateKind === 'breaking' ? '突发' : '进展'}
                        </span>
                        <span
                          className={`font-serif-headline text-[15px] font-semibold transition-colors group-hover:text-[var(--accent-coral-deep)] ${
                            seen ? 'text-[var(--ink-muted)]' : 'text-[var(--ink-primary)]'
                          }`}
                        >
                          {story.title}
                        </span>
                        <span className="font-ui ml-2.5 text-[11px] text-[var(--ink-muted)]">
                          {story.authority?.label} ·{' '}
                          {formatStoryTime(story.published, story.exact_time).replace(
                            '北京时间 ',
                            '',
                          )}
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

      {/* ====================================================================
          4. THREE HORIZONTAL PAPER SECTION SWITCH CARDS
          「金融与财经、人工智能与科技、国际与时政」
         ==================================================================== */}
      <div id="briefing-section-cards" className="px-4 sm:px-8 lg:px-11">
        <div
          className="briefing-cards-bar"
          role="tablist"
          aria-label="日报三大栏目纸页切换"
        >
          {BRIEFING_SECTIONS.map((sec) => {
            const isSelected = activeSection === sec.key;
            const stat = sectionCounts[sec.key];
            return (
              <button
                key={sec.key}
                id={`briefing-tab-${sec.key}`}
                type="button"
                role="tab"
                aria-selected={isSelected}
                aria-controls={`briefing-panel-${sec.key}`}
                onClick={() => handleCardClick(sec.key)}
                className="briefing-paper-card"
              >
                <div className="font-ui flex items-baseline justify-between gap-1 text-[10.5px] sm:text-[11px]">
                  <span
                    className={`font-semibold tracking-[0.08em] ${
                      isSelected ? 'text-[var(--accent-coral-deep)]' : 'text-[var(--ink-soft)]'
                    }`}
                  >
                    {sec.code} 版
                  </span>
                  <span className="text-[var(--ink-soft)]">
                    {stat.read}/{stat.total}
                  </span>
                </div>

                <div
                  className={`font-serif-headline mt-1 text-[13px] font-semibold leading-snug sm:text-[16px] lg:text-[17.5px] ${
                    isSelected ? 'text-[var(--ink-primary)]' : 'text-[var(--ink-strong)]'
                  }`}
                >
                  {sec.name}
                </div>

                <div className="font-ui mt-1 hidden text-[11px] leading-snug text-[var(--ink-muted)] md:line-clamp-1">
                  {sec.key === 'finance' ? '宏观金融、三地收盘行情、研报与券商晨会' : sec.tagline}
                </div>
              </button>
            );
          })}
        </div>
      </div>

      {/* ====================================================================
          5. LOWER FLIPPING SECTION PAPER SHEET (Center-Crease 3D Flip ONLY Here)
         ==================================================================== */}
      <PageTurner
        activeSection={activeSection}
        showPageCorners
        sheetRef={sheetRef}
        onTurnSection={onTurnSection}
      >
        {/* Sheet Banner + Region Filter */}
        <div className="mb-6 flex flex-wrap items-end justify-between gap-3 border-b border-[var(--rule-ink)] pb-3.5">
          <div className="min-w-0">
            <div className="font-ui flex items-center gap-2 text-[11px]">
              <span className="bg-[var(--ink-primary)] px-2 py-0.5 font-semibold text-[var(--on-dark)]">
                {activeMeta.code} 版
              </span>
              <span className="tracking-[0.14em] uppercase text-[var(--ink-muted)]">
                {activeMeta.english}
              </span>
            </div>
            <h2 className="font-serif-headline mt-1.5 text-[1.6rem] font-semibold leading-tight text-[var(--ink-primary)] sm:text-[1.95rem]">
              {activeMeta.name}
            </h2>
          </div>

          <div
            className="font-ui inline-flex border border-[var(--rule-hairline)] bg-[var(--paper-soft)] p-0.5 text-[12px]"
            role="group"
            aria-label="按地区筛选本栏报道"
          >
            {(['', '国内', '海外'] as const).map((r) => {
              const label = r === '' ? `全部 (${activeSectionStories.length})` : r;
              const active = regionFilter === r;
              return (
                <button
                  key={r || 'all'}
                  type="button"
                  onClick={() => setRegionFilter(r)}
                  aria-pressed={active}
                  className={`px-2.5 py-1 transition-colors ${
                    active
                      ? 'bg-[var(--paper-canvas)] font-semibold text-[var(--ink-primary)] shadow-xs'
                      : 'text-[var(--ink-muted)] hover:text-[var(--ink-primary)]'
                  }`}
                >
                  {label}
                </button>
              );
            })}
          </div>
        </div>

        {/* Section-Specific Boards */}
        <Suspense
          fallback={
            <p className="font-ui py-4 text-[13px] text-[var(--ink-muted)]" role="status">
              正在载入看板…
            </p>
          }
        >
          {activeSection === 'finance' && market && <MarketCloseBoard data={market} />}
          {activeSection === 'ai' && arena && <ArenaLeaderboardBoard data={arena} />}
          {activeSection === 'world' && (
            <WorldPoliticsMap
              stories={filteredStories}
              readIds={readIds}
              onJumpToStory={(story) => onOpenStory(story, issue.id)}
            />
          )}
        </Suspense>

        {/* Section Content Streams */}
        {activeSection === 'finance' ? (
          <div className="space-y-9">
            {/* Market & Macro Stories (Original A2) */}
            <section aria-labelledby="finance-market-heading">
              <div className="mb-2 flex items-baseline justify-between gap-2">
                <h3
                  id="finance-market-heading"
                  className="font-serif-headline text-[1.18rem] font-semibold text-[var(--ink-primary)]"
                >
                  市场与宏观报道
                </h3>
                <span className="font-ui text-[11.5px] text-[var(--ink-muted)]">
                  {marketStories.length} 条
                </span>
              </div>

              {marketStories.length > 0 ? (
                <BriefingStoryList
                  stories={marketStories}
                  editionId={issue.id}
                  readIds={readIds}
                  skippedIds={skippedIds}
                  getSources={getSources}
                  onOpenStory={onOpenStory}
                />
              ) : (
                <p className="font-ui border-t border-[var(--rule-hairline)] py-4 text-[13.5px] text-[var(--ink-muted)]">
                  当前筛选下暂无市场与宏观报道。
                </p>
              )}
            </section>

            {/* Cross-Perspective Research Articles (Original A3, strictly deduplicated against Broker Morning Panel) */}
            <section aria-labelledby="finance-research-heading">
              <div className="mb-2 flex items-baseline justify-between gap-2">
                <div>
                  <h3
                    id="finance-research-heading"
                    className="font-serif-headline text-[1.18rem] font-semibold text-[var(--ink-primary)]"
                  >
                    投行研报与机构观点
                  </h3>
                </div>
                <span className="font-ui text-[11.5px] text-[var(--ink-muted)]">
                  {researchStories.length} 篇
                </span>
              </div>

              {researchStories.length > 0 ? (
                <BriefingStoryList
                  stories={researchStories}
                  editionId={issue.id}
                  readIds={readIds}
                  skippedIds={skippedIds}
                  getSources={getSources}
                  onOpenStory={onOpenStory}
                />
              ) : (
                <p className="font-ui border-t border-[var(--rule-hairline)] py-4 text-[13.5px] text-[var(--ink-muted)]">
                  当前筛选下暂无研报或机构观点。
                </p>
              )}
            </section>

            {/* Full-Width Today's Broker Morning Meetings Panel (Lower Content Area) */}
            <BrokerMorningPanel
              editionId={issue.id}
              date={issue.date}
              rows={brokerRows}
              issueStories={issue.events}
              onOpenStory={(story, ed) => onOpenStory(story, ed)}
            />
          </div>
        ) : filteredStories.length > 0 ? (
          <BriefingStoryList
            stories={filteredStories}
            editionId={issue.id}
            readIds={readIds}
            skippedIds={skippedIds}
            getSources={getSources}
            onOpenStory={onOpenStory}
          />
        ) : (
          <div className="font-ui border border-[var(--rule-hairline)] bg-[var(--paper-soft)]/70 p-8 text-center text-[13.5px] text-[var(--ink-muted)]">
            {regionFilter
              ? `本栏「${regionFilter}」筛选下暂无报道，请切换查看全部。`
              : '本期该栏目暂无报道。'}
          </div>
        )}
      </PageTurner>
    </div>
  );
}
