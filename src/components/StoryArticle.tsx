import { useEffect, useRef, useState } from 'react';
import {
  ArrowUpRight,
  Bookmark,
  Check,
  ChevronDown,
  Clock,
  EyeOff,
} from 'lucide-react';
import type { Story } from '../types/news';
import { formatStoryTime } from '../utils/edition';
import {
  animateRuleDraw,
  animateStoryReveal,
  animateTimelineOpen,
  animateTogglePulse,
  prefersReducedMotion,
} from '../utils/motion';
import { DataGraphicCard } from './DataGraphicCard';
import { ImportanceBadge } from './ImportanceBadge';

interface StoryArticleProps {
  story: Story;
  variant?: 'hero' | 'feature' | 'standard' | 'compact';
  aboveFold?: boolean;
  revealDelay?: number;
  isRead: boolean;
  isSaved: boolean;
  isSkipped: boolean;
  isKeyboardFocused?: boolean;
  forceTimelineOpen?: boolean;
  defaultTimelineOpen?: boolean;
  preferGraphicOverPhoto?: boolean;
  horizontalMedia?: boolean;
  onToggleRead: (story: Story) => void;
  onToggleSave: (story: Story) => void;
  onToggleSkip: (story: Story) => void;
  onMarkRead: (story: Story) => void;
}

