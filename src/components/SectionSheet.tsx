import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { ArenaSnapshot, MarketSnapshot, Region, SectionCode, Story } from '../types/news';
import { getSectionMeta, getSectionStories } from '../utils/edition';
import { buildBalancedBroadsheet, estimateStoryHeight } from '../utils/layout';
import { prefersReducedMotion } from '../utils/motion';
import { ArenaLeaderboardBoard } from './ArenaLeaderboardBoard';
import { BalancedBroadsheetSection } from './BalancedBroadsheetSection';
import { BriefsRail } from './BriefsRail';
import { MarketCloseBoard } from './MarketCloseBoard';
import { StoryArticle } from './StoryArticle';
import { WorldPoliticsMap } from './WorldPoliticsMap';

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

  // Dynamic A3 Research Layout Planner: measures daily volume & visual heights across all 3 sub-groups
  const a3Layout = useMemo(() => {
    const cnOnUs = sectionAll.filter((s) => s.researchMeta?.kind === 'cn_on_us');
    const usOnCn = sectionAll.filter((s) => s.researchMeta?.kind === 'us_on_cn');
    const cnMorning = sectionAll.filter((s) => s.researchMeta?.kind === 'cn_morning').slice(0, 3);
    const others = sectionAll.filter(
      (s) =>
        !s.researchMeta || !['cn_on_us', 'us_on_cn', 'cn_morning'].includes(s.researchMeta.kind),
    );

    const sumH = (list: Story[]) =>
      list.reduce((acc, st, i) => acc + estimateStoryHeight(st) + (i > 0 ? 44 : 0), 0);

    const cnH = sumH(cnOnUs);
    const usH = sumH(usOnCn);
    const morningH = cnMorning.length > 0 ? sumH(cnMorning) + 92 : 0;

    let mode: 'split-clean' | 'split-tuck-right' | 'split-tuck-left' | 'unified-balanced' =
      'unified-balanced';

    if (cnOnUs.length > 0 && usOnCn.length > 0) {
      const naturalGap = Math.abs(cnH - usH);
      const tuckRightGap = Math.abs(cnH - (usH + morningH));
      const tuckLeftGap = Math.abs(cnH + morningH - usH);

      if (cnMorning.length > 0 && cnH > usH + 200 && tuckRightGap <= 260) {
        // Auto-tuck Domestic Morning Briefings under the shorter Right column!
        mode = 'split-tuck-right';
      } else if (cnMorning.length > 0 && usH > cnH + 200 && tuckLeftGap <= 260) {
        // Auto-tuck Domestic Morning Briefings under the shorter Left column!
        mode = 'split-tuck-left';
      } else if (naturalGap <= 260) {
        // Cross columns are naturally symmetric; morning briefs get their own balanced lower strip
        mode = 'split-clean';
      } else {
        // Big asymmetric daily volume (or 0 morning briefs on weekend): interleave cleanly via LPT!
        mode = 'unified-balanced';
      }
    }

    // Interleave cnOnUs, usOnCn, cnMorning cleanly before height-balancing when unified-balanced runs
    const interleaved: Story[] = [];
    const crossMax = Math.max(cnOnUs.length, usOnCn.length);
    for (let i = 0; i < crossMax; i++) {
      if (i < cnOnUs.length) interleaved.push(cnOnUs[i]);
      if (i < usOnCn.length) interleaved.push(usOnCn[i]);
    }
    interleaved.push(...cnMorning, ...others);

    return {
      cnOnUs,
      usOnCn,
      cnMorning,
      mode,
      unifiedBalanced: buildBalancedBroadsheet(interleaved),
    };
  }, [sectionAll]);

  const featureStories = filtered.filter((s) => !s.briefOnly);
  const briefStories = filtered.filter((s) => s.briefOnly);

  const balanced = useMemo(
    () => buildBalancedBroadsheet(featureStories, { preferGraphicOverPhoto: section === 'B1' }),
    [featureStories, section],
  );

  const renderBalancedStream = (
    plan: ReturnType<typeof buildBalancedBroadsheet>,
    preferGraphic = false,
  ) => (
    <BalancedBroadsheetSection
      plan={plan}
      aboveFoldTop
      preferGraphicOverPhoto={preferGraphic}
      readIds={readIds}
      savedIds={savedIds}
      skippedIds={skippedIds}
      focusedStoryId={focusedStoryId}
      forceTimelineMap={forceTimelineMap}
      onToggleRead={onToggleRead}
      onToggleSave={onToggleSave}
      onToggleSkip={onToggleSkip}
      onMarkRead={onMarkRead}
    />
  );

  const renderMorningSubBlock = (briefs: Story[]) => (
    <div className="mt-7 border-t-2 border-[var(--rule-ink)] pt-5">
      <div className="mb-4 flex items-center justify-between border-b border-[var(--rule-hairline)] bg-[var(--paper-soft)]/80 px-3.5 py-2">
        <div>
          <div className="font-serif-headline text-[15px] font-semibold text-[var(--ink-primary)]">
            国内机构晨报精华
          </div>
          <div className="text-[11.5px] text-[var(--ink-muted)]">
            仅收国内机构当日晨会观点 · 上限 3 篇
          </div>
        </div>
        <span className="font-mono-num text-[12px] font-semibold text-[var(--accent-coral)]">
          {briefs.length} 篇
        </span>
      </div>
      <div className="divide-y divide-[var(--rule-hairline)]">
        {briefs.map((story, idx) => (
          <div key={story.id} className={idx === 0 ? 'pb-6 last:pb-0' : 'py-6 last:pb-0'}>
            <StoryArticle
              story={story}
              variant="compact"
              revealDelay={idx * 65}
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

        {/* Region Filter Tabs or A3 Live Quota Summary */}
        {section === 'A3' ? (
          <div className="border border-[var(--rule-hairline)] bg-[var(--paper-soft)] px-3 py-1.5 font-mono-num text-[12px] text-[var(--ink-muted)]">
            中资看美 <strong className="font-semibold text-[var(--ink-primary)]">{a3Layout.cnOnUs.length}</strong> ·{' '}
            美资看中 <strong className="font-semibold text-[var(--ink-primary)]">{a3Layout.usOnCn.length}</strong> ·{' '}
            国内晨报 <strong className="font-semibold text-[var(--ink-primary)]">{a3Layout.cnMorning.length}</strong>/3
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
        sectionAll.length === 0 ? (
          <div className="border border-dashed border-[var(--rule-strong)] bg-[var(--paper-soft)]/60 p-10 text-center text-[14px] text-[var(--ink-muted)]">
            本期采编窗口内暂无当日发布的交叉视角投行研报或国内机构晨报（休市或暂无新发，不以历史旧报充数）。
          </div>
        ) : (
          <div className="space-y-8">
            {/* Compact Status Strip for A3 */}
            <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-[var(--rule-ink)] pb-2.5">
              <div>
                <span className="font-mono-num text-[11px] font-semibold tracking-[0.12em] uppercase text-[var(--accent-coral)]">
                  CROSS-PERSPECTIVE MACRO RESEARCH · 自适应平衡编排
                </span>
                <h3 className="font-serif-headline mt-0.5 text-[1.32rem] font-medium text-[var(--ink-primary)]">
                  {a3Layout.mode === 'unified-balanced'
                    ? '当日研报与机构观点（随每日稿量自动配平双栏）'
                    : '投行交叉视野：中资看美国 · 美资看中国'}
                </h3>
              </div>
              <span className="text-[12px] text-[var(--ink-soft)]">
                {a3Layout.cnMorning.length === 0
                  ? '仅收当日新发研报 · 本期无新发国内晨报（自动隐去空栏）'
                  : '仅收当日新发研报 · 已自动平衡双栏高度'}
              </span>
            </div>

            {a3Layout.mode === 'unified-balanced' ? (
              renderBalancedStream(a3Layout.unifiedBalanced)
            ) : (
              <>
                <div className="grid grid-cols-1 gap-8 lg:grid-cols-2 lg:gap-0">
                  {/* Left Column: Chinese Brokerages on US Economy (+ tucked morning briefs when shorter) */}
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
                        {a3Layout.cnOnUs.length} 篇
                      </span>
                    </div>

                    <div className="divide-y divide-[var(--rule-hairline)]">
                      {a3Layout.cnOnUs.map((story, idx) => (
                        <div key={story.id} className={idx === 0 ? 'pb-6 last:pb-0' : 'py-6 last:pb-0'}>
                          <StoryArticle
                            story={story}
                            variant={idx === 0 ? 'feature' : 'standard'}
                            aboveFold={idx === 0}
                            revealDelay={idx * 65}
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

                    {a3Layout.mode === 'split-tuck-left' &&
                      a3Layout.cnMorning.length > 0 &&
                      renderMorningSubBlock(a3Layout.cnMorning)}
                  </div>

                  {/* Right Column: US Investment Banks on China Economy (+ tucked morning briefs when shorter) */}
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
                        {a3Layout.usOnCn.length} 篇
                      </span>
                    </div>

                    <div className="divide-y divide-[var(--rule-hairline)]">
                      {a3Layout.usOnCn.map((story, idx) => (
                        <div key={story.id} className={idx === 0 ? 'pb-6 last:pb-0' : 'py-6 last:pb-0'}>
                          <StoryArticle
                            story={story}
                            variant={idx === 0 ? 'feature' : 'standard'}
                            aboveFold={idx === 0}
                            revealDelay={idx * 65 + 40}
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

                    {a3Layout.mode === 'split-tuck-right' &&
                      a3Layout.cnMorning.length > 0 &&
                      renderMorningSubBlock(a3Layout.cnMorning)}
                  </div>
                </div>

                {/* Standalone full-width Domestic Morning strip ONLY when Left & Right are naturally symmetric */}
                {a3Layout.mode === 'split-clean' && a3Layout.cnMorning.length > 0 && (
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
                        严控上限 3 篇 · 本期入选 {a3Layout.cnMorning.length} 篇
                      </span>
                    </div>

                    <div
                      className={`grid grid-cols-1 gap-8 lg:gap-0 ${
                        a3Layout.cnMorning.length === 1
                          ? 'lg:grid-cols-1'
                          : a3Layout.cnMorning.length === 2
                            ? 'lg:grid-cols-2'
                            : 'lg:grid-cols-3'
                      }`}
                    >
                      {a3Layout.cnMorning.map((story, idx) => (
                        <div
                          key={story.id}
                          className={
                            a3Layout.cnMorning.length === 1
                              ? ''
                              : a3Layout.cnMorning.length === 2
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
                  </section>
                )}
              </>
            )}
          </div>
        )
      ) : filtered.length === 0 ? (
        <div className="border border-[var(--rule-hairline)] bg-[var(--paper-soft)] p-10 text-center text-[14px] text-[var(--ink-muted)]">
          本版「{regionFilter}」筛选下暂无报道，请切换查看全部。
        </div>
      ) : (
        <>
          {renderBalancedStream(balanced, section === 'B1')}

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
