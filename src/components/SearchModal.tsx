import { useEffect, useLayoutEffect, useMemo, useRef, useState, type MouseEvent } from 'react';
import { ArrowRight, Search, X } from 'lucide-react';
import type { SectionCode, Story, WorkbenchFeatureEvent } from '../types/news';
import { getBriefingSectionMeta, mapStoryToBriefingSection } from '../utils/edition';
import { buildConciseAbstract } from '../utils/prose';
import { featuredReadingHref } from '../utils/reading';
import { ImportanceBadge } from './ImportanceBadge';

interface SearchModalProps {
  open: boolean;
  events: Story[];
  features?: WorkbenchFeatureEvent[];
  onClose: () => void;
  onSelectResult: (section: SectionCode, storyId: string) => void;
  onSelectFeature?: (event: WorkbenchFeatureEvent) => void;
}

const FOCUSABLE_SELECTOR =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

function getFocusableElements(container: HTMLElement | null): HTMLElement[] {
  if (!container) return [];
  return Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter(
    (el) => el.getClientRects().length > 0 && !el.hasAttribute('inert'),
  );
}

function highlightText(text: string, query: string) {
  const trimmed = query.trim();
  if (!trimmed) return text;
  const escaped = trimmed.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const parts = text.split(new RegExp(`(${escaped})`, 'gi'));
  return parts.map((part, i) =>
    part.toLowerCase() === trimmed.toLowerCase() ? (
      <mark key={i} className="search-hl">
        {part}
      </mark>
    ) : (
      part
    ),
  );
}

