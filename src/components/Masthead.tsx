import { useEffect, useState } from 'react';
import { Archive, Bookmark, RefreshCw, Search } from 'lucide-react';
import type { IssueData, SectionCode } from '../types/news';
import { SECTIONS, formatCoverageWindow, formatMastheadDate } from '../utils/edition';

interface MastheadProps {
  issue: IssueData;
  activeSection: SectionCode;
  activeView: 'paper' | 'saved' | 'archive';
  readCount: number;
  savedCount: number;
  onSelectSection: (section: SectionCode) => void;
  onSelectView: (view: 'paper' | 'saved' | 'archive') => void;
  onOpenSearch: () => void;
  onRefresh: () => void;
}

export function Masthead({
  issue,
  activeSection,
  activeView,
  readCount,
  savedCount,
  onSelectSection,
  onSelectView,
  onOpenSearch,
  onRefresh,
}: MastheadProps) {
  const [scrolled, setScrolled] = useState(false);
  const [scrollProgress, setScrollProgress] = useState(0);

  useEffect(() => {
    const onScroll = () => {
      const y = window.scrollY;
      setScrolled(y > 210);
      const docHeight = document.documentElement.scrollHeight - window.innerHeight;
      const ratio = docHeight > 0 ? Math.min(1, Math.max(0, y / docHeight)) : 0;
      setScrollProgress(ratio);
    };
    onScroll();
    window.addEventListener('scroll', onScroll, { passive: true });
    return () => window.removeEventListener('scroll', onScroll);
  }, []);

  const readPct = issue.storyCount > 0 ? Math.round((readCount / issue.storyCount) * 100) : 0;

  return (
    <>
      {/* Desktop Sticky Shrink Running Header (OpenMotion Sticky Shrink: desktop only, never covers mobile viewport) */}
      <div
        aria-hidden={!scrolled}
        className={`sticky-masthead fixed inset-x-0 top-0 z-40 hidden border-b border-[var(--rule-hairline)] bg-[var(--paper-canvas)]/95 shadow-xs backdrop-blur-sm md:block ${
          scrolled ? 'translate-y-0 opacity-100' : '-translate-y-full opacity-0 pointer-events-none'
        }`}
      >
        <div className="mx-auto flex h-12 max-w-[1220px] items-center justify-between gap-4 px-6">
          <div className="flex items-center gap-4">
            <button
              type="button"
              onClick={() => {
                onSelectView('paper');
                onSelectSection('A1');
                window.scrollTo({ top: 0, behavior: 'smooth' });
              }}
              className="font-serif-headline text-[1.125rem] font-medium tracking-tight text-[var(--ink-primary)]"
            >
              晨间简报
            </button>
            <span className="h-3.5 w-px bg-[var(--rule-hairline)]" aria-hidden="true" />
            <nav className="flex items-center gap-1" aria-label="快捷版面导航">
              {SECTIONS.map((sec) => {
                const active = activeView === 'paper' && activeSection === sec.code;
                return (
                  <button
                    key={sec.code}
                    type="button"
                    onClick={() => onSelectSection(sec.code)}
                    className={`rounded-[4px] px-2.5 py-1 text-[12.5px] transition-colors ${
                      active
                        ? 'bg-[var(--paper-card)] font-medium text-[var(--ink-primary)]'
                        : 'text-[var(--ink-muted)] hover:text-[var(--ink-primary)]'
                    }`}
                  >
                    <span className="font-mono-num mr-1 text-[11px] text-[var(--accent-coral)]">
                      {sec.code}
                    </span>
                    {sec.name}
                  </button>
                );
              })}
            </nav>
          </div>

          <div className="flex items-center gap-3 text-[12px]">
            <span className="font-mono-num text-[var(--ink-muted)]">
              已读 <strong className="font-medium text-[var(--ink-primary)]">{readCount}</strong>/
              {issue.storyCount}
            </span>
            <button
              type="button"
              onClick={onOpenSearch}
              className="inline-flex items-center gap-1.5 rounded-[4px] border border-[var(--rule-hairline)] bg-[var(--paper-soft)] px-2.5 py-1 text-[12px] text-[var(--ink-muted)] transition-colors hover:border-[var(--accent-coral)] hover:text-[var(--ink-primary)]"
            >
              <Search className="h-3.5 w-3.5" />
              <span>检索</span>
              <kbd className="font-mono-num ml-1 text-[10.5px] text-[var(--ink-soft)]">/</kbd>
            </button>
          </div>
        </div>

        {/* Continuous terracotta reading progress hairline (transform scaleX only) */}
        <div className="h-[2px] w-full bg-[var(--rule-hairline-soft)]">
          <div
            className="h-full w-full origin-left bg-[var(--accent-coral)]"
            style={{ transform: `scaleX(${scrollProgress})` }}
          />
        </div>
      </div>

      {/* Main Broadsheet Masthead */}
      <header className="px-4 pt-4 sm:px-8 sm:pt-6 lg:px-11 lg:pt-8">
        {/* Top Meta Strip (Dateline / Edition / Tools) */}
        <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b border-[var(--rule-hairline)] pb-3 text-[12px] text-[var(--ink-muted)]">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span className="font-mono-num font-medium tracking-[0.06em] text-[var(--ink-primary)]">
              {issue.issueNumber}
            </span>
            <span className="text-[var(--rule-strong)]" aria-hidden="true">
              |
            </span>
            <span>每日北京时间 10:00 定时出刊</span>
          </div>

          <div className="flex items-center gap-2 sm:gap-3">
            {/* Reading Progress Pill */}
            <div
              className="inline-flex items-center gap-2 border border-[var(--rule-hairline)] bg-[var(--paper-soft)] px-2.5 py-1 text-[11.5px]"
              title={`今日已读 ${readCount} / ${issue.storyCount} 条（${readPct}%）`}
            >
              <span className="text-[var(--ink-muted)]">今日已读</span>
              <span className="font-mono-num font-medium text-[var(--ink-primary)]">
                {readCount}/{issue.storyCount}
              </span>
              <span className="hidden h-1.5 w-12 overflow-hidden bg-[var(--paper-strong)] sm:inline-block">
                <span
                  className="block h-full origin-left bg-[var(--accent-coral)] transition-transform duration-300"
                  style={{ transform: `scaleX(${issue.storyCount ? readCount / issue.storyCount : 0})` }}
                />
              </span>
            </div>

            <button
              type="button"
              onClick={onOpenSearch}
              className="inline-flex items-center gap-1.5 rounded-[4px] border border-[var(--rule-hairline)] bg-[var(--paper-canvas)] px-2.5 py-1 text-[12px] text-[var(--ink-strong)] transition-colors hover:border-[var(--accent-coral)] hover:text-[var(--accent-coral)]"
            >
              <Search className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">站内检索</span>
              <kbd className="font-mono-num hidden rounded border border-[var(--rule-hairline)] px-1 text-[10px] text-[var(--ink-soft)] md:inline">
                /
              </kbd>
            </button>

            <button
              type="button"
              onClick={() => onSelectView(activeView === 'saved' ? 'paper' : 'saved')}
              aria-pressed={activeView === 'saved'}
              className={`inline-flex items-center gap-1 rounded-[4px] border px-2.5 py-1 text-[12px] transition-colors ${
                activeView === 'saved'
                  ? 'border-[var(--accent-coral)] bg-[var(--accent-coral-tint)] font-medium text-[var(--accent-coral-active)]'
                  : 'border-[var(--rule-hairline)] text-[var(--ink-strong)] hover:border-[var(--rule-strong)]'
              }`}
            >
              <Bookmark className={`h-3.5 w-3.5 ${activeView === 'saved' ? 'fill-current' : ''}`} />
              <span>收藏</span>
              {savedCount > 0 && (
                <span className="font-mono-num text-[11px] text-[var(--accent-coral)]">
                  {savedCount}
                </span>
              )}
            </button>

            <button
              type="button"
              onClick={() => onSelectView(activeView === 'archive' ? 'paper' : 'archive')}
              aria-pressed={activeView === 'archive'}
              className={`inline-flex items-center gap-1 rounded-[4px] border px-2.5 py-1 text-[12px] transition-colors ${
                activeView === 'archive'
                  ? 'border-[var(--ink-primary)] bg-[var(--paper-card)] font-medium text-[var(--ink-primary)]'
                  : 'border-[var(--rule-hairline)] text-[var(--ink-strong)] hover:border-[var(--rule-strong)]'
              }`}
            >
              <Archive className="h-3.5 w-3.5" />
              <span>往期</span>
            </button>

            <button
              type="button"
              onClick={onRefresh}
              title="检查并拉取线上最新一期"
              aria-label="刷新最新一期"
              className="inline-flex items-center gap-1 rounded-[4px] border border-[var(--rule-hairline)] px-2 py-1 text-[12px] text-[var(--ink-strong)] transition-colors hover:border-[var(--accent-coral)] hover:text-[var(--accent-coral)]"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">刷新</span>
            </button>
          </div>
        </div>

        {/* Classic Broadsheet Nameplate */}
        <div className="grid grid-cols-1 items-center gap-4 py-5 sm:py-7 md:grid-cols-[1fr_auto_1fr]">
          {/* Left ear box */}
          <div className="hidden border border-[var(--rule-hairline)] bg-[var(--paper-soft)]/70 px-3.5 py-2.5 text-[12px] leading-snug md:block">
            <div className="font-mono-num text-[10.5px] tracking-[0.12em] uppercase text-[var(--accent-coral)]">
              TODAY&apos;S FOCUS
            </div>
            <div className="mt-1 font-medium text-[var(--ink-strong)]">
              金融财经 · 人工智能优先编排
            </div>
            <div className="mt-0.5 text-[11.5px] text-[var(--ink-muted)]">
              权威一手公告与主权财报逐条核验
            </div>
          </div>

          {/* Center Newspaper Masthead Title */}
          <div className="text-center">
            <div className="font-display text-[11px] tracking-[0.3em] uppercase text-[var(--ink-muted)]">
              THE MORNING BRIEFING · GLOBAL EDITION
            </div>
            <h1 className="font-serif-headline mt-1 text-[2.45rem] font-medium leading-[1.08] tracking-[0.12em] text-[var(--ink-primary)] sm:text-[3.3rem] lg:text-[3.85rem]">
              晨间简报
            </h1>
            <div className="mt-2 flex flex-wrap items-center justify-center gap-x-3 gap-y-1 text-[13px] text-[var(--ink-strong)]">
              <span className="font-medium">{formatMastheadDate(issue.date)}</span>
              {issue.preview && (
                <span className="border border-[var(--accent-coral)] px-1.5 py-0.5 font-mono-num text-[10.5px] font-medium text-[var(--accent-coral)]">
                  试刊预览
                </span>
              )}
            </div>
          </div>

          {/* Right ear box */}
          <div className="hidden border border-[var(--rule-hairline)] bg-[var(--paper-soft)]/70 px-3.5 py-2.5 text-right text-[12px] leading-snug md:block">
            <div className="font-mono-num text-[10.5px] tracking-[0.12em] uppercase text-[var(--ink-muted)]">
              EDITION METADATA
            </div>
            <div className="mt-1 font-mono-num font-medium text-[var(--ink-strong)]">
              本期收录 {issue.storyCount} 条核验要闻
            </div>
            <div className="mt-0.5 text-[11.5px] text-[var(--ink-muted)]">
              五大版面 · 支持键盘 ← / → 翻页
            </div>
          </div>
        </div>

        {/* Coverage Dateline Bar sandwiched between Heavy Double Rules */}
        <div className="rule-double-heavy" />
        <div className="flex flex-wrap items-center justify-between gap-2 py-2 text-[12px] text-[var(--ink-muted)]">
          <span className="font-mono-num text-[11.5px]">
            {formatCoverageWindow(issue.since, issue.cutoff)}
          </span>
          <span className="font-mono-num text-[11.5px] text-[var(--ink-soft)]">
            A1 头版 · A2 金融财经 · A3 研报晨报 · B1 人工智能 · C1 国际时政
          </span>
        </div>
        <div className="rule-double-light" />
      </header>
    </>
  );
}
