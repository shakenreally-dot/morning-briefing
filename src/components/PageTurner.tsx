import { useRef, type ReactNode } from 'react';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import type { BriefingSection } from '../types/news';
import { getAdjacentBriefingSection } from '../utils/edition';

interface PageTurnerProps {
  activeSection: BriefingSection;
  showPageCorners: boolean;
  sheetRef: React.RefObject<HTMLDivElement | null>;
  onTurnSection: (target: BriefingSection, direction: 'next' | 'prev') => void;
  children: ReactNode;
}

/**
 * Wraps ONLY the lower section paper sheet of the Daily Briefing.
 * Supports center-crease 3D flip (triggered by parent via sheetRef), horizontal touch swipe,
 * and curled paper-corner prev/next controls without forcing scroll back to page top.
 */
export function PageTurner({
  activeSection,
  showPageCorners,
  sheetRef,
  onTurnSection,
  children,
}: PageTurnerProps) {
  const touchStart = useRef<{ x: number; y: number } | null>(null);
  const prevSec = getAdjacentBriefingSection(activeSection, -1);
  const nextSec = getAdjacentBriefingSection(activeSection, 1);

  const handleTouchStart = (e: React.TouchEvent) => {
    if (!showPageCorners || e.touches.length !== 1) return;
    // Do not hijack horizontal touch scrolling inside wide data tables or SVG maps
    const target = e.target as HTMLElement | null;
    if (target?.closest('table, .overflow-x-auto, select, input')) return;
    touchStart.current = { x: e.touches[0].clientX, y: e.touches[0].clientY };
  };

  const handleTouchEnd = (e: React.TouchEvent) => {
    if (!showPageCorners || !touchStart.current || e.changedTouches.length !== 1) return;
    const dx = e.changedTouches[0].clientX - touchStart.current.x;
    const dy = e.changedTouches[0].clientY - touchStart.current.y;
    touchStart.current = null;

    if (Math.abs(dx) < 68 || Math.abs(dx) < Math.abs(dy) * 1.65) return;
    if (dx < 0 && nextSec) {
      onTurnSection(nextSec.key, 'next');
    } else if (dx > 0 && prevSec) {
      onTurnSection(prevSec.key, 'prev');
    }
  };

  return (
    <div
      className="turn-stage"
      onTouchStart={handleTouchStart}
      onTouchEnd={handleTouchEnd}
    >
      {/* Active Lower Section Paper Sheet — ONLY this surface participates in 3D center-crease flip */}
      <div
        ref={sheetRef}
        role="tabpanel"
        id={`briefing-panel-${activeSection}`}
        aria-labelledby={`briefing-tab-${activeSection}`}
        className="turn-sheet px-4 py-6 sm:px-8 sm:py-8 lg:px-11 lg:py-9"
      >
        {children}

        {/* Bottom Tactile Curled Page Corner Turn Controls */}
        {showPageCorners && (
          <nav
            aria-label="栏目纸页翻页控制"
            className="mt-10 grid grid-cols-1 gap-4 border-t-2 border-[var(--rule-ink)] pt-6 sm:grid-cols-2"
          >
            <button
              type="button"
              disabled={!prevSec}
              onClick={() => prevSec && onTurnSection(prevSec.key, 'prev')}
              className="page-curl-btn page-curl-btn--prev flex items-center justify-between gap-3 px-5 py-3.5 text-left"
            >
              <ChevronLeft className="h-5 w-5 shrink-0 text-[var(--accent-coral)]" />
              <div className="min-w-0 flex-1">
                <div className="font-ui text-[11px] tracking-[0.06em] uppercase text-[var(--ink-soft)]">
                  {prevSec ? `翻回上一栏 · ${prevSec.code}` : '已是首栏'}
                </div>
                <div className="font-serif-headline mt-0.5 truncate text-[1.05rem] font-semibold text-[var(--ink-primary)]">
                  {prevSec ? prevSec.name : '金融与财经'}
                </div>
              </div>
              <kbd className="font-ui hidden rounded border border-[var(--rule-hairline)] px-1.5 py-0.5 text-[11px] text-[var(--ink-soft)] md:inline">
                ←
              </kbd>
            </button>

            <button
              type="button"
              disabled={!nextSec}
              onClick={() => nextSec && onTurnSection(nextSec.key, 'next')}
              className="page-curl-btn page-curl-btn--next flex items-center justify-between gap-3 px-5 py-3.5 text-right"
            >
              <kbd className="font-ui hidden rounded border border-[var(--rule-hairline)] px-1.5 py-0.5 text-[11px] text-[var(--ink-soft)] md:inline">
                →
              </kbd>
              <div className="min-w-0 flex-1">
                <div className="font-ui text-[11px] tracking-[0.06em] uppercase text-[var(--ink-soft)]">
                  {nextSec ? `翻至下一栏 · ${nextSec.code}` : '已是末栏'}
                </div>
                <div className="font-serif-headline mt-0.5 truncate text-[1.05rem] font-semibold text-[var(--ink-primary)]">
                  {nextSec ? nextSec.name : '本期阅毕'}
                </div>
              </div>
              <ChevronRight className="h-5 w-5 shrink-0 text-[var(--accent-coral)]" />
            </button>
          </nav>
        )}
      </div>
    </div>
  );
}
