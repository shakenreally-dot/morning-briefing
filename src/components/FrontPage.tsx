import { useMemo } from 'react';
import { ArrowRight, Check } from 'lucide-react';
import type { SectionCode, Story } from '../types/news';
import { extractLeadSentence, getSectionStories } from '../utils/edition';
import { buildBalancedBroadsheet, estimateStoryHeight } from '../utils/layout';
import { BalancedBroadsheetSection } from './BalancedBroadsheetSection';
import { ImportanceBadge } from './ImportanceBadge';
import { StoryArticle } from './StoryArticle';

interface FrontPageProps {
  allEvents: Story[];
  readIds: Set<string>;
  savedIds: Set<string>;
  skippedIds: Set<string>;
  focusedStoryId: string | null;
  forceTimelineMap: Record<string, boolean>;
  onToggleRead: (story: Story) => void;
  onToggleSave: (story: Story) => void;
  onToggleSkip: (story: Story) => void;
  onMarkRead: (story: Story) => void;
  onJumpToStory: (section: SectionCode, storyId: string) => void;
  onTurnSection: (target: SectionCode, direction: 'next' | 'prev') => void;
}

export function FrontPage({
  allEvents,
  readIds,
  savedIds,
  skippedIds,
  focusedStoryId,
  forceTimelineMap,
  onToggleRead,
  onToggleSave,
  onToggleSkip,
  onMarkRead,
  onJumpToStory,
  onTurnSection,
}: FrontPageProps) {
  const frontStories = getSectionStories(allEvents, 'A1');
  const leadHero = frontStories[0];

  // Curated highlights for right-hand "Today's Edition Guide" & compact World Wire
  const a2Stories = getSectionStories(allEvents, 'A2');
  const a3Stories = getSectionStories(allEvents, 'A3');
  const b1Stories = getSectionStories(allEvents, 'B1');
  const c1Featured = getSectionStories(allEvents, 'C1').filter((s) => !s.briefOnly);

  /**
   * Adaptive Tier 1 Left Fold Symmetry:
   * Right 4-col Edition Guide + World Wire averages ~620px in height.
   * When Lead Hero (#1) lacks a photo/graphic (e.g. text-only institutional notice ~260px),
   * pull the second A1 story (#2) directly beneath #1 inside the 8-col Hero column so Left & Right
   * settle at balanced heights with zero blank void; all remaining stories then flow into the
   * adaptive height-balanced broadsheet stream below.
   */
  const { heroCompanion, remainingStories } = useMemo(() => {
    if (!leadHero) return { heroCompanion: null, remainingStories: [] as Story[] };
    const leadEstH = estimateStoryHeight(leadHero);
    const hasVisualLead = Boolean(leadHero.media || leadHero.graphic);
    const canStackCompanion = !hasVisualLead && leadEstH < 430 && frontStories.length >= 3;
    if (canStackCompanion) {
      return {
        heroCompanion: frontStories[1],
        remainingStories: frontStories.slice(2),
      };
    }
    return {
      heroCompanion: null,
      remainingStories: frontStories.slice(1),
    };
  }, [frontStories, leadHero]);

  const balancedLower = useMemo(
    () => buildBalancedBroadsheet(remainingStories),
    [remainingStories],
  );

  if (!leadHero) return null;

  return (
    <div className="space-y-8">
      {/* Section Header Strip */}
      <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-[var(--rule-ink)] pb-2.5">
        <div className="flex items-baseline gap-3">
          <span className="bg-[var(--ink-primary)] px-2 py-0.5 font-mono-num text-[12px] font-medium text-[var(--on-dark)]">
            A1
          </span>
          <h2 className="font-serif-headline text-[1.15rem] font-medium text-[var(--ink-primary)]">
            头版要闻
          </h2>
          <span className="font-mono-num hidden text-[11px] tracking-[0.14em] uppercase text-[var(--ink-soft)] sm:inline">
            FRONT PAGE · FINANCE, ECONOMY &amp; AI FIRST
          </span>
        </div>
        <span className="font-mono-num text-[11.5px] text-[var(--ink-muted)]">
          精选 {frontStories.length} 篇核心大稿 · 附全报导读
        </span>
      </div>

      {/* ================================================================
          TIER 1 (Above-the-fold): Height-Aware 8-col Hero Fold + 4-col Index Rail
         ================================================================ */}
      <section className="grid grid-cols-1 gap-8 lg:grid-cols-12 lg:gap-0">
        {/* Left 8 columns: Front Page Lead Story (+ auto companion when Lead has no visual block) */}
        <div className="lg:col-span-8 lg:border-r lg:border-[var(--rule-hairline)] lg:pr-8">
          <div className="mb-2 inline-flex items-center gap-2 font-mono-num text-[11px] font-medium tracking-[0.12em] uppercase text-[var(--accent-coral)]">
            <span className="inline-block h-[6px] w-[6px] bg-[var(--accent-coral)]" />
            <span>今日头版主稿 · LEAD STORY</span>
          </div>
          <StoryArticle
            story={leadHero}
            variant="hero"
            aboveFold
            defaultTimelineOpen={!heroCompanion && leadHero.timeline.length > 0 && !leadHero.media && !leadHero.graphic}
            isRead={readIds.has(leadHero.id)}
            isSaved={savedIds.has(leadHero.id)}
            isSkipped={skippedIds.has(leadHero.id)}
            isKeyboardFocused={focusedStoryId === leadHero.id}
            forceTimelineOpen={forceTimelineMap[leadHero.id]}
            onToggleRead={onToggleRead}
            onToggleSave={onToggleSave}
            onToggleSkip={onToggleSkip}
            onMarkRead={onMarkRead}
          />

          {heroCompanion && (
            <div className="mt-6 border-t border-[var(--rule-ink)] pt-6">
              <div className="mb-2 font-mono-num text-[10.5px] font-medium tracking-[0.12em] uppercase text-[var(--ink-soft)]">
                头版并重 · CO-LEAD DISPATCH
              </div>
              <StoryArticle
                story={heroCompanion}
                variant="feature"
                aboveFold
                horizontalMedia={Boolean(heroCompanion.media)}
                defaultTimelineOpen={heroCompanion.timeline.length > 0 && !heroCompanion.media && !heroCompanion.graphic}
                isRead={readIds.has(heroCompanion.id)}
                isSaved={savedIds.has(heroCompanion.id)}
                isSkipped={skippedIds.has(heroCompanion.id)}
                isKeyboardFocused={focusedStoryId === heroCompanion.id}
                forceTimelineOpen={forceTimelineMap[heroCompanion.id]}
                onToggleRead={onToggleRead}
                onToggleSave={onToggleSave}
                onToggleSkip={onToggleSkip}
                onMarkRead={onMarkRead}
              />
            </div>
          )}
        </div>

        {/* Right 4 columns: Broadsheet "Inside This Issue" Guide + Compact World Wire */}
        <aside className="flex flex-col justify-between gap-6 lg:col-span-4 lg:pl-8">
          {/* Edition Index Box */}
          <div className="border border-[var(--rule-hairline)] bg-[var(--paper-soft)]/80 p-5">
            <div className="flex items-center justify-between border-b border-[var(--rule-ink)] pb-2">
              <h3 className="font-serif-headline text-[1rem] font-semibold text-[var(--ink-primary)]">
                今日导读 · 30 秒速览
              </h3>
              <span className="font-mono-num text-[10.5px] tracking-[0.1em] uppercase text-[var(--accent-coral)]">
                INDEX
              </span>
            </div>

            <div className="mt-3.5 space-y-4">
              {/* Finance & Economy quick picks */}
              <div>
                <button
                  type="button"
                  onClick={() => onTurnSection('A2', 'next')}
                  className="mb-1.5 flex w-full items-center justify-between text-[12px] font-medium text-[var(--accent-coral)] hover:underline"
                >
                  <span className="font-mono-num">A2 金融与财经（{a2Stories.length}）</span>
                  <ArrowRight className="h-3.5 w-3.5" />
                </button>
                <ul className="space-y-2 border-l border-[var(--rule-hairline)] pl-3">
                  {a2Stories.slice(0, 3).map((s) => (
                    <li key={s.id}>
                      <button
                        type="button"
                        onClick={() => onJumpToStory('A2', s.id)}
                        className="group flex w-full items-start gap-1.5 text-left text-[13px] leading-snug text-[var(--ink-strong)] hover:text-[var(--accent-coral)]"
                      >
                        {readIds.has(s.id) && (
                          <Check className="mt-0.5 h-3 w-3 shrink-0 text-[var(--accent-coral)]" />
                        )}
                        <span className={readIds.has(s.id) ? 'text-[var(--ink-muted)]' : ''}>
                          {s.title}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              </div>

              {/* A3 Research & Morning Briefings quick picks */}
              {a3Stories.length > 0 && (
                <div className="border-t border-[var(--rule-hairline)] pt-3.5">
                  <button
                    type="button"
                    onClick={() => onTurnSection('A3', 'next')}
                    className="mb-1.5 flex w-full items-center justify-between text-[12px] font-medium text-[var(--accent-coral)] hover:underline"
                  >
                    <span className="font-mono-num">A3 研报与晨报（{a3Stories.length}）</span>
                    <ArrowRight className="h-3.5 w-3.5" />
                  </button>
                  <ul className="space-y-2 border-l border-[var(--rule-hairline)] pl-3">
                    {a3Stories.slice(0, 3).map((s) => (
                      <li key={s.id}>
                        <button
                          type="button"
                          onClick={() => onJumpToStory('A3', s.id)}
                          className="group flex w-full items-start gap-1.5 text-left text-[13px] leading-snug text-[var(--ink-strong)] hover:text-[var(--accent-coral)]"
                        >
                          {readIds.has(s.id) && (
                            <Check className="mt-0.5 h-3 w-3 shrink-0 text-[var(--accent-coral)]" />
                          )}
                          <span className={readIds.has(s.id) ? 'text-[var(--ink-muted)]' : ''}>
                            {s.title}
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {/* AI & Tech quick picks */}
              <div className="border-t border-[var(--rule-hairline)] pt-3.5">
                <button
                  type="button"
                  onClick={() => onTurnSection('B1', 'next')}
                  className="mb-1.5 flex w-full items-center justify-between text-[12px] font-medium text-[var(--accent-coral)] hover:underline"
                >
                  <span className="font-mono-num">B1 人工智能与科技（{b1Stories.length}）</span>
                  <ArrowRight className="h-3.5 w-3.5" />
                </button>
                <ul className="space-y-2 border-l border-[var(--rule-hairline)] pl-3">
                  {b1Stories.slice(0, 3).map((s) => (
                    <li key={s.id}>
                      <button
                        type="button"
                        onClick={() => onJumpToStory('B1', s.id)}
                        className="group flex w-full items-start gap-1.5 text-left text-[13px] leading-snug text-[var(--ink-strong)] hover:text-[var(--accent-coral)]"
                      >
                        {readIds.has(s.id) && (
                          <Check className="mt-0.5 h-3 w-3 shrink-0 text-[var(--accent-coral)]" />
                        )}
                        <span className={readIds.has(s.id) ? 'text-[var(--ink-muted)]' : ''}>
                          {s.title}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            </div>
          </div>

          {/* Compressed World Politics Wire */}
          <div className="border-t-2 border-[var(--rule-ink)] pt-3.5">
            <div className="mb-2.5 flex items-baseline justify-between">
              <h3 className="font-serif-headline text-[0.95rem] font-semibold text-[var(--ink-primary)]">
                国际时政 · 一句速览
              </h3>
              <button
                type="button"
                onClick={() => onTurnSection('C1', 'next')}
                className="inline-flex items-center gap-0.5 font-mono-num text-[11px] text-[var(--ink-muted)] hover:text-[var(--accent-coral)]"
              >
                <span>翻至 C1</span>
                <ArrowRight className="h-3 w-3" />
              </button>
            </div>
            <ul className="divide-y divide-[var(--rule-hairline-soft)]">
              {c1Featured.slice(0, 4).map((s) => (
                <li key={s.id} className="py-2.5 first:pt-0 last:pb-0">
                  <button
                    type="button"
                    onClick={() => onJumpToStory('C1', s.id)}
                    className="group block w-full text-left"
                  >
                    <div className="mb-1">
                      <ImportanceBadge story={s} size="sm" />
                    </div>
                    <div className="font-serif-headline text-[13.5px] font-medium leading-snug text-[var(--ink-primary)] group-hover:text-[var(--accent-coral)]">
                      {s.title}
                    </div>
                    <p className="mt-1 line-clamp-2 text-[12px] leading-relaxed text-[var(--ink-muted)]">
                      {extractLeadSentence(s.summary)}
                    </p>
                  </button>
                </li>
              ))}
            </ul>
          </div>
        </aside>
      </section>

      {/* ================================================================
          TIER 2+: Unified Dynamic Height-Balanced Lower Front Page
         ================================================================ */}
      {remainingStories.length > 0 && (
        <div className="space-y-7 border-t-2 border-[var(--rule-ink)] pt-7">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <span className="font-mono-num text-[11px] font-medium tracking-[0.12em] uppercase text-[var(--ink-muted)]">
              头版重点报道 · KEY DISPATCHES
            </span>
            <button
              type="button"
              onClick={() => onTurnSection('A2', 'next')}
              className="inline-flex items-center gap-1 text-[12.5px] font-medium text-[var(--accent-coral)] hover:underline"
            >
              <span>阅读 A2 金融与财经全版</span>
              <ArrowRight className="h-3.5 w-3.5" />
            </button>
          </div>

          <BalancedBroadsheetSection
            plan={balancedLower}
            aboveFoldTop={false}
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
        </div>
      )}
    </div>
  );
}