export function SearchModal({
  open,
  events,
  features = [],
  onClose,
  onSelectResult,
  onSelectFeature,
}: SearchModalProps) {
  const [query, setQuery] = useState('');
  const inputRef = useRef<HTMLInputElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);
  const selectedResultRef = useRef(false);
  const wasOpenRef = useRef(false);

  useLayoutEffect(() => {
    if (open && !wasOpenRef.current) {
      selectedResultRef.current = false;
      previousFocusRef.current =
        document.activeElement instanceof HTMLElement ? document.activeElement : null;
      inputRef.current?.focus();
    } else if (!open && wasOpenRef.current) {
      setQuery('');
      const restoreTarget = previousFocusRef.current;
      const shouldRestore = !selectedResultRef.current;
      previousFocusRef.current = null;
      selectedResultRef.current = false;
      if (shouldRestore && restoreTarget?.isConnected) {
        restoreTarget.focus({ preventScroll: true });
      }
    }
    wasOpenRef.current = open;
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        onClose();
        return;
      }
      if (e.key === 'Tab') {
        const focusables = getFocusableElements(dialogRef.current);
        if (focusables.length === 0) {
          e.preventDefault();
          return;
        }
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        const active = document.activeElement instanceof HTMLElement ? document.activeElement : null;
        if (!active || !dialogRef.current?.contains(active)) {
          e.preventDefault();
          (e.shiftKey ? last : first).focus();
        } else if (e.shiftKey && active === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && active === last) {
          e.preventDefault();
          first.focus();
        }
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [open, onClose]);

  const handleFeatureLinkClick = (
    e: MouseEvent<HTMLAnchorElement>,
    ev: WorkbenchFeatureEvent,
  ) => {
    if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    selectedResultRef.current = true;
    onSelectFeature?.(ev);
    onClose();
  };

  const featureResults = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return features.slice(0, 3);
    return features.filter((ev) => {
      const overviewStr =
        typeof ev.overview === 'string'
          ? ev.overview
          : ev.overview
            ? [ev.overview.background, ev.overview.recent, ev.overview.current, ev.overview.summary]
                .filter(Boolean)
                .join(' ')
            : '';
      const hay = [
        ev.title,
        ev.category ?? '',
        ev.summary ?? '',
        ev.reason ?? '',
        overviewStr,
        ...(ev.sources ?? []).map((s) => s.name || s.label || ''),
        ...(ev.timeline ?? []).map((t) => `${t.title ?? ''} ${t.summary ?? ''} ${t.text ?? ''}`),
      ]
        .join(' ')
        .toLowerCase();
      return hay.includes(q);
    });
  }, [features, query]);

  const storyResults = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return events.slice(0, 6);
    return events.filter((s) => {
      const hay = [
        s.title,
        s.summary,
        s.topic,
        s.region,
        s.researchMeta?.institution ?? '',
        s.research?.judgment ?? '',
        ...(s.research?.reasons ?? []),
        s.authority?.label ?? '',
        ...(s.sources ?? []).map((source) => source.label),
        ...(s.timeline ?? []).map((t) => `${t.date} ${t.text}`),
      ]
        .join(' ')
        .toLowerCase();
      return hay.includes(q);
    });
  }, [events, query]);

  if (!open) return null;

  const totalHits = featureResults.length + storyResults.length;

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-[var(--paper-dark)]/45 px-4 pt-14 backdrop-blur-[2px] sm:pt-20"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label="站内关键词检索"
    >
      <div
        ref={dialogRef}
        className="w-full max-w-2xl border border-[var(--rule-ink)] bg-[var(--paper-canvas)] shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center gap-3 border-b border-[var(--rule-hairline)] px-4 py-3.5">
          <Search className="h-4 w-4 shrink-0 text-[var(--accent-coral)]" />
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="检索精选议题或当期日报标题、正文、机构与时间线"
            className="w-full bg-transparent text-[15px] text-[var(--ink-primary)] placeholder:text-[var(--ink-soft)] focus:outline-none"
          />
          {query && (
            <button
              type="button"
              onClick={() => {
                setQuery('');
                inputRef.current?.focus();
              }}
              className="font-ui shrink-0 whitespace-nowrap rounded-[4px] px-1.5 py-0.5 text-[12px] text-[var(--ink-soft)] hover:bg-[var(--paper-soft)] hover:text-[var(--ink-primary)]"
            >
              清空
            </button>
          )}
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭检索"
            className="rounded-[4px] p-1 text-[var(--ink-muted)] hover:bg-[var(--paper-soft)] hover:text-[var(--ink-primary)]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="max-h-[60vh] divide-y divide-[var(--rule-hairline-soft)] overflow-y-auto px-4 py-2">
          <div className="font-ui py-1.5 text-[11px] text-[var(--ink-soft)]">
            {query.trim()
              ? `共命中 ${totalHits} 条结果`
              : '热门精选与日报快捷入口 · 输入关键词即可全文检索'}
          </div>

          {totalHits === 0 ? (
            <div className="py-10 text-center text-[14px] text-[var(--ink-muted)]">
              未检索到包含「{query.trim()}」的内容。
            </div>
          ) : (
            <>
              {onSelectFeature &&
                featureResults.map((ev) => (
                  <a
                    key={`feature-${ev.id}`}
                    href={featuredReadingHref(ev)}
                    onClick={(e) => handleFeatureLinkClick(e, ev)}
                    className="group flex w-full items-start justify-between gap-4 py-3 text-left transition-colors hover:bg-[var(--paper-soft)]/70"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="font-ui flex flex-wrap items-center gap-2 text-[11px]">
                        <span className="bg-[var(--ink-primary)] px-1.5 py-0.5 font-medium text-[var(--on-dark)]">
                          精选
                        </span>
                        {ev.category && (
                          <span className="text-[var(--accent-coral-deep)]">{ev.category}</span>
                        )}
                      </div>
                      <div className="font-serif-headline mt-1 text-[15px] font-semibold text-[var(--ink-primary)] group-hover:text-[var(--accent-coral-deep)]">
                        {highlightText(ev.title, query)}
                      </div>
                      {(ev.reason || ev.summary) && (
                        <p className="mt-1 line-clamp-2 text-[12.5px] leading-relaxed text-[var(--ink-muted)]">
                          {highlightText(ev.reason || ev.summary || '', query)}
                        </p>
                      )}
                    </div>
                    <ArrowRight className="mt-5 h-4 w-4 shrink-0 text-[var(--ink-soft)] transition-transform group-hover:translate-x-0.5 group-hover:text-[var(--accent-coral)]" />
                  </a>
                ))}

              {storyResults.map((story) => {
                const targetSection: SectionCode =
                  typeof story.frontPageRank === 'number' ? 'A1' : story.section;
                const unifiedName = getBriefingSectionMeta(
                  mapStoryToBriefingSection(story),
                ).name;
                return (
                  <button
                    key={story.id}
                    type="button"
                    onClick={() => {
                      selectedResultRef.current = true;
                      onSelectResult(targetSection, story.id);
                      onClose();
                    }}
                    className="group flex w-full items-start justify-between gap-4 py-3 text-left transition-colors hover:bg-[var(--paper-soft)]/70"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="font-ui flex flex-wrap items-center gap-2 text-[11px]">
                        <ImportanceBadge story={story} size="sm" />
                        <span className="bg-[var(--paper-card)] px-1.5 py-0.5 font-medium text-[var(--accent-coral-deep)]">
                          日报 · {unifiedName}
                        </span>
                        <span className="text-[var(--ink-muted)]">
                          {story.researchMeta
                            ? `${story.researchMeta.institution} · ${story.researchMeta.targetEconomy}`
                            : `${story.topic} · ${story.region}`}
                        </span>
                      </div>
                      <div className="font-serif-headline mt-1 text-[15px] font-semibold text-[var(--ink-primary)] group-hover:text-[var(--accent-coral-deep)]">
                        {highlightText(story.title, query)}
                      </div>
                      <p className="mt-1 line-clamp-2 text-[12.5px] leading-relaxed text-[var(--ink-muted)]">
                        {highlightText(
                          buildConciseAbstract(story.summary, {
                            title: story.title,
                            maxChars: 130,
                            maxSentences: 2,
                          }) || story.summary,
                          query,
                        )}
                      </p>
                    </div>
                    <ArrowRight className="mt-6 h-4 w-4 shrink-0 text-[var(--ink-soft)] transition-transform group-hover:translate-x-0.5 group-hover:text-[var(--accent-coral)]" />
                  </button>
                );
              })}
            </>
          )}
        </div>

        <div className="font-ui flex items-center justify-between border-t border-[var(--rule-hairline)] bg-[var(--paper-soft)] px-4 py-2 text-[11px] text-[var(--ink-soft)]">
          <span>快捷呼出：按 / 键</span>
          <span>按 ESC 关闭</span>
        </div>
      </div>
    </div>
  );
}
