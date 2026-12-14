import { useEffect, useState } from 'react';
import { Archive, Bookmark, RefreshCw, Search } from 'lucide-react';
import type { IssueData, IssueMeta } from '../types/news';
import { formatCoverageWindow, formatMastheadDate } from '../utils/edition';
import { IssueCalendar, MobileIssueCalendar } from './IssueCalendar';

interface BriefingMastheadProps {
  issue: IssueData;
  issues: IssueMeta[];
  activeView: 'paper' | 'archive';
  readCount: number;
  displayStoryCount?: number;
  compact?: boolean;
  savedCount: number;
  onSelectIssue: (id: string) => void;
  onOpenArchive: () => void;
  onOpenSaved: () => void;
  onBackToPaper: () => void;
  onOpenSearch: () => void;
  onRefresh: () => void;
}

export function BriefingMasthead({
  issue,
  issues,
  activeView,
  readCount,
  displayStoryCount,
  compact = false,
  savedCount,
  onSelectIssue,
  onOpenArchive,
  onOpenSaved,
  onBackToPaper,
  onOpenSearch,
  onRefresh,
}: BriefingMastheadProps) {
  const [scrolled, setScrolled] = useState(false);
  const [scrollProgress, setScrollProgress] = useState(0);

  useEffect(() => {
    const onScroll = () => {
      const y = window.scrollY;
      setScrolled(y > 240);
      const docHeight = document.documentElement.scrollHeight - window.innerHeight;
      const ratio = docHeight > 0 ? Math.min(1, Math.max(0, y / docHeight)) : 0;
      setScrollProgress(ratio);
    };
    onScroll();
    window.addEventListener('scroll', onScroll, { passive: true });
    return () => window.removeEventListener('scroll', onScroll);
  }, []);

  const totalCount = displayStoryCount ?? issue.storyCount;
  const readPct = totalCount > 0 ? Math.round((readCount / totalCount) * 100) : 0;

  return (
    <>
      {/* Desktop Sticky Shrink Running Header (Daily Briefing only, respects left S icon) */}
      <div
        aria-hidden={!scrolled}
        className={`sticky-masthead fixed inset-x-0 top-0 z-40 hidden border-b border-[var(--rule-hairline)] bg-[var(--paper-canvas)]/95 shadow-xs backdrop-blur-sm md:block ${
          scrolled ? 'translate-y-0 opacity-100' : '-translate-y-full opacity-0 pointer-events-none'
        }`}
      >
        <div className="mx-auto flex h-12 max-w-[1260px] items-center justify-between gap-4 px-6 pl-16 xl:pl-6">
          <div className="flex items-center gap-4">
            <button
              type="button"
              tabIndex={scrolled ? 0 : -1}
              onClick={() => {
                onBackToPaper();
                window.scrollTo({ top: 0, behavior: 'smooth' });
              }}
              className="font-serif-headline text-[1.125rem] font-semibold tracking-tight text-[var(--ink-primary)]"
            >
              晨间简报
            </button>
            <span className="font-ui text-xs text-[var(--ink-muted)]">{issue.issueNumber} · {issue.date}</span>
          </div>

          <div className="font-ui flex items-center gap-3 text-[12px]">
            <span className="text-[var(--ink-muted)]">
              已读 <strong className="font-semibold text-[var(--ink-primary)]">{readCount}</strong>/
              {totalCount}
            </span>
            <button
              type="button"
              tabIndex={scrolled ? 0 : -1}
              onClick={onOpenSearch}
              className="inline-flex items-center gap-1.5 rounded-[4px] border border-[var(--rule-hairline)] bg-[var(--paper-soft)] px-2.5 py-1 text-[12px] text-[var(--ink-muted)] transition-colors hover:border-[var(--accent-coral)] hover:text-[var(--ink-primary)]"
            >
              <Search className="h-3.5 w-3.5" />
              <span>检索</span>
              <kbd className="ml-0.5 text-[10.5px] text-[var(--ink-soft)]">/</kbd>
            </button>
          </div>
        </div>

        {/* Continuous terracotta reading progress hairline */}
        <div className="h-[2px] w-full bg-[var(--rule-hairline-soft)]">
          <div
            className="h-full w-full origin-left bg-[var(--accent-coral)]"
            style={{ transform: `scaleX(${scrollProgress})` }}
          />
        </div>
      </div>

      {/* Main Classic Warm-Paper Broadsheet Masthead */}
      <header className="px-4 pt-3.5 sm:px-8 sm:pt-5 lg:px-11 lg:pt-7">
        {/* Top Meta Strip (Issue Number / Schedule / Tools) */}
        <div className="wb-top-safe-left font-ui flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b border-[var(--rule-hairline)] pb-3 text-[12px] text-[var(--ink-muted)]">
          <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
            <span className="font-semibold tracking-[0.04em] text-[var(--ink-primary)]">
              {issue.issueNumber}
            </span>
            <span className="text-[var(--rule-strong)]" aria-hidden="true">
              |
            </span>
            {compact ? (
              <button type="button" onClick={onBackToPaper} className="hover:text-[var(--accent-coral-deep)]">
                晨间简报 · {issue.date}
              </button>
            ) : <span>每日北京时间 10:00 首轮采集</span>}
            {issue.revisedAt && (
              <span className="font-semibold text-[var(--accent-coral-deep)]">
                {issue.revisedAt.slice(11, 16)} 增订
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-1.5 sm:gap-2.5">
            {/* Reading Progress Indicator */}
            <div
              className="inline-flex items-center gap-1.5 border border-[var(--rule-hairline)] bg-[var(--paper-soft)] px-2 py-1 text-[11.5px]"
              title={`今日已读 ${readCount} / ${totalCount} 条（${readPct}%）`}
            >
              <span className="text-[var(--ink-muted)]">已读</span>
              <span className="font-semibold text-[var(--ink-primary)]">
                {readCount}/{totalCount}
              </span>
              <span className="hidden h-1.5 w-11 overflow-hidden bg-[var(--paper-strong)] sm:inline-block">
                <span
                  className="block h-full origin-left bg-[var(--accent-coral)] transition-transform duration-300"
                  style={{
                    transform: `scaleX(${totalCount ? readCount / totalCount : 0})`,
                  }}
                />
              </span>
            </div>

            <button
              type="button"
              onClick={onOpenSearch}
              className="inline-flex items-center gap-1.5 rounded-[4px] border border-[var(--rule-hairline)] bg-[var(--paper-canvas)] px-2.5 py-1 text-[12px] text-[var(--ink-strong)] transition-colors hover:border-[var(--accent-coral)] hover:text-[var(--accent-coral-deep)]"
            >
              <Search className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">检索</span>
              <kbd className="hidden rounded border border-[var(--rule-hairline)] px-1 text-[10px] text-[var(--ink-soft)] md:inline">
                /
              </kbd>
            </button>

            <button
              type="button"
              onClick={onOpenSaved}
              className="inline-flex items-center gap-1 rounded-[4px] border border-[var(--rule-hairline)] px-2.5 py-1 text-[12px] text-[var(--ink-strong)] transition-colors hover:border-[var(--rule-strong)]"
            >
              <Bookmark className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">收藏</span>
              {savedCount > 0 && (
                <span className="text-[11px] font-semibold text-[var(--accent-coral-deep)]">
                  {savedCount}
                </span>
              )}
            </button>

            <button
              type="button"
              onClick={activeView === 'archive' ? onBackToPaper : onOpenArchive}
              aria-pressed={activeView === 'archive'}
              className={`inline-flex items-center gap-1 rounded-[4px] border px-2.5 py-1 text-[12px] transition-colors ${
                activeView === 'archive'
                  ? 'border-[var(--ink-primary)] bg-[var(--paper-card)] font-semibold text-[var(--ink-primary)]'
                  : 'border-[var(--rule-hairline)] text-[var(--ink-strong)] hover:border-[var(--rule-strong)]'
              }`}
            >
              <Archive className="h-3.5 w-3.5" />
              <span>往期</span>
            </button>

            <button
              type="button"
              onClick={onRefresh}
              title="检查最新一期和出刊后进展"
              aria-label="刷新最新一期"
              className="inline-flex items-center gap-1 rounded-[4px] border border-[var(--rule-hairline)] px-2 py-1 text-[12px] text-[var(--ink-strong)] transition-colors hover:border-[var(--accent-coral)] hover:text-[var(--accent-coral-deep)]"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">刷新</span>
            </button>
          </div>
        </div>

        {!compact && <>
        {/* Classic 3-Column Broadsheet Nameplate: Left Ear | Centered Songti Title | Top-Right Month Calendar Ear */}
        <div className="grid grid-cols-1 items-center gap-4 py-3 sm:py-6 md:grid-cols-[216px_minmax(0,1fr)_224px] lg:grid-cols-[232px_minmax(0,1fr)_238px]">
          {/* Left Ear Box */}
          <div className="hidden h-full flex-col justify-between border border-[var(--rule-hairline)] bg-[var(--paper-soft)]/70 px-3.5 py-3 text-[12px] leading-snug md:flex">
            <div>
              <div className="font-ui text-[10px] font-semibold tracking-[0.14em] uppercase text-[var(--accent-coral-deep)]">
                本期要目
              </div>
              <div className="font-serif-headline mt-1.5 text-[14px] font-semibold text-[var(--ink-primary)]">
                金融财经 · 人工智能 · 国际时政
              </div>
              <p className="font-ui mt-1 text-[11.5px] leading-relaxed text-[var(--ink-muted)]">
                {issue.events.find(story => story.frontPageRank === 1)?.title ?? issue.events[0]?.title}
              </p>
            </div>
            <div className="font-ui mt-3 border-t border-[var(--rule-hairline)] pt-2 text-[11px] text-[var(--ink-muted)]">
              本期收录{' '}
              <strong className="font-semibold text-[var(--ink-primary)]">
                {totalCount}
              </strong>{' '}
              条要闻 · ← / → 翻阅刊期
            </div>
          </div>

          {/* Center Classic Songti Nameplate */}
          <div className="text-center">
            <div className="font-display hidden sm:block text-[11px] tracking-[0.28em] uppercase text-[var(--ink-muted)]">
              THE MORNING BRIEFING · GLOBAL EDITION
            </div>
            <h1 className="font-serif-headline sm:mt-1.5 text-[2.1rem] font-medium leading-[1.08] tracking-[0.12em] text-[var(--ink-primary)] sm:text-[3.3rem] lg:text-[3.85rem]">
              <button
                type="button"
                onClick={onBackToPaper}
                className="cursor-pointer transition-colors hover:text-[var(--accent-coral-deep)]"
              >
                晨间简报
              </button>
            </h1>
            <div className="mt-1 sm:mt-2.5 flex flex-wrap items-center justify-center gap-x-3 gap-y-1 text-[13px] text-[var(--ink-strong)]">
              <span className="font-medium">{formatMastheadDate(issue.date)}</span>
              {issue.preview && (
                <span className="font-ui border border-[var(--accent-coral)] px-1.5 py-0.5 text-[10.5px] font-medium text-[var(--accent-coral-deep)]">
                  试刊预览
                </span>
              )}
            </div>
          </div>

          {/* Right Ear Box: Compact Top-Right Selectable-Month Issue Calendar */}
          <div className="hidden border border-[var(--rule-hairline)] bg-[var(--paper-soft)]/70 px-3 py-2.5 md:block">
            <IssueCalendar
              issues={issues}
              currentIssueId={issue.id}
              currentDate={issue.date}
              onSelectIssue={onSelectIssue}
            />
          </div>
        </div>

        {/* Mobile Collapsible Calendar */}
        <div className="pb-3 md:hidden">
          <MobileIssueCalendar
            issues={issues}
            currentIssueId={issue.id}
            currentDate={issue.date}
            onSelectIssue={onSelectIssue}
          />
        </div>

        {/* Coverage Dateline Bar sandwiched between Classic Broadsheet Double Rules */}
        <div className="rule-double-heavy" />
        <div className="font-ui flex flex-wrap items-center justify-between gap-2 py-2 text-[11.5px] text-[var(--ink-muted)]">
          <span>{formatCoverageWindow(issue.since, issue.cutoff)}</span>
          <span className="hidden sm:inline text-[var(--ink-soft)]">
            {issue.issueNumber}
          </span>
        </div>
        <div className="rule-double-light" />
        </>}
      </header>
    </>
  );
}
