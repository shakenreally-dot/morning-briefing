import { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowRight, Search, X } from 'lucide-react';
import type { SectionCode, Story } from '../types/news';
import { ImportanceBadge } from './ImportanceBadge';

interface SearchModalProps {
  open: boolean;
  events: Story[];
  onClose: () => void;
  onSelectResult: (section: SectionCode, storyId: string) => void;
}

function highlightText(text: string, query: string) {
  if (!query.trim()) return text;
  const escaped = query.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const parts = text.split(new RegExp(`(${escaped})`, 'gi'));
  return parts.map((part, i) =>
    part.toLowerCase() === query.toLowerCase() ? (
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
  onClose,
  onSelectResult,
}: SearchModalProps) {
  const [query, setQuery] = useState('');
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (open) {
      setTimeout(() => inputRef.current?.focus(), 20);
    } else {
      setQuery('');
    }
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  const results = useMemo(() => {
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

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-[var(--paper-dark)]/45 px-4 pt-16 backdrop-blur-[2px] sm:pt-24"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label="站内关键词检索"
    >
      <div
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
            placeholder="检索本期标题、正文、机构或时间线（如：英伟达、欧盟预算、逆回购、Anthropic）"
            className="w-full bg-transparent text-[15px] text-[var(--ink-primary)] placeholder:text-[var(--ink-soft)] focus:outline-none"
          />
          {query && (
            <button
              type="button"
              onClick={() => setQuery('')}
              className="shrink-0 whitespace-nowrap rounded-[4px] px-1.5 py-0.5 text-[12px] text-[var(--ink-soft)] hover:bg-[var(--paper-soft)] hover:text-[var(--ink-primary)]"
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

        <div className="max-h-[60vh] overflow-y-auto divide-y divide-[var(--rule-hairline-soft)] px-4 py-2">
          <div className="py-1.5 font-mono-num text-[11px] text-[var(--ink-soft)]">
            {query.trim()
              ? `共命中 ${results.length} 条报道`
              : '热门要闻快捷入口 · 输入关键词即可全文检索'}
          </div>

          {results.length === 0 ? (
            <div className="py-10 text-center text-[14px] text-[var(--ink-muted)]">
              未检索到包含「{query}」的报道。
            </div>
          ) : (
            results.map((story) => {
              const targetSection: SectionCode =
                typeof story.frontPageRank === 'number' ? 'A1' : story.section;
              return (
                <button
                  key={story.id}
                  type="button"
                  onClick={() => {
                    onSelectResult(targetSection, story.id);
                    onClose();
                  }}
                  className="group flex w-full items-start justify-between gap-4 py-3 text-left transition-colors hover:bg-[var(--paper-soft)]/70"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2 font-mono-num text-[11px]">
                      <ImportanceBadge story={story} size="sm" />
                      <span className="bg-[var(--paper-card)] px-1.5 py-0.5 font-medium text-[var(--accent-coral)]">
                        {story.section}
                      </span>
                      <span className="text-[var(--ink-muted)]">
                        {story.researchMeta
                          ? `${story.researchMeta.institution} · ${story.researchMeta.targetEconomy}`
                          : `${story.topic} · ${story.region}`}
                      </span>
                    </div>
                    <div className="font-serif-headline mt-1 text-[15px] font-medium text-[var(--ink-primary)] group-hover:text-[var(--accent-coral)]">
                      {highlightText(story.title, query)}
                    </div>
                    <p className="mt-1 line-clamp-2 text-[12.5px] leading-relaxed text-[var(--ink-muted)]">
                      {highlightText(story.summary, query)}
                    </p>
                  </div>
                  <ArrowRight className="mt-6 h-4 w-4 shrink-0 text-[var(--ink-soft)] transition-transform group-hover:translate-x-0.5 group-hover:text-[var(--accent-coral)]" />
                </button>
              );
            })
          )}
        </div>

        <div className="flex items-center justify-between border-t border-[var(--rule-hairline)] bg-[var(--paper-soft)] px-4 py-2 font-mono-num text-[11px] text-[var(--ink-soft)]">
          <span>快捷呼出：按 / 键</span>
          <span>按 ESC 关闭</span>
        </div>
      </div>
    </div>
  );
}
