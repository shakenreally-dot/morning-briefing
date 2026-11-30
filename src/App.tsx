import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { Keyboard, X } from 'lucide-react';
import type { ArenaSnapshot, IssueData, IssueMeta, MarketSnapshot, SectionCode, Story } from './types/news';
import { SECTIONS, getAdjacentSection, getSectionStories } from './utils/edition';
import {
  captureSheetSnapshot,
  prefersReducedMotion,
  runCenterCreaseBookFlip,
} from './utils/motion';
import { Masthead } from './components/Masthead';
import { SectionTabs } from './components/SectionTabs';
import { PageTurner } from './components/PageTurner';
import { FrontPage } from './components/FrontPage';
import { SectionSheet } from './components/SectionSheet';
import { SearchModal } from './components/SearchModal';
import { ArchiveView, ColophonFooter, SavedView } from './components/ArchiveDrawer';

const STORAGE_READ = 'morning-broadsheet-read-v1';
const STORAGE_SAVED = 'morning-broadsheet-saved-v1';
const STORAGE_SKIPPED = 'morning-broadsheet-skipped-v1';

function loadSet(key: string): Set<string> {
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return new Set();
    const arr = JSON.parse(raw);
    return Array.isArray(arr)
      ? new Set(arr.filter((v): v is string => typeof v === 'string'))
      : new Set();
  } catch {
    return new Set();
  }
}

function persistSet(key: string, values: Set<string>): void {
  try {
    localStorage.setItem(key, JSON.stringify([...values]));
  } catch {
    // ignore quota errors
  }
}

/**
 * Scroll directly to the section tabs & first row of the section (aligned cleanly under
 * the 48px desktop sticky masthead), instead of jumping back to the full page masthead.
 */
function scrollToSectionFirstRow(): void {
  const anchor = document.getElementById('section-tabs-anchor');
  if (!anchor) return;
  const stickyOffset = window.innerWidth >= 768 ? 48 : 0;
  const targetY = Math.max(
    0,
    Math.round(anchor.getBoundingClientRect().top + window.scrollY - stickyOffset),
  );
  window.scrollTo({ top: targetY, behavior: 'auto' });
}