export function StoryArticle({
  story,
  variant = 'standard',
  aboveFold = false,
  revealDelay = 0,
  isRead,
  isSaved,
  isSkipped,
  isKeyboardFocused = false,
  forceTimelineOpen,
  defaultTimelineOpen = false,
  preferGraphicOverPhoto = false,
  horizontalMedia = false,
  onToggleRead,
  onToggleSave,
  onToggleSkip,
  onMarkRead,
}: StoryArticleProps) {
  const articleRef = useRef<HTMLElement>(null);
  const timelineRef = useRef<HTMLDivElement>(null);
  const saveBtnRef = useRef<HTMLButtonElement>(null);
  const readBtnRef = useRef<HTMLButtonElement>(null);
  const [timelineOpen, setTimelineOpen] = useState(defaultTimelineOpen);

  // Allow keyboard 'T' toggle from parent
  useEffect(() => {
    if (typeof forceTimelineOpen === 'boolean') {
      setTimelineOpen(forceTimelineOpen);
    }
  }, [forceTimelineOpen]);

  // Below-the-fold scroll reveal (OpenMotion: never delay above-the-fold content, never trap invisible)
  useEffect(() => {
    const node = articleRef.current;
    if (!node || aboveFold || prefersReducedMotion()) return;

    const rule = node.querySelector<HTMLElement>('.story-reveal-rule');
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            animateStoryReveal(node, revealDelay);
            if (rule) animateRuleDraw(rule, revealDelay + 50);
            observer.disconnect();
            break;
          }
        }
      },
      { threshold: 0.01, rootMargin: '80px 0px 40px 0px' },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [aboveFold, revealDelay]);

  // Animate timeline rail & nodes on open
  useEffect(() => {
    if (timelineOpen && timelineRef.current) {
      animateTimelineOpen(timelineRef.current);
    }
  }, [timelineOpen]);

  const paragraphs = story.summary
    .split(/\n\n+/)
    .map((p) => p.trim())
    .filter(Boolean);

  const headlineClass =
    variant === 'hero'
      ? 'font-serif-headline text-[1.85rem] sm:text-[2.25rem] lg:text-[2.55rem] font-medium leading-[1.2] text-[var(--ink-primary)]'
      : variant === 'feature'
        ? 'font-serif-headline text-[1.4rem] sm:text-[1.6rem] font-medium leading-[1.28] text-[var(--ink-primary)]'
        : variant === 'compact'
          ? 'font-serif-headline text-[1.15rem] font-medium leading-[1.35] text-[var(--ink-primary)]'
          : 'font-serif-headline text-[1.28rem] sm:text-[1.42rem] font-medium leading-[1.32] text-[var(--ink-primary)]';

  const showPhoto = Boolean(story.media) && !(preferGraphicOverPhoto && story.graphic);
  const showGraphic =
    Boolean(story.graphic) && (preferGraphicOverPhoto || !story.media || variant === 'hero');
  const useHorizontalSplit = horizontalMedia && showPhoto && Boolean(story.media);

  const photoFigure = showPhoto && story.media && (
    <figure className={useHorizontalSplit ? 'my-0' : 'my-4'}>
      <div
        className={`news-photo-frame ${
          useHorizontalSplit
            ? 'aspect-[16/10]'
            : variant === 'hero'
              ? 'aspect-[16/9]'
              : story.media.aspect === 'wide'
                ? 'aspect-[16/9]'
                : 'aspect-[3/2]'
        }`}
      >
        <img
          src={story.media.src}
          alt={story.media.caption}
          loading={aboveFold ? 'eager' : 'lazy'}
          className="news-photo-img"
        />
      </div>
      <figcaption className="mt-2 flex flex-wrap items-baseline justify-between gap-2 border-b border-[var(--rule-hairline-soft)] pb-1.5 text-[12px] leading-snug text-[var(--ink-muted)]">
        <span>{story.media.caption}</span>
        <span className="font-mono-num text-[11px] text-[var(--ink-soft)]">
          {story.media.credit}
        </span>
      </figcaption>
    </figure>
  );

  return (
    <article
      ref={articleRef}
      id={`story-${story.id}`}
      data-story-id={story.id}
      className={`group relative transition-opacity duration-200 ${
        isRead ? 'story-is-read' : ''
      } ${isSkipped ? 'opacity-50' : ''} ${isKeyboardFocused ? 'story-kb-focus' : ''}`}
    >
      <div className={useHorizontalSplit ? 'grid grid-cols-1 items-start gap-6 md:grid-cols-12' : ''}>
        {useHorizontalSplit && <div className="md:col-span-5">{photoFigure}</div>}
        <div className={useHorizontalSplit ? 'md:col-span-7' : ''}>
          {/* Top kicker row (eyebrow -> never blocks headline impact) */}
          <div className="mb-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-[12px]">
            <ImportanceBadge story={story} />
            {story.researchMeta ? (
              <>
                <span className="font-mono-num font-medium tracking-[0.04em] text-[var(--accent-coral)]">
                  {story.researchMeta.kind === 'cn_on_us'
                    ? '中资看美'
                    : story.researchMeta.kind === 'us_on_cn'
                      ? '美资看中'
                      : '国内晨报'}
                </span>
                <span className="text-[var(--rule-strong)]" aria-hidden="true">
                  ·
                </span>
                <span className="font-medium text-[var(--ink-strong)]">
                  {story.researchMeta.institution}
                </span>
                {story.researchMeta.stance && (
                  <span className="border border-[var(--rule-hairline)] bg-[var(--paper-soft)] px-1.5 py-0.2 text-[11px] text-[var(--ink-muted)]">
                    {story.researchMeta.stance}
                  </span>
                )}
              </>
            ) : (
              <>
                <span className="font-mono-num font-medium tracking-[0.06em] text-[var(--accent-coral)]">
                  {story.topic} · {story.region}
                </span>
                <span className="text-[var(--rule-strong)]" aria-hidden="true">
                  /
                </span>
                <span
                  className={
                    story.role === '社媒线索'
                      ? 'font-medium text-[var(--accent-amber)]'
                      : 'text-[var(--ink-muted)]'
                  }
                >
                  {story.role === '社媒线索' ? '待独立确认' : story.role}
                </span>
              </>
            )}
            <span className="text-[var(--rule-strong)]" aria-hidden="true">
              ·
            </span>
            <time
              dateTime={story.published}
              className="font-mono-num text-[11.5px] text-[var(--ink-soft)]"
            >
              {formatStoryTime(story.published, story.exact_time)}
            </time>
            {isRead && (
              <span className="ml-auto inline-flex items-center gap-1 font-mono-num text-[11px] text-[var(--ink-soft)]">
                <Check className="h-3 w-3 text-[var(--accent-coral)]" />
                已读
              </span>
            )}
          </div>

          {/* Headline — immediate focal center */}
          <h3 className={`story-headline ${headlineClass}`}>{story.title}</h3>

          {/* Editorial Media: localized real press photo (vertical flow) */}
          {!useHorizontalSplit && photoFigure}

          {/* Editorial Data Graphic / Key Stat Card */}
          {showGraphic && story.graphic && (
            <DataGraphicCard graphic={story.graphic} compact={variant === 'compact'} />
          )}

          {/* Story Body */}
          <div
            className={`mt-3 space-y-2.5 text-[15.5px] leading-[1.78] text-[var(--ink-body)] ${
              variant === 'hero' ? 'editorial-lead-copy text-[16px]' : ''
            }`}
          >
            {paragraphs.length > 0 ? (
              paragraphs.map((p, idx) => <p key={idx}>{p}</p>)
            ) : (
              <p className="text-[var(--ink-soft)]">摘要待核对，可查看权威原文。</p>
            )}
          </div>

          {/* Expandable Chronological Timeline */}
          {story.timeline.length > 0 && (
            <div className="mt-3.5">
              <button
                type="button"
                onClick={() => {
                  const next = !timelineOpen;
                  setTimelineOpen(next);
                  if (next && !isRead) onMarkRead(story);
                }}
                aria-expanded={timelineOpen}
                className="inline-flex items-center gap-1.5 py-1 text-[13px] font-medium text-[var(--ink-strong)] transition-colors hover:text-[var(--accent-coral)]"
              >
                <Clock className="h-3.5 w-3.5 text-[var(--accent-coral)]" />
                <span>事件背景 · 时间线（{story.timeline.length} 节点）</span>
                <ChevronDown
                  className={`h-3.5 w-3.5 text-[var(--ink-muted)] transition-transform duration-200 ${
                    timelineOpen ? 'rotate-180' : ''
                  }`}
                />
              </button>

              {timelineOpen && (
                <div
                  ref={timelineRef}
                  className="mt-2 border-l-2 border-[var(--rule-hairline)] bg-[var(--paper-soft)]/70 px-4 py-3"
                >
                  <ol className="timeline-rail space-y-2.5 pl-4">
                    <span className="timeline-rail-line" aria-hidden="true" />
                    {story.timeline.map((item, idx) => (
                      <li
                        key={`${item.date}-${idx}`}
                        className="timeline-node relative grid grid-cols-1 gap-0.5 text-[13.5px] leading-relaxed sm:grid-cols-[7.5rem_1fr] sm:gap-3"
                      >
                        <span
                          className="absolute -left-[14px] top-[7px] h-[7px] w-[7px] rounded-full border border-[var(--accent-coral)] bg-[var(--paper-canvas)]"
                          aria-hidden="true"
                        />
                        <span className="font-mono-num text-[12.5px] font-medium text-[var(--accent-coral)]">
                          {item.date}
                        </span>
                        <span className="text-[var(--ink-body)]">{item.text}</span>
                      </li>
                    ))}
                  </ol>
                </div>
              )}
            </div>
          )}

          {/* Editorial Footer Strip: Single Most Authoritative Source + Restrained Actions */}
          <footer className="mt-4 flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-t border-[var(--rule-hairline-soft)] pt-2.5 text-[12.5px]">
            <div className="flex min-w-0 items-center gap-2 text-[var(--ink-muted)]">
              <span className="shrink-0 font-mono-num text-[11px] tracking-[0.06em] uppercase text-[var(--ink-soft)]">
                权威出处
              </span>
              {story.authority.url ? (
                <a
                  href={story.authority.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  title={story.authority.keyword || story.authority.label}
                  onClick={() => {
                    if (!isRead) onMarkRead(story);
                  }}
                  className="inline-flex items-center gap-0.5 truncate font-medium text-[var(--accent-coral)] underline-offset-4 hover:text-[var(--accent-coral-active)] hover:underline"
                >
                  <span className="truncate">{story.authority.label}</span>
                  <ArrowUpRight className="h-3.5 w-3.5 shrink-0" />
                </a>
              ) : (
                <span>{story.authority.label}</span>
              )}
            </div>

            <div className="flex items-center gap-1.5">
              <button
                ref={readBtnRef}
                type="button"
                onClick={() => {
                  animateTogglePulse(readBtnRef.current);
                  onToggleRead(story);
                }}
                aria-pressed={isRead}
                className={`inline-flex items-center gap-1 rounded-[4px] border px-2 py-1 text-[11.5px] transition-colors ${
                  isRead
                    ? 'border-[var(--rule-strong)] bg-[var(--paper-card)] text-[var(--ink-primary)]'
                    : 'border-[var(--rule-hairline)] bg-transparent text-[var(--ink-muted)] hover:border-[var(--rule-strong)] hover:text-[var(--ink-primary)]'
                }`}
              >
                <Check className="h-3 w-3" />
                <span>{isRead ? '已读' : '标为已读'}</span>
              </button>

              <button
                ref={saveBtnRef}
                type="button"
                onClick={() => {
                  animateTogglePulse(saveBtnRef.current);
                  onToggleSave(story);
                }}
                aria-pressed={isSaved}
                className={`inline-flex items-center gap-1 rounded-[4px] border px-2 py-1 text-[11.5px] transition-colors ${
                  isSaved
                    ? 'border-[var(--accent-coral)] bg-[var(--accent-coral-tint)] text-[var(--accent-coral-active)]'
                    : 'border-[var(--rule-hairline)] bg-transparent text-[var(--ink-muted)] hover:border-[var(--accent-coral)] hover:text-[var(--accent-coral)]'
                }`}
              >
                <Bookmark className={`h-3 w-3 ${isSaved ? 'fill-current' : ''}`} />
                <span>{isSaved ? '已收藏' : '收藏'}</span>
              </button>

              <button
                type="button"
                onClick={() => onToggleSkip(story)}
                aria-pressed={isSkipped}
                title="减少此类推荐权重"
                className={`inline-flex items-center gap-1 rounded-[4px] border px-2 py-1 text-[11.5px] transition-colors ${
                  isSkipped
                    ? 'border-[var(--rule-strong)] bg-[var(--paper-card)] text-[var(--ink-muted)]'
                    : 'border-transparent text-[var(--ink-soft)] hover:border-[var(--rule-hairline)] hover:text-[var(--ink-muted)]'
                }`}
              >
                <EyeOff className="h-3 w-3" />
                <span className="hidden sm:inline">{isSkipped ? '已少看' : '少看'}</span>
              </button>
            </div>
          </footer>
        </div>
      </div>

      <div className="story-reveal-rule rule-hairline mt-5 opacity-0" aria-hidden="true" />
    </article>
  );
}
