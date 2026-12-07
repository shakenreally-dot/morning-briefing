import { useRef, type MouseEvent, type ReactNode } from 'react';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import type { IssueMeta } from '../types/news';
import { editionHref } from '../utils/reading';

interface PageTurnerProps {
  previousEdition?: IssueMeta;
  nextEdition?: IssueMeta;
  onTurnEdition: (edition: IssueMeta, direction: 'next' | 'prev') => void;
  children: ReactNode;
}

export function PageTurner({ previousEdition, nextEdition, onTurnEdition, children }: PageTurnerProps) {
  const touchStart = useRef<{ x: number; y: number } | null>(null);

  function handleTouchStart(event: React.TouchEvent) {
    const target = event.target as HTMLElement | null;
    if (event.touches.length !== 1 || target?.closest('table, .overflow-x-auto, select, input, a, button')) {
      touchStart.current = null;
      return;
    }
    touchStart.current = { x: event.touches[0].clientX, y: event.touches[0].clientY };
  }

  function handleTouchEnd(event: React.TouchEvent) {
    const origin = touchStart.current;
    touchStart.current = null;
    if (!origin || event.changedTouches.length !== 1) return;
    const dx = event.changedTouches[0].clientX - origin.x;
    const dy = event.changedTouches[0].clientY - origin.y;
    if (Math.abs(dx) < 82 || Math.abs(dx) < Math.abs(dy) * 1.65) return;
    if (dx < 0 && nextEdition) onTurnEdition(nextEdition, 'next');
    if (dx > 0 && previousEdition) onTurnEdition(previousEdition, 'prev');
  }

  function follow(event: MouseEvent<HTMLAnchorElement>, edition: IssueMeta, direction: 'prev' | 'next') {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    onTurnEdition(edition, direction);
  }

  return (
    <div className="turn-stage" onTouchStart={handleTouchStart} onTouchEnd={handleTouchEnd}
      onTouchCancel={() => { touchStart.current = null; }}>
      <div className="turn-sheet px-4 py-6 sm:px-8 sm:py-8 lg:px-11 lg:py-9">
        {children}
        {(previousEdition || nextEdition) && (
          <nav aria-label="切换日报刊期" className="mt-8 grid grid-cols-2 gap-4 border-t-2 border-[var(--rule-ink)] pt-5">
            {previousEdition && (
              <a href={editionHref(previousEdition.id)} onClick={(event) => follow(event, previousEdition, 'prev')}
                className="page-curl-btn page-curl-btn--prev col-start-1 flex items-center gap-2 p-3 sm:p-4">
                <ChevronLeft size={18} aria-hidden="true" className="shrink-0 text-[var(--accent-coral)]" />
                <span className="font-ui text-[12px]">上一期 · {previousEdition.date}</span>
              </a>
            )}
            {nextEdition && (
              <a href={editionHref(nextEdition.id)} onClick={(event) => follow(event, nextEdition, 'next')}
                className="page-curl-btn page-curl-btn--next col-start-2 flex items-center justify-end gap-2 p-3 sm:p-4">
                <span className="font-ui text-right text-[12px]">下一期 · {nextEdition.date}</span>
                <ChevronRight size={18} aria-hidden="true" className="shrink-0 text-[var(--accent-coral)]" />
              </a>
            )}
          </nav>
        )}
      </div>
    </div>
  );
}
