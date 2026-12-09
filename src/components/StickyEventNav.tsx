import { useCallback, useEffect, useRef, useState } from 'react';

export type EventSectionKey = 'body' | 'overview' | 'developments' | 'heat';

export interface StickyEventNavItem {
  key: EventSectionKey;
  label: string;
  sectionId: string;
  headingId: string;
}

interface StickyEventNavProps {
  items: StickyEventNavItem[];
  className?: string;
}

export function StickyEventNav({ items, className = '' }: StickyEventNavProps) {
  const [activeKey, setActiveKey] = useState<EventSectionKey>(items[0]?.key ?? 'body');
  const [stuck, setStuck] = useState(false);
  const [topbarHeight, setTopbarHeight] = useState(0);
  const sentinelRef = useRef<HTMLDivElement | null>(null);
  const barRef = useRef<HTMLDivElement | null>(null);
  const navRef = useRef<HTMLElement | null>(null);
  const clickLockActiveRef = useRef(false);
  const lockSettleTimerRef = useRef<number | undefined>(undefined);
  const lockMaxTimerRef = useRef<number | undefined>(undefined);
  const evaluateRef = useRef<() => void>(() => {});

  const shouldRender = items.length >= 2;

  const clearClickLock = useCallback(() => {
    clickLockActiveRef.current = false;
    if (lockSettleTimerRef.current !== undefined) {
      window.clearTimeout(lockSettleTimerRef.current);
      lockSettleTimerRef.current = undefined;
    }
    if (lockMaxTimerRef.current !== undefined) {
      window.clearTimeout(lockMaxTimerRef.current);
      lockMaxTimerRef.current = undefined;
    }
  }, []);

  const getStickyBarHeight = useCallback(() => {
    if (barRef.current) {
      return Math.ceil(barRef.current.getBoundingClientRect().height);
    }
    if (navRef.current) {
      return Math.ceil(navRef.current.getBoundingClientRect().height) + 17;
    }
    return 60;
  }, []);

  // Keep activeKey valid when items change
  useEffect(() => {
    if (!shouldRender) return;
    if (!items.some((item) => item.key === activeKey)) {
      setActiveKey(items[0].key);
    }
  }, [activeKey, items, shouldRender]);

  // Measure sticky topbar height (only when topbar is actually sticky, i.e. desktop > 960px)
  // and actual sticky bar container height (including vertical padding & border)
  useEffect(() => {
    if (!shouldRender) return;
    const updateMetrics = () => {
      const topbar = document.querySelector<HTMLElement>('.wb-detail-topbar');
      let topH = 0;
      if (topbar) {
        const pos = window.getComputedStyle(topbar).position;
        if (pos === 'sticky' || pos === 'fixed') {
          topH = Math.ceil(topbar.getBoundingClientRect().height);
        }
      }
      setTopbarHeight(topH);
      const barH = getStickyBarHeight();
      const root = document.documentElement;
      root.style.setProperty('--event-topbar-h', `${topH}px`);
      root.style.setProperty('--event-sticky-offset', `${topH + barH}px`);
    };

    updateMetrics();
    window.addEventListener('resize', updateMetrics, { passive: true });
    let observer: ResizeObserver | undefined;
    if (typeof ResizeObserver !== 'undefined') {
      observer = new ResizeObserver(updateMetrics);
      const topbar = document.querySelector<HTMLElement>('.wb-detail-topbar');
      if (topbar) observer.observe(topbar);
      if (barRef.current) observer.observe(barRef.current);
      if (navRef.current) observer.observe(navRef.current);
    }
    return () => {
      window.removeEventListener('resize', updateMetrics);
      observer?.disconnect();
    };
  }, [getStickyBarHeight, shouldRender]);

  // Track stuck state & bidirectional scrollspy with bottom fallback for short last sections
  useEffect(() => {
    if (!shouldRender) return;
    let rafId = 0;

    const updateStuck = () => {
      const sentinel = sentinelRef.current;
      if (sentinel) {
        const sentinelTop = sentinel.getBoundingClientRect().top;
        setStuck(sentinelTop <= topbarHeight + 1);
      }
    };

    const evaluate = () => {
      rafId = 0;
      updateStuck();

      if (clickLockActiveRef.current) return;

      // Match CSS scroll-margin-top: calc(var(--event-sticky-offset) + 12px) with 8px landing tolerance
      const barH = getStickyBarHeight();
      const threshold = topbarHeight + barH + 12 + 8;

      const docEl = document.documentElement;
      const scrollBottom = window.innerHeight + window.scrollY;
      const nearBottom = docEl.scrollHeight > window.innerHeight + 32 && scrollBottom >= docEl.scrollHeight - 24;

      if (nearBottom) {
        const lastItem = items[items.length - 1];
        if (lastItem && document.getElementById(lastItem.sectionId)) {
          setActiveKey(lastItem.key);
          return;
        }
      }

      let current: EventSectionKey = items[0]?.key ?? 'body';
      for (const item of items) {
        const el = document.getElementById(item.sectionId);
        if (!el) continue;
        const rect = el.getBoundingClientRect();
        if (rect.top <= threshold) {
          current = item.key;
        }
      }
      setActiveKey(current);
    };

    evaluateRef.current = evaluate;

    const schedule = () => {
      if (rafId) return;
      rafId = window.requestAnimationFrame(evaluate);
    };

    const releaseLockAndSync = () => {
      clearClickLock();
      schedule();
    };

    const onScroll = () => {
      if (clickLockActiveRef.current) {
        updateStuck();
        if (lockSettleTimerRef.current !== undefined) {
          window.clearTimeout(lockSettleTimerRef.current);
        }
        lockSettleTimerRef.current = window.setTimeout(releaseLockAndSync, 140);
        return;
      }
      schedule();
    };

    const onScrollEnd = () => {
      if (clickLockActiveRef.current) {
        releaseLockAndSync();
        return;
      }
      schedule();
    };

    const onUserInterrupt = () => {
      if (!clickLockActiveRef.current) return;
      releaseLockAndSync();
    };

    const onKeyDown = (e: KeyboardEvent) => {
      if (!clickLockActiveRef.current) return;
      if (
        e.key === 'ArrowUp' ||
        e.key === 'ArrowDown' ||
        e.key === 'PageUp' ||
        e.key === 'PageDown' ||
        e.key === 'Home' ||
        e.key === 'End' ||
        e.key === ' '
      ) {
        releaseLockAndSync();
      }
    };

    evaluate();
    window.addEventListener('scroll', onScroll, { passive: true });
    window.addEventListener('scrollend', onScrollEnd, { passive: true });
    window.addEventListener('resize', schedule, { passive: true });
    window.addEventListener('wheel', onUserInterrupt, { passive: true });
    window.addEventListener('touchstart', onUserInterrupt, { passive: true });
    window.addEventListener('keydown', onKeyDown);
    return () => {
      if (rafId) window.cancelAnimationFrame(rafId);
      clearClickLock();
      window.removeEventListener('scroll', onScroll);
      window.removeEventListener('scrollend', onScrollEnd);
      window.removeEventListener('resize', schedule);
      window.removeEventListener('wheel', onUserInterrupt);
      window.removeEventListener('touchstart', onUserInterrupt);
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [clearClickLock, getStickyBarHeight, items, shouldRender, topbarHeight]);

  const handleJump = useCallback((item: StickyEventNavItem) => {
    clearClickLock();
    setActiveKey(item.key);
    const reducedMotion =
      typeof window !== 'undefined' &&
      window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;

    if (!reducedMotion) {
      clickLockActiveRef.current = true;
      const finishLock = () => {
        clearClickLock();
        window.requestAnimationFrame(() => evaluateRef.current());
      };
      lockSettleTimerRef.current = window.setTimeout(finishLock, 180);
      lockMaxTimerRef.current = window.setTimeout(finishLock, 900);
    }

    const section = document.getElementById(item.sectionId);
    const heading = document.getElementById(item.headingId) ?? section;

    if (section) {
      section.scrollIntoView({
        behavior: reducedMotion ? 'auto' : 'smooth',
        block: 'start',
      });
    }
    if (heading) {
      heading.focus({ preventScroll: true });
    }
    if (reducedMotion) {
      window.requestAnimationFrame(() => evaluateRef.current());
    }
  }, [clearClickLock]);

  if (!shouldRender) return null;

  return (
    <>
      <div ref={sentinelRef} className="wb-event-nav-sentinel" aria-hidden="true" />
      <div
        ref={barRef}
        className={`wb-event-sticky-bar${stuck ? ' is-stuck' : ''}${className ? ` ${className}` : ''}`}
        style={{ top: `${topbarHeight}px` }}
      >
        <nav ref={navRef} className="wb-event-anchor-nav" aria-label="事件内容导航">
          {items.map((item) => {
            const isCurrent = activeKey === item.key;
            return (
              <button
                key={item.key}
                type="button"
                className={`wb-event-anchor-btn${isCurrent ? ' is-active' : ''}`}
                aria-current={isCurrent ? 'location' : undefined}
                onClick={() => handleJump(item)}
              >
                <span>{item.label}</span>
              </button>
            );
          })}
        </nav>
      </div>
    </>
  );
}