export function App() {
  const [issues, setIssues] = useState<IssueMeta[]>([]);
  const [issue, setIssue] = useState<IssueData | null>(null);
  const [marketData, setMarketData] = useState<MarketSnapshot | null>(null);
  const [arenaData, setArenaData] = useState<ArenaSnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [activeView, setActiveView] = useState<'paper' | 'saved' | 'archive'>('paper');
  const [activeSection, setActiveSection] = useState<SectionCode>('A1');
  const [searchOpen, setSearchOpen] = useState(false);
  const [shortcutOpen, setShortcutOpen] = useState(false);

  const [readIds, setReadIds] = useState<Set<string>>(() => loadSet(STORAGE_READ));
  const [savedIds, setSavedIds] = useState<Set<string>>(() => loadSet(STORAGE_SAVED));
  const [skippedIds, setSkippedIds] = useState<Set<string>>(() => loadSet(STORAGE_SKIPPED));

  const [focusedStoryId, setFocusedStoryId] = useState<string | null>(null);
  const [forceTimelineMap, setForceTimelineMap] = useState<Record<string, boolean>>({});
  const [toast, setToast] = useState<string | null>(null);

  const sheetRef = useRef<HTMLDivElement>(null);
  const isTurningRef = useRef(false);
  const toastTimerRef = useRef<number | null>(null);

  const showToast = useCallback((msg: string) => {
    setToast(msg);
    if (toastTimerRef.current) window.clearTimeout(toastTimerRef.current);
    toastTimerRef.current = window.setTimeout(() => setToast(null), 1800);
  }, []);

  const loadIssueById = useCallback(async (id: string) => {
    const bust = Date.now();
    const res = await fetch(`./data/issues/${encodeURIComponent(id)}.json?v=${bust}`, {
      cache: 'no-store',
    });
    if (!res.ok) throw new Error('无法读取本期报刊数据');
    const data: IssueData = await res.json();
    setIssue(data);
  }, []);

  const refreshEdition = useCallback(
    async (manual = false) => {
      try {
        const bust = Date.now();
        const [issuesRes, marketRes, arenaRes] = await Promise.all([
          fetch(`./data/issues.json?v=${bust}`, { cache: 'no-store' }),
          fetch(`./data/market.json?v=${bust}`, { cache: 'no-store' }).catch(() => null),
          fetch(`./data/arena.json?v=${bust}`, { cache: 'no-store' }).catch(() => null),
        ]);
        if (!issuesRes.ok) throw new Error('无法读取报刊目录索引');
        const list: IssueMeta[] = await issuesRes.json();
        const mkt: MarketSnapshot | null =
          marketRes && marketRes.ok ? await marketRes.json() : null;
        const arn: ArenaSnapshot | null =
          arenaRes && arenaRes.ok ? await arenaRes.json() : null;

        setIssues(list);
        if (mkt) setMarketData(mkt);
        if (arn) setArenaData(arn);

        const latest = list[0];
        if (latest) {
          const isNewer = !issue || latest.id !== issue.id || latest.cutoff !== issue.cutoff;
          if (isNewer) {
            await loadIssueById(latest.id);
            showToast(`已更新至 ${latest.date} ${latest.issueNumber}`);
          } else if (manual) {
            showToast(`当前已是最新一期（${latest.date}）`);
          }
        }
      } catch (err) {
        if (manual) showToast('检查更新失败，请稍后重试');
        else throw err;
      }
    },
    [issue, loadIssueById, showToast],
  );

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const bust = Date.now();
        const [issuesRes, marketRes, arenaRes] = await Promise.all([
          fetch(`./data/issues.json?v=${bust}`, { cache: 'no-store' }),
          fetch(`./data/market.json?v=${bust}`, { cache: 'no-store' }).catch(() => null),
          fetch(`./data/arena.json?v=${bust}`, { cache: 'no-store' }).catch(() => null),
        ]);
        if (!issuesRes.ok) throw new Error('无法读取报刊目录索引');
        const list: IssueMeta[] = await issuesRes.json();
        const mkt: MarketSnapshot | null =
          marketRes && marketRes.ok ? await marketRes.json() : null;
        const arn: ArenaSnapshot | null =
          arenaRes && arenaRes.ok ? await arenaRes.json() : null;
        if (!alive) return;
        setIssues(list);
        setMarketData(mkt);
        setArenaData(arn);
        if (list.length > 0) {
          await loadIssueById(list[0].id);
        }
      } catch (err) {
        if (alive) setError(err instanceof Error ? err.message : '加载报刊失败');
      } finally {
        if (alive) setLoading(false);
      }
    })();
    return () => {
      alive = false;
    };
  }, [loadIssueById]);

  // Auto-check for new cloud edition when user returns to iPhone Safari / home-screen PWA
  useEffect(() => {
    let lastChecked = Date.now();
    const onVisible = () => {
      if (document.visibilityState === 'visible' && Date.now() - lastChecked > 120_000) {
        lastChecked = Date.now();
        void refreshEdition(false);
      }
    };
    document.addEventListener('visibilitychange', onVisible);
    return () => document.removeEventListener('visibilitychange', onVisible);
  }, [refreshEdition]);

  const markRead = useCallback((story: Story) => {
    setReadIds((prev) => {
      if (prev.has(story.id)) return prev;
      const next = new Set(prev);
      next.add(story.id);
      persistSet(STORAGE_READ, next);
      return next;
    });
  }, []);

  const toggleRead = useCallback((story: Story) => {
    setReadIds((prev) => {
      const next = new Set(prev);
      if (next.has(story.id)) next.delete(story.id);
      else next.add(story.id);
      persistSet(STORAGE_READ, next);
      return next;
    });
  }, []);

  const toggleSave = useCallback(
    (story: Story) => {
      setSavedIds((prev) => {
        const next = new Set(prev);
        const adding = !next.has(story.id);
        if (adding) next.add(story.id);
        else next.delete(story.id);
        persistSet(STORAGE_SAVED, next);
        showToast(adding ? '已加入剪报收藏' : '已移出剪报收藏');
        return next;
      });
    },
    [showToast],
  );

  const toggleSkip = useCallback(
    (story: Story) => {
      setSkippedIds((prev) => {
        const next = new Set(prev);
        const adding = !next.has(story.id);
        if (adding) next.add(story.id);
        else next.delete(story.id);
        persistSet(STORAGE_SKIPPED, next);
        showToast(adding ? '已标记少看此类内容' : '已恢复此类内容权重');
        return next;
      });
    },
    [showToast],
  );

  /**
   * Seamless Center-Crease Book Flip:
   * 1. Snapshot the outgoing visible sheet immediately (zero lag)
   * 2. Commit incoming section synchronously via flushSync
   * 3. Align viewport directly to the section tabs + first row of the new section (never page top)
   * 4. Run single continuous 180deg center-crease book flip overlay with zero pause
   */
  const turnSection = useCallback(
    async (target: SectionCode, explicitDir?: 'next' | 'prev', scrollTargetId?: string) => {
      if (isTurningRef.current) return;

      const currentIdx = SECTIONS.findIndex((s) => s.code === activeSection);
      const nextIdx = SECTIONS.findIndex((s) => s.code === target);
      const direction: 'next' | 'prev' =
        explicitDir ?? (nextIdx >= currentIdx ? 'next' : 'prev');

      if (activeView === 'paper' && target === activeSection && !scrollTargetId) {
        return;
      }

      isTurningRef.current = true;
      const outgoingSnap = sheetRef.current ? captureSheetSnapshot(sheetRef.current) : null;

      flushSync(() => {
        setActiveView('paper');
        setActiveSection(target);
        setFocusedStoryId(scrollTargetId ?? null);
      });

      if (scrollTargetId) {
        const el = document.getElementById(`story-${scrollTargetId}`);
        if (el) {
          el.scrollIntoView({ block: 'center', behavior: 'auto' });
        } else {
          scrollToSectionFirstRow();
        }
      } else {
        scrollToSectionFirstRow();
      }

      if (outgoingSnap && sheetRef.current) {
        await runCenterCreaseBookFlip(outgoingSnap, sheetRef.current, direction);
      }

      isTurningRef.current = false;
    },
    [activeSection, activeView],
  );

  const handleSelectView = useCallback(
    async (view: 'paper' | 'saved' | 'archive') => {
      if (view === activeView || isTurningRef.current) return;
      isTurningRef.current = true;

      const direction: 'next' | 'prev' = view === 'paper' ? 'prev' : 'next';
      const outgoingSnap = sheetRef.current ? captureSheetSnapshot(sheetRef.current) : null;

      flushSync(() => {
        setActiveView(view);
        setFocusedStoryId(null);
      });

      scrollToSectionFirstRow();

      if (outgoingSnap && sheetRef.current) {
        await runCenterCreaseBookFlip(outgoingSnap, sheetRef.current, direction);
      }

      isTurningRef.current = false;
    },
    [activeView],
  );

  const handleSelectIssue = useCallback(
    async (id: string) => {
      if (isTurningRef.current) return;
      isTurningRef.current = true;

      const outgoingSnap = sheetRef.current ? captureSheetSnapshot(sheetRef.current) : null;
      await loadIssueById(id);

      flushSync(() => {
        setActiveView('paper');
        setActiveSection('A1');
      });

      scrollToSectionFirstRow();

      if (outgoingSnap && sheetRef.current) {
        await runCenterCreaseBookFlip(outgoingSnap, sheetRef.current, 'next');
      }

      isTurningRef.current = false;
    },
    [loadIssueById],
  );

  const visibleStories = useMemo(() => {
    if (!issue || activeView !== 'paper') return [];
    return getSectionStories(issue.events, activeSection);
  }, [issue, activeView, activeSection]);

  const savedStories = useMemo(() => {
    if (!issue) return [];
    return issue.events.filter((s) => savedIds.has(s.id));
  }, [issue, savedIds]);

  const readCountInIssue = useMemo(() => {
    if (!issue) return 0;
    return issue.events.filter((s) => readIds.has(s.id)).length;
  }, [issue, readIds]);

  // Global Keyboard Shortcuts: ←/→ turn section, J/K step stories, T timeline, S save, R read, / search
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const inEditable =
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.isContentEditable);
      if (inEditable) return;

      if (e.key === '/' && !e.metaKey && !e.ctrlKey) {
        e.preventDefault();
        setSearchOpen(true);
        return;
      }

      if (e.key === '?' && !e.metaKey && !e.ctrlKey) {
        e.preventDefault();
        setShortcutOpen((v) => !v);
        return;
      }

      if (searchOpen) return;

      if (activeView === 'paper' && (e.key === 'ArrowRight' || e.key === 'ArrowLeft')) {
        const delta = e.key === 'ArrowRight' ? 1 : -1;
        const adj = getAdjacentSection(activeSection, delta);
        if (adj) {
          e.preventDefault();
          void turnSection(adj.code, delta === 1 ? 'next' : 'prev');
        }
        return;
      }

      if (activeView === 'paper' && visibleStories.length > 0) {
        const keyLower = e.key.toLowerCase();

        if (keyLower === 'j' || keyLower === 'k') {
          e.preventDefault();
          const currentIdx = focusedStoryId
            ? visibleStories.findIndex((s) => s.id === focusedStoryId)
            : -1;
          const nextIdx =
            keyLower === 'j'
              ? Math.min(visibleStories.length - 1, currentIdx + 1)
              : Math.max(0, currentIdx <= 0 ? 0 : currentIdx - 1);
          const nextStory = visibleStories[nextIdx];
          if (nextStory) {
            setFocusedStoryId(nextStory.id);
            const el = document.getElementById(`story-${nextStory.id}`);
            el?.scrollIntoView({
              block: 'center',
              behavior: prefersReducedMotion() ? 'auto' : 'smooth',
            });
          }
          return;
        }

        const activeStory =
          visibleStories.find((s) => s.id === focusedStoryId) ?? visibleStories[0];
        if (!activeStory) return;

        if (keyLower === 't') {
          e.preventDefault();
          setForceTimelineMap((prev) => ({
            ...prev,
            [activeStory.id]: !prev[activeStory.id],
          }));
          markRead(activeStory);
          return;
        }

        if (keyLower === 's') {
          e.preventDefault();
          toggleSave(activeStory);
          return;
        }

        if (keyLower === 'r') {
          e.preventDefault();
          toggleRead(activeStory);
        }
      }
    };

    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [
    activeSection,
    activeView,
    focusedStoryId,
    markRead,
    searchOpen,
    toggleRead,
    toggleSave,
    turnSection,
    visibleStories,
  ]);

  if (loading) {
    return (
      <div className="flex min-h-screen items-center justify-center px-4">
        <div className="border border-[var(--rule-hairline)] bg-[var(--paper-canvas)] px-8 py-6 text-center">
          <div className="font-serif-headline text-[1.4rem] text-[var(--ink-primary)]">
            晨间简报
          </div>
          <p className="mt-2 font-mono-num text-[12px] text-[var(--ink-muted)]">
            正在展开今日暖纸版面…
          </p>
        </div>
      </div>
    );
  }

  if (error || !issue) {
    return (
      <div className="flex min-h-screen items-center justify-center px-4">
        <div className="max-w-md border border-[var(--rule-ink)] bg-[var(--paper-canvas)] p-7 text-center">
          <h1 className="font-serif-headline text-[1.4rem] text-[var(--ink-primary)]">
            晨间简报暂不可用
          </h1>
          <p className="mt-2 text-[14px] text-[var(--ink-muted)]">
            {error || '未找到可展示的期次数据，请先运行数据导出脚本。'}
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen py-0 sm:px-4 sm:py-5 lg:px-6 lg:py-7">
      {/* Main Broadsheet Paper Container */}
      <div className="paper-sheet mx-auto max-w-[1220px]">
        <Masthead
          issue={issue}
          activeSection={activeSection}
          activeView={activeView}
          readCount={readCountInIssue}
          savedCount={savedStories.length}
          onSelectSection={(sec) => void turnSection(sec)}
          onSelectView={(v) => void handleSelectView(v)}
          onOpenSearch={() => setSearchOpen(true)}
          onRefresh={() => void refreshEdition(true)}
        />

        <SectionTabs
          events={issue.events}
          activeSection={activeSection}
          activeView={activeView}
          readIds={readIds}
          onSelectSection={(sec) => void turnSection(sec)}
        />

        <main id="main">
          <PageTurner
            activeSection={activeSection}
            showPageCorners={activeView === 'paper'}
            sheetRef={sheetRef}
            onTurnSection={(target, dir) => void turnSection(target, dir)}
          >
            {activeView === 'paper' && activeSection === 'A1' && (
              <FrontPage
                allEvents={issue.events}
                readIds={readIds}
                savedIds={savedIds}
                skippedIds={skippedIds}
                focusedStoryId={focusedStoryId}
                forceTimelineMap={forceTimelineMap}
                onToggleRead={toggleRead}
                onToggleSave={toggleSave}
                onToggleSkip={toggleSkip}
                onMarkRead={markRead}
                onJumpToStory={(sec, id) => void turnSection(sec, undefined, id)}
                onTurnSection={(target, dir) => void turnSection(target, dir)}
              />
            )}

            {activeView === 'paper' && activeSection !== 'A1' && (
              <SectionSheet
                key={activeSection}
                section={activeSection}
                allEvents={issue.events}
                marketData={marketData}
                arenaData={arenaData}
                readIds={readIds}
                savedIds={savedIds}
                skippedIds={skippedIds}
                focusedStoryId={focusedStoryId}
                forceTimelineMap={forceTimelineMap}
                onToggleRead={toggleRead}
                onToggleSave={toggleSave}
                onToggleSkip={toggleSkip}
                onMarkRead={markRead}
              />
            )}

            {activeView === 'saved' && (
              <SavedView
                stories={savedStories}
                readIds={readIds}
                savedIds={savedIds}
                skippedIds={skippedIds}
                onBackToPaper={() => void handleSelectView('paper')}
                onToggleRead={toggleRead}
                onToggleSave={toggleSave}
                onToggleSkip={toggleSkip}
                onMarkRead={markRead}
              />
            )}

            {activeView === 'archive' && (
              <ArchiveView
                issues={issues}
                currentIssueId={issue.id}
                onSelectIssue={(id) => void handleSelectIssue(id)}
                onBackToPaper={() => void handleSelectView('paper')}
              />
            )}
          </PageTurner>
        </main>

        <ColophonFooter
          issue={issue}
          onJumpSection={(sec) => void turnSection(sec)}
        />
      </div>

      {/* Global Search Modal */}
      <SearchModal
        open={searchOpen}
        events={issue.events}
        onClose={() => setSearchOpen(false)}
        onSelectResult={(sec, id) => void turnSection(sec, undefined, id)}
      />

      {/* Restrained Desktop Keyboard Cheat-Sheet Button */}
      <div className="fixed bottom-4 right-4 z-20 hidden md:block">
        {shortcutOpen ? (
          <div className="w-64 border border-[var(--rule-ink)] bg-[var(--paper-canvas)] p-3.5 text-[12px] shadow-lg">
            <div className="mb-2 flex items-center justify-between border-b border-[var(--rule-hairline)] pb-1.5 font-semibold text-[var(--ink-primary)]">
              <span>键盘翻报快捷键</span>
              <button
                type="button"
                onClick={() => setShortcutOpen(false)}
                aria-label="关闭快捷键提示"
                className="text-[var(--ink-soft)] hover:text-[var(--ink-primary)]"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
            <ul className="space-y-1.5 font-mono-num text-[12px] text-[var(--ink-muted)]">
              <li className="flex justify-between">
                <span>翻上一版 / 下一版</span>
                <kbd className="text-[var(--ink-primary)]">← / →</kbd>
              </li>
              <li className="flex justify-between">
                <span>下一条 / 上一条稿件</span>
                <kbd className="text-[var(--ink-primary)]">J / K</kbd>
              </li>
              <li className="flex justify-between">
                <span>展开/收起事件时间线</span>
                <kbd className="text-[var(--ink-primary)]">T</kbd>
              </li>
              <li className="flex justify-between">
                <span>收藏当前聚焦稿件</span>
                <kbd className="text-[var(--ink-primary)]">S</kbd>
              </li>
              <li className="flex justify-between">
                <span>标记已读 / 未读</span>
                <kbd className="text-[var(--ink-primary)]">R</kbd>
              </li>
              <li className="flex justify-between">
                <span>站内全文检索</span>
                <kbd className="text-[var(--ink-primary)]">/</kbd>
              </li>
            </ul>
          </div>
        ) : (
          <button
            type="button"
            onClick={() => setShortcutOpen(true)}
            title="查看键盘翻报快捷键 (?)"
            className="inline-flex items-center gap-1.5 border border-[var(--rule-hairline)] bg-[var(--paper-canvas)]/95 px-2.5 py-1.5 font-mono-num text-[12px] text-[var(--ink-muted)] shadow-sm transition-colors hover:border-[var(--accent-coral)] hover:text-[var(--ink-primary)]"
          >
            <Keyboard className="h-3.5 w-3.5 text-[var(--accent-coral)]" />
            <span>快捷键 ?</span>
          </button>
        )}
      </div>

      {/* Minimal Toast Notification */}
      {toast && (
        <div
          role="status"
          aria-live="polite"
          className="fixed bottom-5 left-1/2 z-50 -translate-x-1/2 border border-[var(--rule-ink)] bg-[var(--paper-dark)] px-4 py-2 text-[13px] text-[var(--on-dark)] shadow-lg"
        >
          {toast}
        </div>
      )}
    </div>
  );
}
