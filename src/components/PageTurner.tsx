import { useRef, type ReactNode } from 'react';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import type { SectionCode } from '../types/news';
import { getAdjacentSection } from '../utils/edition';

interface PageTurnerProps {
  activeSection: SectionCode;
  showPageCorners: boolean;
  sheetRef: React.RefObject<HTMLDivElement | null>;
  onTurnSection: (target: SectionCode, direction: 'next' | 'prev') => void;
  children: ReactNode;
}

export function PageTurner({
  activeSection,
  showPageCorners,
  sheetRef,
  onTurnSection,
  children,
}: PageTurnerProps) {
  const touchStart = useRef<{ x: number; y: number } | null>(null);
  const prevSec = getAdjacentSection(activeSection, -1);
  const nextSec = getAdjacentSection(activeSection, 1);

  const handleTouchStart = (e: React.TouchEvent) => {
    if (!showPageCorners || e.touches.length !== 1) return;
    touchStart.current = { x: e.touches[0].clientX, y: e.touches[0].clientY };
  };

  const handleTouchEnd = (e: React.TouchEvent) => {
    if (!showPageCorners || !touchStart.current || e.changedTouches.length !== 1) return;
    const dx = e.changedTouches[0].clientX - touchStart.current.x;
    const dy = e.changedTouches[0].clientY - touchStart.current.y;
    touchStart.current = null;

    if (Math.abs(dx) < 72 || Math.abs(dx) < Math.abs(dy) * 1.6) return;
    if (dx < 0 && nextSec) {
      onTurnSection(nextSec.code, 'next');
    } else if (dx > 0 && prevSec) {
      onTurnSection(prevSec.code, 'prev');
    }
  };

  return (
    <div
      className="turn-stage"
      onTouchStart={handleTouchStart}
      onTouchEnd={handleTouchEnd}
    >
      {/* Active Broadsheet Sheet */}
      <div ref={sheetRef} className="turn-sheet px-4 py-6 sm:px-8 sm:py-8 lg:px-11 lg:py-9">
        {children}

        {/* Bottom Tactile Curled Page Corner Turn Controls */}
        {showPageCorners && (
          <nav
            aria-label="版面翻页控制"
            className="mt-12 grid grid-cols-1 gap-4 border-t-2 border-[var(--rule-ink)] pt-6 sm:grid-cols-2"
          >
            <button
              type="button"
              disabled={!prevSec}
              onClick={() => prevSec && onTurnSection(prevSec.code, 'prev')}
              className="page-curl-btn page-curl-btn--prev flex items-center justify-between gap-3 px-5 py-4 text-left"
            >
              <ChevronLeft className="h-5 w-5 shrink-0 text-[var(--accent-coral)]" />
              <div className="min-w-0 flex-1">
                <div className="font-mono-num text-[11.5px] tracking-[0.06em] uppercase text-[var(--ink-soft)]">
                  {prevSec ? `翻回上一版 · ${prevSec.code}` : '已是首版'}
                </div>
                <div className="font-serif-headline mt-0.5 truncate text-[1.0625rem] font-semibold text-[var(--ink-primary)]">
                  {prevSec ? prevSec.name : 'A1 头版要闻'}
                </div>
              </div>
              <kbd className="font-mono-num hidden rounded border border-[var(--rule-hairline)] px-1.5 py-0.5 text-[11px] text-[var(--ink-soft)] md:inline">
                ←
              </kbd>
            </button>

            <button
              type="button"
              disabled={!nextSec}
              onClick={() => nextSec && onTurnSection(nextSec.code, 'next')}
              className="page-curl-btn page-curl-btn--next flex items-center justify-between gap-3 px-5 py-4 text-right"
            >
              <kbd className="font-mono-num hidden rounded border border-[var(--rule-hairline)] px-1.5 py-0.5 text-[11px] text-[var(--ink-soft)] md:inline">
                →
              </kbd>
              <div className="min-w-0 flex-1">
                <div className="font-mono-num text-[11.5px] tracking-[0.06em] uppercase text-[var(--ink-soft)]">
                  {nextSec ? `翻至下一版 · ${nextSec.code}` : '已是末版'}
                </div>
                <div className="font-serif-headline mt-0.5 truncate text-[1.0625rem] font-semibold text-[var(--ink-primary)]">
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
