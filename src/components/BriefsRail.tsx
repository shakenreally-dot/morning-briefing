import { useEffect, useRef, useState } from 'react';
import { ArrowUpRight, Bookmark, Check, ChevronDown, Clock } from 'lucide-react';
import type { Story } from '../types/news';
import { extractLeadSentence, formatStoryTime } from '../utils/edition';
import { animateTimelineOpen, animateTogglePulse } from '../utils/motion';
import { ImportanceBadge } from './ImportanceBadge';

interface BriefsRailProps {
  title: string;
  subtitle: string;
  stories: Story[];
  readIds: Set<string>;
  savedIds: Set<string>;
  focusedStoryId: string | null;
  forceExpandStory?: { id: string; seq: number } | null;
  onToggleRead: (story: Story) => void;
  onToggleSave: (story: Story) => void;
  onMarkRead: (story: Story) => void;
}

export function BriefsRail({
  title,
  subtitle,
  stories,
  readIds,
  savedIds,
  focusedStoryId,
  forceExpandStory,
  onToggleRead,
  onToggleSave,
  onMarkRead,
}: BriefsRailProps) {
  const [expandedIds, setExpandedIds] = useState<Set<string>>(() => new Set());
  const timelineRefs = useRef<Record<string, HTMLDivElement | null>>({});

  useEffect(() => {
    if (!forceExpandStory) return;
    const target = stories.find((s) => s.id === forceExpandStory.id);
    if (!target) return;
    setExpandedIds((prev) => {
      if (prev.has(target.id)) return prev;
      const next = new Set(prev);
      next.add(target.id);
      return next;
    });
    if (!readIds.has(target.id)) onMarkRead(target);
    requestAnimationFrame(() => {
      const el = timelineRefs.current[target.id];
      if (el) animateTimelineOpen(el);
    });
  }, [forceExpandStory, onMarkRead, readIds, stories]);

  if (!stories.length) return null;

  const toggleExpand = (story: Story) => {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(story.id)) {
        next.delete(story.id);
      } else {
        next.add(story.id);
        if (!readIds.has(story.id)) onMarkRead(story);
        requestAnimationFrame(() => {
          const el = timelineRefs.current[story.id];
          if (el) animateTimelineOpen(el);
        });
      }
      return next;
    });
  };

  return (
    <section className="mt-10 border-t-2 border-[var(--rule-ink)] pt-6">
      <div className="mb-5 flex flex-wrap items-baseline justify-between gap-2 border-b border-[var(--rule-hairline)] pb-3">
        <div>
          <h3 className="font-serif-headline text-[1.25rem] font-medium text-[var(--ink-primary)]">
            {title}
          </h3>
          <p className="mt-0.5 text-[13px] text-[var(--ink-muted)]">{subtitle}</p>
        </div>
        <span className="font-mono-num text-[12px] text-[var(--ink-soft)]">
          共 {stories.length} 则简讯 · 点击展开全文与时间线
        </span>
      </div>

      <div className="grid grid-cols-1 gap-x-8 gap-y-0 md:grid-cols-2">
        {stories.map((story) => {
          const isOpen = expandedIds.has(story.id);
          const isRead = readIds.has(story.id);
          const isSaved = savedIds.has(story.id);
          const isFocused = focusedStoryId === story.id;

          return (
            <article
              key={story.id}
              id={`story-${story.id}`}
              data-story-id={story.id}
              className={`border-b border-[var(--rule-hairline)] py-4 ${
                isFocused ? 'story-kb-focus' : ''
              }`}
            >
              <button
                type="button"
                onClick={() => toggleExpand(story)}
                aria-expanded={isOpen}
                className="group block w-full text-left"
              >
                <div className="mb-1.5 flex items-center justify-between gap-2 text-[11.5px]">
                  <span className="inline-flex flex-wrap items-center gap-1.5 font-mono-num text-[var(--ink-muted)]">
                    <ImportanceBadge story={story} size="sm" />
                    <span className="text-[var(--accent-coral)]">{story.region}</span> ·{' '}
                    {formatStoryTime(story.published, story.exact_time)}
                  </span>
                  <span className="inline-flex items-center gap-1 text-[var(--ink-soft)]">
                    {isRead && <Check className="h-3 w-3 text-[var(--accent-coral)]" />}
                    <ChevronDown
                      className={`h-3.5 w-3.5 transition-transform duration-200 ${
                        isOpen ? 'rotate-180 text-[var(--accent-coral)]' : 'group-hover:text-[var(--ink-primary)]'
                      }`}
                    />
                  </span>
                </div>

                <h4
                  className={`font-serif-headline text-[1.0625rem] font-medium leading-snug transition-colors group-hover:text-[var(--accent-coral)] ${
                    isRead ? 'text-[var(--ink-muted)]' : 'text-[var(--ink-primary)]'
                  }`}
                >
                  {story.title}
                </h4>

                {!isOpen && (
                  <p className="mt-1.5 line-clamp-2 text-[13.5px] leading-relaxed text-[var(--ink-muted)]">
                    {extractLeadSentence(story.summary)}
                  </p>
                )}
              </button>

              {isOpen && (
                <div className="mt-3 space-y-3 bg-[var(--paper-soft)]/70 p-3.5 text-[14px] leading-relaxed text-[var(--ink-body)]">
                  {story.media && (
                    <figure className="mb-2">
                      <div className="news-photo-frame aspect-[16/9]">
                        <img
                          src={story.media.src}
                          alt={story.media.caption}
                          loading="lazy"
                          className="news-photo-img"
                        />
                      </div>
                      <figcaption className="mt-1.5 flex justify-between gap-2 text-[11.5px] text-[var(--ink-soft)]">
                        <span>{story.media.caption}</span>
                        <span>{story.media.credit}</span>
                      </figcaption>
                    </figure>
                  )}

                  <p>{story.summary}</p>

                  {story.timeline.length > 0 && (
                    <div
                      ref={(el) => {
                        timelineRefs.current[story.id] = el;
                      }}
                      className="border-t border-[var(--rule-hairline)] pt-2.5"
                    >
                      <div className="mb-2 inline-flex items-center gap-1 text-[12px] font-medium text-[var(--ink-strong)]">
                        <Clock className="h-3 w-3 text-[var(--accent-coral)]" />
                        <span>事件时间线</span>
                      </div>
                      <ol className="timeline-rail space-y-1.5 pl-4">
                        <span className="timeline-rail-line" aria-hidden="true" />
                        {story.timeline.map((t, i) => (
                          <li key={i} className="timeline-node relative text-[12.5px]">
                            <span
                              className="absolute -left-[14px] top-[6px] h-[6px] w-[6px] rounded-full border border-[var(--accent-coral)] bg-[var(--paper-canvas)]"
                              aria-hidden="true"
                            />
                            <strong className="font-mono-num mr-2 font-medium text-[var(--accent-coral)]">
                              {t.date}
                            </strong>
                            <span>{t.text}</span>
                          </li>
                        ))}
                      </ol>
                    </div>
                  )}

                  <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--rule-hairline)] pt-2 text-[12px]">
                    <a
                      href={story.authority.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-0.5 font-medium text-[var(--accent-coral)] hover:underline"
                    >
                      <span>权威出处：{story.authority.label}</span>
                      <ArrowUpRight className="h-3.5 w-3.5" />
                    </a>

                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={(e) => {
                          animateTogglePulse(e.currentTarget);
                          onToggleRead(story);
                        }}
                        className="rounded-[4px] border border-[var(--rule-hairline)] bg-[var(--paper-canvas)] px-2 py-0.5 text-[11.5px] text-[var(--ink-muted)] hover:text-[var(--ink-primary)]"
                      >
                        {isRead ? '已读' : '标已读'}
                      </button>
                      <button
                        type="button"
                        onClick={(e) => {
                          animateTogglePulse(e.currentTarget);
                          onToggleSave(story);
                        }}
                        className={`inline-flex items-center gap-1 rounded-[4px] border px-2 py-0.5 text-[11.5px] ${
                          isSaved
                            ? 'border-[var(--accent-coral)] bg-[var(--accent-coral-tint)] text-[var(--accent-coral-active)]'
                            : 'border-[var(--rule-hairline)] bg-[var(--paper-canvas)] text-[var(--ink-muted)]'
                        }`}
                      >
                        <Bookmark className={`h-3 w-3 ${isSaved ? 'fill-current' : ''}`} />
                        <span>{isSaved ? '已收藏' : '收藏'}</span>
                      </button>
                    </div>
                  </div>
                </div>
              )}
            </article>
          );
        })}
      </div>
    </section>
  );
}
