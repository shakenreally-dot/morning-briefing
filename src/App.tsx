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
const EDITION_CHECK_MS = 120_000;

async function readEditionIndex(): Promise<IssueMeta[]> {
  const response = await fetch(`./data/issues.json?v=${Date.now()}`, { cache: 'no-store' });
  if (!response.ok) throw new Error('无法读取报刊目录索引');
  const list: IssueMeta[] = await response.json();
  if (!Array.isArray(list) || !list[0]?.id || !list[0]?.cutoff) {
    throw new Error('报刊目录索引为空或格式有误');
  }
  return list;
}

async function readEditionBody(id: string): Promise<IssueData> {
  const response = await fetch(`./data/issues/${encodeURIComponent(id)}.json?v=${Date.now()}`, {
    cache: 'no-store',
  });
  if (!response.ok) throw new Error('无法读取本期报刊数据');
  const data: IssueData = await response.json();
  if (data.id !== id || !Array.isArray(data.events) || data.events.length !== data.storyCount) {
    throw new Error('本期报刊数据不完整');
  }
  return data;
}

async function readBoard<T>(name: 'market' | 'arena'): Promise<T | null> {
  try {
    const response = await fetch(`./data/${name}.json?v=${Date.now()}`, { cache: 'no-store' });
    return response.ok ? await response.json() : null;
  } catch {
    return null;
  }
}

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
  const [newIssue, setNewIssue] = useState<IssueData | null>(null);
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
  const latestKnownIssue = useRef<IssueMeta | null>(null);
  const editionCheckRunning = useRef(false);
  const lastEditionCheck = useRef(Date.now());

  const showToast = useCallback((msg: string) => {
    setToast(msg);
    if (toastTimerRef.current) window.clearTimeout(toastTimerRef.current);
    toastTimerRef.current = window.setTimeout(() => setToast(null), 1800);
  }, []);

  const loadBoards = useCallback(async () => {
    const [market, arena] = await Promise.all([
      readBoard<MarketSnapshot>('market'),
      readBoard<ArenaSnapshot>('arena'),
    ]);
    if (market) setMarketData(market);
    if (arena) setArenaData(arena);
  }, []);

  const checkForEdition = useCallback(async (manual = false) => {
    if (editionCheckRunning.current) return;
    editionCheckRunning.current = true;
    lastEditionCheck.current = Date.now();
    try {
      const list = await readEditionIndex();
      const latest = list[0];
      const known = latestKnownIssue.current;
      if (known && (latest.date < known.date || (latest.date === known.date && latest.cutoff < known.cutoff))) {
        throw new Error('公开目录仍在更新');
      }

      if (latest.id !== known?.id || latest.cutoff !== known.cutoff) {
        const fresh = await readEditionBody(latest.id);
        if (fresh.cutoff !== latest.cutoff || fresh.storyCount !== latest.storyCount) {
          throw new Error('报刊目录与正文尚未同步');
        }
        latestKnownIssue.current = latest;
        setNewIssue(fresh);
      } else if (manual) {
        showToast(`最新一期为 ${latest.date} ${latest.issueNumber}`);
      }
      setIssues(list);
    } catch {
      if (manual) showToast('检查更新失败，请稍后重试');
    } finally {
      editionCheckRunning.current = false;
    }
  }, [showToast]);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const list = await readEditionIndex();
        const latest = list[0];
        const body = await readEditionBody(latest.id);
        if (!alive) return;
        latestKnownIssue.current = latest;
        setIssues(list);
        setIssue(body);
        void loadBoards();
      } catch (err) {
        if (alive) setError(err instanceof Error ? err.message : '加载报刊失败');
      } finally {
        if (alive) setLoading(false);
      }
    })();
    return () => {
      alive = false;
    };
  }, [loadBoards]);

  useEffect(() => {
    if (loading || error) return;
    const checkIfVisible = () => {
      if (document.visibilityState === 'visible' && navigator.onLine &&
          Date.now() - lastEditionCheck.current >= EDITION_CHECK_MS) {
        void checkForEdition();
      }
    };
    const timer = window.setInterval(checkIfVisible, EDITION_CHECK_MS);
    document.addEventListener('visibilitychange', checkIfVisible);
    window.addEventListener('online', checkIfVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', checkIfVisible);
      window.removeEventListener('online', checkIfVisible);
    };
  }, [checkForEdition, error, loading]);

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
    async (id: string, readyIssue?: IssueData) => {
      if (isTurningRef.current) return;
      isTurningRef.current = true;
      try {
        const selected = readyIssue ?? await readEditionBody(id);
        const outgoingSnap = sheetRef.current ? captureSheetSnapshot(sheetRef.current) : null;

        flushSync(() => {
          setIssue(selected);
          setActiveView('paper');
          setActiveSection('A1');
          setFocusedStoryId(null);
          setNewIssue((pending) =>
            pending?.id === selected.id && pending.cutoff === selected.cutoff ? null : pending);
        });

        scrollToSectionFirstRow();

        if (readyIssue) void loadBoards();
        if (outgoingSnap && sheetRef.current) {
          await runCenterCreaseBookFlip(outgoingSnap, sheetRef.current, 'next');
        }
      } catch {
        showToast('无法打开本期报刊，请稍后重试');
      } finally {
        isTurningRef.current = false;
      }
    },
    [loadBoards, showToast],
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
          onRefresh={() => void checkForEdition(true)}
        />

        {newIssue && (
          <aside className="flex flex-wrap items-center justify-between gap-2 border-y border-[var(--rule-hairline)] bg-[var(--paper-canvas)] px-4 py-2.5 text-sm text-[var(--ink-primary)]">
            <span role="status">新一期已发布 · {newIssue.date} {newIssue.issueNumber}</span>
            <button
              type="button"
              onClick={() => void handleSelectIssue(newIssue.id, newIssue)}
              className="border-b border-[var(--accent-coral)] font-semibold text-[var(--ink-primary)]"
            >
              阅读新一期
            </button>
          </aside>
        )}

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
