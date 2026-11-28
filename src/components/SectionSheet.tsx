import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { ArenaSnapshot, MarketSnapshot, Region, SectionCode, Story } from '../types/news';
import { getSectionMeta, getSectionStories } from '../utils/edition';
import { prefersReducedMotion } from '../utils/motion';
import { ArenaLeaderboardBoard } from './ArenaLeaderboardBoard';
import { BriefsRail } from './BriefsRail';
import { MarketCloseBoard } from './MarketCloseBoard';
import { StoryArticle } from './StoryArticle';
import { WorldPoliticsMap } from './WorldPoliticsMap';

function estimateStoryHeight(story: Story, preferGraphicOverPhoto: boolean): number {
  const showPhoto = Boolean(story.media) && !(preferGraphicOverPhoto && story.graphic);
  const showGraphic = Boolean(story.graphic) && (preferGraphicOverPhoto || !story.media);
  const textLines = Math.ceil((story.summary?.length || 90) / 26);
  const titleLines = Math.ceil((story.title?.length || 20) / 16);
  return 115 + titleLines * 32 + textLines * 26 + (showPhoto ? 255 : 0) + (showGraphic ? 185 : 0);
}

interface BalancedLayout {
  /** Optional full-width horizontal lead banner (eliminates odd-count orphan or 1-photo-vs-1-text gap) */
  bannerLead: Story | null;
  /** Independent height-balanced left & right newspaper columns */
  leftCol: Story[];
  rightCol: Story[];
  /** Stories whose timelines should default open to compensate residual column height difference */
  autoExpandTimelineIds: Set<string>;
  /** When exactly 2 stories have a big height gap (1 visual + 1 text), stack cleanly instead of lopsided row */
  stackedPair: Story[] | null;
}

function buildBalancedBroadsheet(
  stories: Story[],
  preferGraphicOverPhoto: boolean,
): BalancedLayout {
  const empty: BalancedLayout = {
    bannerLead: null,
    leftCol: [],
    rightCol: [],
    autoExpandTimelineIds: new Set(),
    stackedPair: null,
  };
  if (stories.length === 0) return empty;
  if (stories.length === 1) {
    return { ...empty, bannerLead: stories[0] };
  }

  if (stories.length === 2) {
    const h0 = estimateStoryHeight(stories[0], preferGraphicOverPhoto);
    const h1 = estimateStoryHeight(stories[1], preferGraphicOverPhoto);
    const hasVisual0 = Boolean(stories[0].media || stories[0].graphic);
    const hasVisual1 = Boolean(stories[1].media || stories[1].graphic);
    // If one is a tall photo/graphic card and the other is short text-only, avoid lopsided side-by-side gap
    if (Math.abs(h0 - h1) > 135 && hasVisual0 !== hasVisual1) {
      const visualFirst = hasVisual0 ? [stories[0], stories[1]] : [stories[1], stories[0]];
      return { ...empty, stackedPair: visualFirst };
    }
    return { ...empty, leftCol: [stories[0]], rightCol: [stories[1]] };
  }

  // 3+ stories: pull a full-width banner lead only when count is odd (keeps columns even & balanced)
  let bannerLead: Story | null = null;
  let pool = stories;
  if (stories.length % 2 === 1) {
    bannerLead = stories[0];
    pool = stories.slice(1);
  }

  // LPT (Longest Processing Time First) height-balanced column assignment
  const indexed = pool.map((story, idx) => ({
    story,
    idx,
    h: estimateStoryHeight(story, preferGraphicOverPhoto),
  }));
  indexed.sort((a, b) => b.h - a.h || a.idx - b.idx);

  const leftItems: typeof indexed = [];
  const rightItems: typeof indexed = [];
  let leftH = 0;
  let rightH = 0;

  for (const item of indexed) {
    if (leftH <= rightH) {
      leftItems.push(item);
      leftH += item.h;
    } else {
      rightItems.push(item);
      rightH += item.h;
    }
  }

  // Restore original editorial priority order within each independent column
  leftItems.sort((a, b) => a.idx - b.idx);
  rightItems.sort((a, b) => a.idx - b.idx);

  // If columns still differ noticeably (> 100px), auto-open timeline(s) in the shorter column
  const autoExpandTimelineIds = new Set<string>();
  const gap = Math.abs(leftH - rightH);
  if (gap > 100) {
    const shorter = leftH < rightH ? leftItems : rightItems;
    let remaining = gap;
    for (const item of shorter) {
      if (item.story.timeline.length > 0 && remaining > 60) {
        autoExpandTimelineIds.add(item.story.id);
        remaining -= item.story.timeline.length * 42 + 40;
      }
    }
  }

  return {
    bannerLead,
    leftCol: leftItems.map((x) => x.story),
    rightCol: rightItems.map((x) => x.story),
    autoExpandTimelineIds,
    stackedPair: null,
  };
}

