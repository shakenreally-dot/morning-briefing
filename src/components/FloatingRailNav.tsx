import { useCallback, useEffect, useRef, useState, type FocusEvent, type MouseEvent } from 'react';
import { BarChart3, Bookmark, LayoutGrid, Newspaper, type LucideIcon } from 'lucide-react';
import { editionHref, homeHref, modelsHref, savedHref } from '../utils/reading';
import { BrandMark } from './BrandMark';

export type WorkbenchNavKey = 'featured' | 'briefing' | 'models' | 'saved';

interface FloatingRailNavProps {
  active: WorkbenchNavKey;
  savedCount: number;
  currentEditionId?: string;
  onSelect: (target: WorkbenchNavKey) => void;
}

const HIDE_DELAY_MS = 260;

export function FloatingRailNav({
  active,
  savedCount,
  currentEditionId,
  onSelect,
}: FloatingRailNavProps) {
  const [open, setOpen] = useState(false);
  const [pinnedByTouch, setPinnedByTouch] = useState(false);
  const hideTimerRef = useRef<number | null>(null);
  const panelRef = useRef<HTMLElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);

  const cancelHide = useCallback(() => {
    if (hideTimerRef.current !== null) {
      window.clearTimeout(hideTimerRef.current);
      hideTimerRef.current = null;
    }
  }, []);

  const scheduleHide = useCallback(() => {
    if (pinnedByTouch) return;
    cancelHide();
    hideTimerRef.current = window.setTimeout(() => {
      const activeEl = document.activeElement;
      if (panelRef.current?.contains(activeEl)) return;
      setOpen(false);
    }, HIDE_DELAY_MS);
  }, [cancelHide, pinnedByTouch]);

  const openFromHover = useCallback(() => {
    cancelHide();
    setOpen(true);
  }, [cancelHide]);

  const closeImmediately = useCallback(
    (restoreFocus = false) => {
      cancelHide();
      setOpen(false);
      setPinnedByTouch(false);
      if (restoreFocus) {
        requestAnimationFrame(() => triggerRef.current?.focus());
      }
    },
    [cancelHide],
  );

  useEffect(() => () => cancelHide(), [cancelHide]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        closeImmediately(true);
      }
    };
    window.addEventListener('keydown', onKeyDown, true);
    return () => window.removeEventListener('keydown', onKeyDown, true);
  }, [open, closeImmediately]);

  const handlePanelBlur = (event: FocusEvent<HTMLElement>) => {
    const next = event.relatedTarget as Node | null;
    if (next && (panelRef.current?.contains(next) || triggerRef.current?.contains(next))) {
      return;
    }
    if (next) {
      closeImmediately(false);
    } else if (!pinnedByTouch) {
      scheduleHide();
    }
  };

  const handleTriggerClick = () => {
    cancelHide();
    if (open) {
      closeImmediately(false);
    } else {
      setPinnedByTouch(true);
      setOpen(true);
      requestAnimationFrame(() => {
        const currentLink = panelRef.current?.querySelector<HTMLElement>('[aria-current="page"]');
        const firstLink = panelRef.current?.querySelector<HTMLElement>('a, button');
        (currentLink ?? firstLink)?.focus();
      });
    }
  };

  const handleItemClick = (event: MouseEvent<HTMLAnchorElement>, key: WorkbenchNavKey) => {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) {
      return;
    }
    event.preventDefault();
    onSelect(key);
    closeImmediately(false);
  };

  const navItems: Array<{ key: WorkbenchNavKey; label: string; icon: LucideIcon; href: string; count?: number }> = [
    { key: 'featured', label: '精选', icon: LayoutGrid, href: homeHref() },
    { key: 'briefing', label: '日报', icon: Newspaper, href: editionHref(currentEditionId) },
    { key: 'models', label: '模型榜', icon: BarChart3, href: modelsHref() },
    {
      key: 'saved',
      label: '收藏',
      icon: Bookmark,
      href: savedHref(),
      count: savedCount > 0 ? savedCount : undefined,
    },
  ];

  return (
    <>
      {/* Narrow outer left-edge hover sensor on desktop — zero overlap with article content */}
      <div
        className="wb-rail-edge-sensor"
        aria-hidden="true"
        onPointerEnter={(e) => {
          if (e.pointerType === 'mouse') openFromHover();
        }}
        onPointerLeave={(e) => {
          if (e.pointerType === 'mouse') scheduleHide();
        }}
      />

      {/* Resting S monogram trigger */}
      <button
        ref={triggerRef}
        type="button"
        className="wb-rail-trigger"
        data-hidden={open ? 'true' : 'false'}
        aria-label="打开 Shaken Workbench 导航"
        aria-expanded={open}
        aria-controls="workbench-floating-nav"
        onPointerEnter={(e) => {
          if (e.pointerType === 'mouse') openFromHover();
        }}
        onPointerLeave={(e) => {
          if (e.pointerType === 'mouse') scheduleHide();
        }}
        onClick={handleTriggerClick}
      >
        <BrandMark size={20} />
      </button>

      {/* Touch/click backdrop to dismiss outside */}
      {open && pinnedByTouch && (
        <div
          className="wb-rail-backdrop"
          aria-hidden="true"
          onClick={() => closeImmediately(false)}
        />
      )}

      {/* Floating overlay panel — fixed position, never pushes document flow */}
      <aside
        ref={panelRef}
        id="workbench-floating-nav"
        aria-label="Shaken Workbench 主导航"
        aria-hidden={!open}
        data-open={open ? 'true' : 'false'}
        className="wb-rail-panel"
        onPointerEnter={(e) => {
          if (e.pointerType === 'mouse') openFromHover();
        }}
        onPointerLeave={(e) => {
          if (e.pointerType === 'mouse') scheduleHide();
        }}
        onBlur={handlePanelBlur}
      >
        <div className="wb-rail-brand">
          <BrandMark size={22} className="shrink-0 text-[var(--ink-primary)]" />
          <span className="wb-rail-brand-title">Shaken Workbench</span>
        </div>

        <nav className="wb-rail-nav" aria-label="工作台视图切换">
          {navItems.map((item) => {
            const isCurrent = active === item.key;
            return (
              <a
                key={item.key}
                href={item.href}
                tabIndex={open ? 0 : -1}
                aria-current={isCurrent ? 'page' : undefined}
                onClick={(e) => handleItemClick(e, item.key)}
                className="wb-rail-item"
              >
                <item.icon size={18} strokeWidth={1.65} aria-hidden="true" />
                <span>{item.label}</span>
                {typeof item.count === 'number' && (
                  <span className="wb-rail-count">{item.count}</span>
                )}
              </a>
            );
          })}
        </nav>
      </aside>
    </>
  );
}
