import { useRef } from 'react';
import { ChevronDown, ChevronUp, Image as Photo } from 'lucide-react';
import type { IssueData, Story, WorkbenchEventIndex } from '../types/news';
import { formatBeijingClock, formatCoverageWindow } from '../utils/edition';
import { buildConciseAbstract } from '../utils/prose';
import { briefingStoryEntryHref } from '../utils/reading';
import type { OpenStory } from './ReadingPaper';
import { selectEditorialPhoto } from './SafeStoryPhoto';

export interface EditionContentsProps {
  issue: IssueData;
  stories: Story[];
  eventIndex?: WorkbenchEventIndex | null;
  onOpenStory: OpenStory;
  contentsOpen: boolean;
  onContentsChange: (open: boolean) => void;
}

/** Text only. Opening the contents never prefetches an article or downloads a photo. */
export function EditionContents({
  issue, stories, eventIndex, onOpenStory, contentsOpen, onContentsChange,
}: EditionContentsProps) {
  const button = useRef<HTMLButtonElement>(null);
  const revised = formatBeijingClock(issue.revisedAt);
  const cutoff = formatBeijingClock(issue.cutoff);
  const coverage = formatCoverageWindow(issue.since, issue.cutoff);
  const illustrated = new Set(stories.filter((story, i) =>
    selectEditorialPhoto(story.media, i === 0 ? 'lead' : 'feed'),
  ).map(story => story.id));
  const compact = [
    revised ? `${revised} 增订` : cutoff ? `${cutoff} 截稿` : '',
    illustrated.size ? `${illustrated.size} 篇配图` : '',
  ].filter(Boolean).join(' · ');
  const close = () => {
    onContentsChange(false);
    button.current?.focus({ preventScroll: true });
    button.current?.scrollIntoView({ block: 'nearest' });
  };

  return (
    <div onKeyDown={event => {
      if (contentsOpen && event.key === 'Escape') {
        event.stopPropagation();
        close();
      }
    }}>
      <div className="rule-double-heavy" />
      <div className="font-ui flex min-h-10 flex-wrap items-center justify-between gap-x-2 text-[12px] text-[var(--ink-muted)]">
        <span className="hidden md:inline">{coverage}</span>
        <span className="md:hidden">{compact || coverage}</span>
        {stories.length > 0 && (
          <button type="button" ref={button} aria-expanded={contentsOpen} aria-controls="edition-contents"
            className="inline-flex min-h-10 scroll-mt-16 items-center gap-1.5 font-semibold text-[var(--accent-coral-deep)] hover:underline"
            onClick={() => onContentsChange(!contentsOpen)}>
            本期速读 · {stories.length} 篇
            <ChevronDown size={15} aria-hidden="true" className={contentsOpen ? 'rotate-180' : ''} />
          </button>
        )}
      </div>
      <div className="rule-double-light" />
      <nav id="edition-contents" aria-label="本期速读" hidden={!contentsOpen}>
        {contentsOpen && <>
          <ol className="grid grid-cols-1 gap-x-9 md:grid-cols-2">
            {stories.map((story, i) => {
              const point = buildConciseAbstract(story.research?.judgment || story.summary,
                { title: story.title, maxChars: 90, maxSentences: 1 });
              const source = story.researchMeta?.institution || story.authority?.label;
              return (
                <li key={story.id} className="min-w-0 border-b border-[var(--rule-hairline)]">
                  <a href={briefingStoryEntryHref(issue.id, issue.date, story, eventIndex)}
                    onClick={event => {
                      if (event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
                      event.preventDefault();
                      event.currentTarget.focus({ preventScroll: true });
                      onOpenStory(story, issue.id);
                    }}
                    className="group flex h-full gap-3 py-3.5 focus-visible:outline-offset-2">
                    <span className="font-display w-5 shrink-0 text-lg tabular-nums text-[var(--accent-coral-deep)]" aria-hidden="true">
                      {String(i + 1).padStart(2, '0')}
                    </span>
                    <span className="min-w-0 break-words">
                      <span className="font-serif-headline block text-balance text-[17px] font-semibold leading-snug text-[var(--ink-primary)] group-hover:text-[var(--accent-coral-deep)]">
                        {story.title}
                      </span>
                      {point && <span className="mt-1 block text-[14px] leading-relaxed text-[var(--ink-body)]">{point}</span>}
                      <span className="font-ui mt-1.5 flex flex-wrap items-center gap-x-3 text-[11.5px] text-[var(--ink-muted)]">
                        {source && <span>{source}</span>}
                        {illustrated.has(story.id) && (
                          <span className="inline-flex items-center gap-1">
                            <Photo size={12} aria-hidden="true" />配图
                          </span>
                        )}
                      </span>
                    </span>
                  </a>
                </li>
              );
            })}
          </ol>
          <button type="button" onClick={close} className="font-ui flex min-h-11 w-full items-center justify-center gap-1 text-[13px] font-semibold text-[var(--accent-coral-deep)]">
            收起速读 <ChevronUp size={15} aria-hidden="true" />
          </button>
          <div className="rule-double-light" />
        </>}
      </nav>
    </div>
  );
}