interface SectionSheetProps {
  section: Exclude<SectionCode, 'A1'>;
  allEvents: Story[];
  marketData: MarketSnapshot | null;
  arenaData: ArenaSnapshot | null;
  readIds: Set<string>;
  savedIds: Set<string>;
  skippedIds: Set<string>;
  focusedStoryId: string | null;
  forceTimelineMap: Record<string, boolean>;
  onToggleRead: (story: Story) => void;
  onToggleSave: (story: Story) => void;
  onToggleSkip: (story: Story) => void;
  onMarkRead: (story: Story) => void;
}

export function SectionSheet({
  section,
  allEvents,
  marketData,
  arenaData,
  readIds,
  savedIds,
  skippedIds,
  focusedStoryId,
  forceTimelineMap,
  onToggleRead,
  onToggleSave,
  onToggleSkip,
  onMarkRead,
}: SectionSheetProps) {
  const [regionFilter, setRegionFilter] = useState<'' | Region>('');
  const [forceExpandStory, setForceExpandStory] = useState<{ id: string; seq: number } | null>(
    null,
  );
  const flashTimerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (flashTimerRef.current) window.clearTimeout(flashTimerRef.current);
    };
  }, []);

  const handleJumpFromMap = useCallback((story: Story) => {
    if (story.briefOnly) {
      setForceExpandStory((prev) => ({ id: story.id, seq: (prev?.seq ?? 0) + 1 }));
    }
    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        const el = document.getElementById(`story-${story.id}`);
        if (!el) return;
        el.scrollIntoView({
          block: 'center',
          behavior: prefersReducedMotion() ? 'auto' : 'smooth',
        });
        el.classList.remove('story-map-flash');
        void el.offsetWidth;
        el.classList.add('story-map-flash');
        if (flashTimerRef.current) window.clearTimeout(flashTimerRef.current);
        flashTimerRef.current = window.setTimeout(() => {
          el.classList.remove('story-map-flash');
        }, 1600);
      });
    });
  }, []);

  const meta = getSectionMeta(section);
  const sectionAll = getSectionStories(allEvents, section);
  const filtered =
    section !== 'A3' && regionFilter
      ? sectionAll.filter((s) => s.region === regionFilter)
      : sectionAll;

  // Dedicated A3 research groupings: Cross-perspective macro reports + Domestic morning briefings (<= 3)
  const cnOnUsReports = sectionAll.filter((s) => s.researchMeta?.kind === 'cn_on_us');
  const usOnCnReports = sectionAll.filter((s) => s.researchMeta?.kind === 'us_on_cn');
  const cnMorningBriefs = sectionAll.filter((s) => s.researchMeta?.kind === 'cn_morning').slice(0, 3);
  const otherA3Reports = sectionAll.filter(
    (s) => !s.researchMeta || !['cn_on_us', 'us_on_cn', 'cn_morning'].includes(s.researchMeta.kind),
  );

  const featureStories = filtered.filter((s) => !s.briefOnly);
  const briefStories = filtered.filter((s) => s.briefOnly);

  const balanced = useMemo(
    () => buildBalancedBroadsheet(featureStories, section === 'B1'),
    [featureStories, section],
  );

  return (
    <div>
      {/* Broadsheet Section Folio Banner */}
      <div className="mb-7 flex flex-wrap items-end justify-between gap-4 border-b-2 border-[var(--rule-ink)] pb-4">
        <div>
          <div className="flex items-center gap-2.5">
            <span className="bg-[var(--accent-coral)] px-2.5 py-0.5 font-mono-num text-[13px] font-medium text-[var(--on-primary)]">
              {meta.code}
            </span>
            <span className="font-mono-num text-[11px] tracking-[0.16em] uppercase text-[var(--ink-muted)]">
              {meta.english}
            </span>
          </div>
          <h2 className="font-serif-headline mt-2 text-[1.9rem] font-medium leading-tight text-[var(--ink-primary)] sm:text-[2.25rem]">
            {meta.name}
          </h2>
          <p className="mt-1 text-[13.5px] text-[var(--ink-muted)]">{meta.tagline}</p>
        </div>

        {/* Region Filter Tabs (omitted on A3 where cross-perspective layout handles grouping cleanly) */}
        {section === 'A3' ? (
          <div className="border border-[var(--rule-hairline)] bg-[var(--paper-soft)] px-3 py-1.5 font-mono-num text-[12px] text-[var(--ink-muted)]">
            交叉研报 <strong className="font-semibold text-[var(--ink-primary)]">{cnOnUsReports.length + usOnCnReports.length}</strong> 篇 ·
            国内晨报 <strong className="font-semibold text-[var(--ink-primary)]">{cnMorningBriefs.length}</strong>/3 篇
          </div>
        ) : (
          <div
            className="inline-flex border border-[var(--rule-hairline)] bg-[var(--paper-soft)] p-0.5 text-[12px]"
            role="group"
            aria-label="按地区筛选"
          >
            {(['', '国内', '海外'] as const).map((r) => {
              const label = r === '' ? `全部 (${sectionAll.length})` : r;
              const active = regionFilter === r;
              return (
                <button
                  key={r || 'all'}
                  type="button"
                  onClick={() => setRegionFilter(r)}
                  aria-pressed={active}
                  className={`px-3 py-1 transition-colors ${
                    active
                      ? 'bg-[var(--paper-canvas)] font-medium text-[var(--ink-primary)] shadow-xs'
                      : 'text-[var(--ink-muted)] hover:text-[var(--ink-primary)]'
                  }`}
                >
                  {label}
                </button>
              );
            })}
          </div>
        )}
      </div>

      {section === 'A2' && <MarketCloseBoard data={marketData} />}
      {section === 'B1' && <ArenaLeaderboardBoard data={arenaData} />}
      {section === 'C1' && (
        <WorldPoliticsMap
          stories={filtered}
          readIds={readIds}
          onJumpToStory={handleJumpFromMap}
        />
      )}

      {section === 'A3' ? (
        <div className="space-y-9">
          {/* A3 Block 1: Cross-Perspective Investment Bank Research (Prioritized) */}
          <section aria-label="中美投行交叉视野当日研报">
            <div className="mb-5 flex flex-wrap items-baseline justify-between gap-2 border-b border-[var(--rule-ink)] pb-2.5">
              <div>
                <span className="font-mono-num text-[11px] font-semibold tracking-[0.12em] uppercase text-[var(--accent-coral)]">
                  CROSS-PERSPECTIVE MACRO RESEARCH · 优先收录当日发布研报
                </span>
                <h3 className="font-serif-headline mt-0.5 text-[1.35rem] font-medium text-[var(--ink-primary)]">
                  投行交叉视野：中资看美国 · 美资看中国
                </h3>
              </div>
              <span className="text-[12px] text-[var(--ink-soft)]">
                仅收当日新发研报，无当日新稿不以旧闻充数
              </span>
            </div>

            <div className="grid grid-cols-1 gap-8 lg:grid-cols-2 lg:gap-0">
              {/* Left Column: Chinese Brokerages on US Economy */}
              <div className="lg:border-r lg:border-[var(--rule-hairline)] lg:pr-8">
                <div className="mb-4 flex items-center justify-between border-b border-[var(--rule-hairline)] bg-[var(--paper-soft)]/80 px-3.5 py-2">
                  <div>
                    <div className="font-serif-headline text-[15px] font-semibold text-[var(--ink-primary)]">
                      中资投行 / 券商看美国经济
                    </div>
                    <div className="text-[11.5px] text-[var(--ink-muted)]">
                      东方财富宏观研报一手原文 · 头部中资机构当日观点
                    </div>
                  </div>
                  <span className="font-mono-num text-[12px] font-semibold text-[var(--accent-coral)]">
                    {cnOnUsReports.length} 篇
                  </span>
                </div>

                {cnOnUsReports.length > 0 ? (
                  <div className="space-y-6">
                    {cnOnUsReports.map((story, idx) => (
                      <StoryArticle
                        key={story.id}
                        story={story}
                        variant={idx === 0 ? 'feature' : 'standard'}
                        aboveFold={idx === 0}
                        revealDelay={idx * 70}
                        isRead={readIds.has(story.id)}
                        isSaved={savedIds.has(story.id)}
                        isSkipped={skippedIds.has(story.id)}
                        isKeyboardFocused={focusedStoryId === story.id}
                        forceTimelineOpen={forceTimelineMap[story.id]}
                        onToggleRead={onToggleRead}
                        onToggleSave={onToggleSave}
                        onToggleSkip={onToggleSkip}
                        onMarkRead={onMarkRead}
                      />
                    ))}
                  </div>
                ) : (
                  <div className="border border-dashed border-[var(--rule-strong)] bg-[var(--paper-soft)]/50 px-5 py-8 text-center text-[13.5px] text-[var(--ink-muted)]">
                    本期采编窗口内暂无当日发布的中资券商美国宏观研报（非交易日或暂无新发）。
                  </div>
                )}
              </div>

              {/* Right Column: US Investment Banks on China Economy */}
              <div className="lg:pl-8">
                <div className="mb-4 flex items-center justify-between border-b border-[var(--rule-hairline)] bg-[var(--paper-soft)]/80 px-3.5 py-2">
                  <div>
                    <div className="font-serif-headline text-[15px] font-semibold text-[var(--ink-primary)]">
                      美资投行看中国经济
                    </div>
                    <div className="text-[11.5px] text-[var(--ink-muted)]">
                      高盛 · 摩根士丹利 · 摩根大通 · 美银 · 花旗当日观点
                    </div>
                  </div>
                  <span className="font-mono-num text-[12px] font-semibold text-[var(--accent-coral)]">
                    {usOnCnReports.length} 篇
                  </span>
                </div>

                {usOnCnReports.length > 0 ? (
                  <div className="space-y-6">
                    {usOnCnReports.map((story, idx) => (
                      <StoryArticle
                        key={story.id}
                        story={story}
                        variant={idx === 0 ? 'feature' : 'standard'}
                        aboveFold={idx === 0}
                        revealDelay={idx * 70}
                        isRead={readIds.has(story.id)}
                        isSaved={savedIds.has(story.id)}
                        isSkipped={skippedIds.has(story.id)}
                        isKeyboardFocused={focusedStoryId === story.id}
                        forceTimelineOpen={forceTimelineMap[story.id]}
                        onToggleRead={onToggleRead}
                        onToggleSave={onToggleSave}
                        onToggleSkip={onToggleSkip}
                        onMarkRead={onMarkRead}
                      />
                    ))}
                  </div>
                ) : (
                  <div className="border border-dashed border-[var(--rule-strong)] bg-[var(--paper-soft)]/50 px-5 py-8 text-center text-[13.5px] text-[var(--ink-muted)]">
                    本期采编窗口内暂未检索到当日发布的美资投行中国宏观研报观点（宁缺毋滥，不以历史旧报充数）。
                  </div>
                )}
              </div>
            </div>
          </section>

          {/* A3 Block 2: Domestic Institution Morning Briefings (Strictly <= 3) */}
          <section
            aria-label="国内机构当日晨报精华"
            className="border-t-2 border-[var(--rule-ink)] pt-7"
          >
            <div className="mb-5 flex flex-wrap items-baseline justify-between gap-2 border-b border-[var(--rule-hairline)] pb-2.5">
              <div>
                <span className="font-mono-num text-[11px] font-semibold tracking-[0.12em] uppercase text-[var(--ink-muted)]">
                  DOMESTIC MORNING BRIEFINGS · 仅收国内机构当日晨报
                </span>
                <h3 className="font-serif-headline mt-0.5 text-[1.28rem] font-medium text-[var(--ink-primary)]">
                  国内机构晨报精华
                </h3>
              </div>
              <span className="font-mono-num text-[12px] text-[var(--ink-soft)]">
                严控上限 3 篇 · 本期入选 {cnMorningBriefs.length} 篇
              </span>
            </div>

            {cnMorningBriefs.length > 0 ? (
              <div
                className={`grid grid-cols-1 gap-8 lg:gap-0 ${
                  cnMorningBriefs.length === 1
                    ? 'lg:grid-cols-1'
                    : cnMorningBriefs.length === 2
                      ? 'lg:grid-cols-2'
                      : 'lg:grid-cols-3'
                }`}
              >
                {cnMorningBriefs.map((story, idx) => (
                  <div
                    key={story.id}
                    className={
                      cnMorningBriefs.length === 1
                        ? ''
                        : cnMorningBriefs.length === 2
                          ? idx === 0
                            ? 'lg:border-r lg:border-[var(--rule-hairline)] lg:pr-8'
                            : 'lg:pl-8'
                          : idx === 0
                            ? 'lg:border-r lg:border-[var(--rule-hairline)] lg:pr-7'
                            : idx === 1
                              ? 'lg:border-r lg:border-[var(--rule-hairline)] lg:px-7'
                              : 'lg:pl-7'
                    }
                  >
                    <StoryArticle
                      story={story}
                      variant="compact"
                      revealDelay={idx * 70}
                      isRead={readIds.has(story.id)}
                      isSaved={savedIds.has(story.id)}
                      isSkipped={skippedIds.has(story.id)}
                      isKeyboardFocused={focusedStoryId === story.id}
                      forceTimelineOpen={forceTimelineMap[story.id]}
                      onToggleRead={onToggleRead}
                      onToggleSave={onToggleSave}
                      onToggleSkip={onToggleSkip}
                      onMarkRead={onMarkRead}
                    />
                  </div>
                ))}
              </div>
            ) : (
              <div className="border border-dashed border-[var(--rule-hairline)] bg-[var(--paper-soft)]/50 px-5 py-7 text-center text-[13.5px] text-[var(--ink-muted)]">
                本期采编窗口内暂无当日发布的国内机构晨报（周末及休市日不发晨报）。
              </div>
            )}
          </section>

          {otherA3Reports.length > 0 && (
            <section className="border-t border-[var(--rule-hairline)] pt-6">
              <div className="grid grid-cols-1 gap-8 md:grid-cols-2">
                {otherA3Reports.map((story) => (
                  <StoryArticle
                    key={story.id}
                    story={story}
                    variant="standard"
                    isRead={readIds.has(story.id)}
                    isSaved={savedIds.has(story.id)}
                    isSkipped={skippedIds.has(story.id)}
                    isKeyboardFocused={focusedStoryId === story.id}
                    forceTimelineOpen={forceTimelineMap[story.id]}
                    onToggleRead={onToggleRead}
                    onToggleSave={onToggleSave}
                    onToggleSkip={onToggleSkip}
                    onMarkRead={onMarkRead}
                  />
                ))}
              </div>
            </section>
          )}
        </div>
      ) : filtered.length === 0 ? (
        <div className="border border-[var(--rule-hairline)] bg-[var(--paper-soft)] p-10 text-center text-[14px] text-[var(--ink-muted)]">
          本版「{regionFilter}」筛选下暂无报道，请切换查看全部。
        </div>
      ) : (
        <>
          {/* Case A: Lopsided 2-story pair (1 visual + 1 text) -> Horizontal Lead Banner + Clean Follow-up */}
          {balanced.stackedPair && (
            <section className="space-y-7">
              <StoryArticle
                story={balanced.stackedPair[0]}
                variant="feature"
                aboveFold
                horizontalMedia
                preferGraphicOverPhoto={section === 'B1'}
                isRead={readIds.has(balanced.stackedPair[0].id)}
                isSaved={savedIds.has(balanced.stackedPair[0].id)}
                isSkipped={skippedIds.has(balanced.stackedPair[0].id)}
                isKeyboardFocused={focusedStoryId === balanced.stackedPair[0].id}
                forceTimelineOpen={forceTimelineMap[balanced.stackedPair[0].id]}
                onToggleRead={onToggleRead}
                onToggleSave={onToggleSave}
                onToggleSkip={onToggleSkip}
                onMarkRead={onMarkRead}
              />
              <div className="border-t border-[var(--rule-hairline)] pt-7">
                <StoryArticle
                  story={balanced.stackedPair[1]}
                  variant="standard"
                  aboveFold
                  defaultTimelineOpen={balanced.stackedPair[1].timeline.length > 0}
                  preferGraphicOverPhoto={section === 'B1'}
                  isRead={readIds.has(balanced.stackedPair[1].id)}
                  isSaved={savedIds.has(balanced.stackedPair[1].id)}
                  isSkipped={skippedIds.has(balanced.stackedPair[1].id)}
                  isKeyboardFocused={focusedStoryId === balanced.stackedPair[1].id}
                  forceTimelineOpen={forceTimelineMap[balanced.stackedPair[1].id]}
                  onToggleRead={onToggleRead}
                  onToggleSave={onToggleSave}
                  onToggleSkip={onToggleSkip}
                  onMarkRead={onMarkRead}
                />
              </div>
            </section>
          )}

          {/* Case B: Optional Full-Width Horizontal Lead Banner (odd feature count or single lead) */}
          {balanced.bannerLead && (
            <section
              className={
                balanced.leftCol.length > 0 || balanced.rightCol.length > 0
                  ? 'border-b border-[var(--rule-ink)] pb-7'
                  : ''
              }
            >
              <StoryArticle
                story={balanced.bannerLead}
                variant="feature"
                aboveFold
                horizontalMedia
                preferGraphicOverPhoto={section === 'B1'}
                isRead={readIds.has(balanced.bannerLead.id)}
                isSaved={savedIds.has(balanced.bannerLead.id)}
                isSkipped={skippedIds.has(balanced.bannerLead.id)}
                isKeyboardFocused={focusedStoryId === balanced.bannerLead.id}
                forceTimelineOpen={forceTimelineMap[balanced.bannerLead.id]}
                onToggleRead={onToggleRead}
                onToggleSave={onToggleSave}
                onToggleSkip={onToggleSkip}
                onMarkRead={onMarkRead}
              />
            </section>
          )}

          {/* Case C: Height-Balanced Independent 2-Column Broadsheet Stream (eliminates row-locked white gaps) */}
          {(balanced.leftCol.length > 0 || balanced.rightCol.length > 0) && (
            <section className={balanced.bannerLead ? 'mt-7' : ''}>
              <div className="grid grid-cols-1 gap-8 md:grid-cols-2 md:gap-0">
                {/* Left Newspaper Column */}
                <div className="divide-y divide-[var(--rule-hairline)] md:border-r md:border-[var(--rule-hairline)] md:pr-8">
                  {balanced.leftCol.map((story, idx) => (
                    <div key={story.id} className={idx === 0 ? 'pb-7 last:pb-0' : 'py-7 last:pb-0'}>
                      <StoryArticle
                        story={story}
                        variant={idx === 0 && !balanced.bannerLead ? 'feature' : 'standard'}
                        aboveFold={idx === 0 && !balanced.bannerLead}
                        revealDelay={idx * 70}
                        preferGraphicOverPhoto={section === 'B1'}
                        defaultTimelineOpen={balanced.autoExpandTimelineIds.has(story.id)}
                        isRead={readIds.has(story.id)}
                        isSaved={savedIds.has(story.id)}
                        isSkipped={skippedIds.has(story.id)}
                        isKeyboardFocused={focusedStoryId === story.id}
                        forceTimelineOpen={forceTimelineMap[story.id]}
                        onToggleRead={onToggleRead}
                        onToggleSave={onToggleSave}
                        onToggleSkip={onToggleSkip}
                        onMarkRead={onMarkRead}
                      />
                    </div>
                  ))}
                </div>

                {/* Right Newspaper Column */}
                <div className="divide-y divide-[var(--rule-hairline)] md:pl-8">
                  {balanced.rightCol.map((story, idx) => (
                    <div key={story.id} className={idx === 0 ? 'pb-7 last:pb-0' : 'py-7 last:pb-0'}>
                      <StoryArticle
                        story={story}
                        variant={idx === 0 && !balanced.bannerLead ? 'feature' : 'standard'}
                        aboveFold={idx === 0 && !balanced.bannerLead}
                        revealDelay={idx * 70 + 45}
                        preferGraphicOverPhoto={section === 'B1'}
                        defaultTimelineOpen={balanced.autoExpandTimelineIds.has(story.id)}
                        isRead={readIds.has(story.id)}
                        isSaved={savedIds.has(story.id)}
                        isSkipped={skippedIds.has(story.id)}
                        isKeyboardFocused={focusedStoryId === story.id}
                        forceTimelineOpen={forceTimelineMap[story.id]}
                        onToggleRead={onToggleRead}
                        onToggleSave={onToggleSave}
                        onToggleSkip={onToggleSkip}
                        onMarkRead={onMarkRead}
                      />
                    </div>
                  ))}
                </div>
              </div>
            </section>
          )}

          {/* C1 Long-Tail Politics Compact Briefs Rail */}
          {briefStories.length > 0 && (
            <BriefsRail
              title="国际时政简讯栏 · World in Brief"
              subtitle="常规外事与地区动态默认收束为单句导语，保持全报清爽，点击任意条目即可就地展开全文、配图与时间线。"
              stories={briefStories}
              readIds={readIds}
              savedIds={savedIds}
              focusedStoryId={focusedStoryId}
              forceExpandStory={forceExpandStory}
              onToggleRead={onToggleRead}
              onToggleSave={onToggleSave}
              onMarkRead={onMarkRead}
            />
          )}
        </>
      )}
    </div>
  );
}
