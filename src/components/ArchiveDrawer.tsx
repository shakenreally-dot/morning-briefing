import { ArrowLeft, ArrowUpRight, Bookmark, Calendar, CheckCircle2, AlertCircle } from 'lucide-react';
import type { IssueData, IssueMeta, SectionCode, Story } from '../types/news';
import { formatMastheadDate } from '../utils/edition';
import { StoryArticle } from './StoryArticle';

interface SavedViewProps {
  stories: Story[];
  readIds: Set<string>;
  savedIds: Set<string>;
  skippedIds: Set<string>;
  onBackToPaper: () => void;
  onToggleRead: (story: Story) => void;
  onToggleSave: (story: Story) => void;
  onToggleSkip: (story: Story) => void;
  onMarkRead: (story: Story) => void;
}

export function SavedView({
  stories,
  readIds,
  savedIds,
  skippedIds,
  onBackToPaper,
  onToggleRead,
  onToggleSave,
  onToggleSkip,
  onMarkRead,
}: SavedViewProps) {
  return (
    <div>
      <div className="mb-7 flex flex-wrap items-center justify-between gap-4 border-b-2 border-[var(--rule-ink)] pb-4">
        <div>
          <div className="font-mono-num text-[11px] tracking-[0.14em] uppercase text-[var(--accent-coral)]">
            CLIPPINGS · PERSONAL ARCHIVE
          </div>
          <h2 className="font-serif-headline mt-1 text-[1.9rem] font-medium text-[var(--ink-primary)]">
            我的剪报收藏（{stories.length}）
          </h2>
        </div>
        <button
          type="button"
          onClick={onBackToPaper}
          className="inline-flex items-center gap-1.5 border border-[var(--rule-hairline)] bg-[var(--paper-soft)] px-3.5 py-2 text-[13px] text-[var(--ink-strong)] hover:border-[var(--accent-coral)] hover:text-[var(--accent-coral)]"
        >
          <ArrowLeft className="h-4 w-4" />
          <span>返回今日大报</span>
        </button>
      </div>

      {stories.length === 0 ? (
        <div className="border border-[var(--rule-hairline)] bg-[var(--paper-soft)]/70 p-12 text-center">
          <Bookmark className="mx-auto h-6 w-6 text-[var(--ink-soft)]" />
          <p className="mt-3 font-serif-headline text-[1.1rem] text-[var(--ink-strong)]">
            还没有剪报收藏
          </p>
          <p className="mt-1 text-[13.5px] text-[var(--ink-muted)]">
            阅读任意稿件时点击「收藏」或按键盘 S 键，即可保存在本地浏览器中随时回看。
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-8 md:grid-cols-2 md:gap-x-10">
          {stories.map((story) => (
            <div key={story.id} className="border-b border-[var(--rule-hairline)] pb-6">
              <StoryArticle
                story={story}
                variant="standard"
                aboveFold
                isRead={readIds.has(story.id)}
                isSaved={savedIds.has(story.id)}
                isSkipped={skippedIds.has(story.id)}
                onToggleRead={onToggleRead}
                onToggleSave={onToggleSave}
                onToggleSkip={onToggleSkip}
                onMarkRead={onMarkRead}
              />
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

interface ArchiveViewProps {
  issues: IssueMeta[];
  currentIssueId: string;
  onSelectIssue: (id: string) => void;
  onBackToPaper: () => void;
}

export function ArchiveView({
  issues,
  currentIssueId,
  onSelectIssue,
  onBackToPaper,
}: ArchiveViewProps) {
  return (
    <div>
      <div className="mb-7 flex flex-wrap items-center justify-between gap-4 border-b-2 border-[var(--rule-ink)] pb-4">
        <div>
          <div className="font-mono-num text-[11px] tracking-[0.14em] uppercase text-[var(--accent-coral)]">
            BACK ISSUES · EDITION ARCHIVE
          </div>
          <h2 className="font-serif-headline mt-1 text-[1.9rem] font-medium text-[var(--ink-primary)]">
            往期报刊存档
          </h2>
        </div>
        <button
          type="button"
          onClick={onBackToPaper}
          className="inline-flex items-center gap-1.5 border border-[var(--rule-hairline)] bg-[var(--paper-soft)] px-3.5 py-2 text-[13px] text-[var(--ink-strong)] hover:border-[var(--accent-coral)] hover:text-[var(--accent-coral)]"
        >
          <ArrowLeft className="h-4 w-4" />
          <span>返回当期阅读</span>
        </button>
      </div>

      <div className="divide-y divide-[var(--rule-hairline)] border-y border-[var(--rule-hairline)]">
        {issues.map((item) => {
          const isCurrent = item.id === currentIssueId;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => onSelectIssue(item.id)}
              className="group flex w-full flex-wrap items-center justify-between gap-4 py-4 text-left transition-colors hover:bg-[var(--paper-soft)]/70 sm:px-3"
            >
              <div className="flex items-center gap-3.5">
                <Calendar className="h-4 w-4 text-[var(--accent-coral)]" />
                <div>
                  <div className="font-serif-headline text-[1.15rem] font-medium text-[var(--ink-primary)] group-hover:text-[var(--accent-coral)]">
                    {formatMastheadDate(item.date)}
                  </div>
                  <div className="font-mono-num mt-0.5 text-[12px] text-[var(--ink-muted)]">
                    {item.issueNumber} · 收录 {item.storyCount} 条核验要闻
                  </div>
                </div>
              </div>
              <div className="flex items-center gap-2">
                {item.preview && (
                  <span className="border border-[var(--accent-coral)] px-2 py-0.5 font-mono-num text-[11px] text-[var(--accent-coral)]">
                    试刊
                  </span>
                )}
                {isCurrent && (
                  <span className="bg-[var(--ink-primary)] px-2 py-0.5 font-mono-num text-[11px] text-[var(--on-dark)]">
                    当前阅读
                  </span>
                )}
              </div>
            </button>
          );
        })}
      </div>

      <p className="mt-5 text-[13px] text-[var(--ink-muted)]">
        已接入每日北京时间 09:45 自动采编与多期归档管线，往期大报将按日期倒序留存于此，支持跨期翻阅。
      </p>
    </div>
  );
}

interface ColophonFooterProps {
  issue: IssueData;
  onJumpSection: (section: SectionCode) => void;
}

/**
 * Classic Broadsheet Colophon + Claude Dark Surface Closure (#181715)
 * Delivers Claude's warm cream-to-dark rhythm at the page close.
 */
export function ColophonFooter({ issue, onJumpSection }: ColophonFooterProps) {
  const healthy = issue.sources.filter((s) => s.status === '正常').length;
  const warned = issue.sources.length - healthy;

  return (
    <footer className="mt-4 bg-[var(--paper-dark)] text-[var(--on-dark-soft)]">
      {/* Collapsible Source Status Audit inside dark colophon */}
      <div className="border-b border-white/10 px-4 py-5 sm:px-8 lg:px-11">
        <details className="group">
          <summary className="flex cursor-pointer list-none items-center justify-between gap-4 text-[13px] text-[var(--on-dark)]">
            <div className="flex flex-wrap items-center gap-3">
              <span className="font-mono-num text-[11px] tracking-[0.14em] uppercase text-[var(--accent-coral)]">
                SOURCE AUDIT
              </span>
              <span className="font-medium">本期信源采编状态明细</span>
              <span className="font-mono-num text-[12px] text-[var(--on-dark-soft)]">
                {healthy} 个正常 · {warned} 个提示（点击展开）
              </span>
            </div>
            <span className="font-mono-num text-[11px] text-[var(--on-dark-soft)] group-open:hidden">
              展开 +
            </span>
            <span className="hidden font-mono-num text-[11px] text-[var(--on-dark-soft)] group-open:inline">
              收起 −
            </span>
          </summary>

          <div className="mt-4 grid grid-cols-1 gap-x-8 gap-y-2 border-t border-white/10 pt-4 sm:grid-cols-2 lg:grid-cols-3">
            {issue.sources.map((src) => {
              const ok = src.status === '正常';
              return (
                <div
                  key={src.id}
                  className="flex items-center justify-between gap-2 border-b border-white/10 py-1.5 text-[12px]"
                >
                  <a
                    href={src.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex min-w-0 items-center gap-1 truncate text-[var(--on-dark)] hover:text-[var(--accent-coral)]"
                  >
                    <span className="truncate">
                      {src.name} · {src.section}
                    </span>
                    <ArrowUpRight className="h-3 w-3 shrink-0 opacity-60" />
                  </a>
                  <span
                    className={`inline-flex shrink-0 items-center gap-1 font-mono-num text-[11px] ${
                      ok ? 'text-[var(--accent-teal)]' : 'text-[var(--accent-amber)]'
                    }`}
                  >
                    {ok ? (
                      <CheckCircle2 className="h-3 w-3" />
                    ) : (
                      <AlertCircle className="h-3 w-3" />
                    )}
                    <span>
                      {ok
                        ? src.count > 0
                          ? `${src.count} 条`
                          : '无更新'
                        : `${src.status}${src.reason ? ` ${src.reason}` : ''}`}
                    </span>
                  </span>
                </div>
              );
            })}
          </div>
        </details>
      </div>

      {/* Bottom Broadsheet Colophon */}
      <div className="flex flex-col justify-between gap-4 px-4 py-7 sm:flex-row sm:items-end sm:px-8 lg:px-11">
        <div>
          <div className="font-serif-headline text-[1.35rem] font-medium tracking-[0.08em] text-[var(--on-dark)]">
            晨间简报
          </div>
          <p className="mt-1 text-[12.5px] leading-relaxed text-[var(--on-dark-soft)]">
            个人现代暖纸大报 · 金融财经与人工智能优先编排 · 每条稿件附单条最高权威溯源。
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-x-5 gap-y-2 font-mono-num text-[11.5px]">
          {(['A1', 'A2', 'A3', 'B1', 'C1'] as SectionCode[]).map((sec) => (
            <button
              key={sec}
              type="button"
              onClick={() => onJumpSection(sec)}
              className="text-[var(--on-dark-soft)] transition-colors hover:text-[var(--accent-coral)]"
            >
              {sec}
            </button>
          ))}
          <span className="text-white/20">|</span>
          <span>快捷键：←/→ 翻版 · J/K 切条 · T 时间线 · S 收藏 · / 检索</span>
        </div>
      </div>
    </footer>
  );
}
