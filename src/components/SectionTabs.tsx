import type { SectionCode, Story } from '../types/news';
import { SECTIONS, getSectionStories } from '../utils/edition';

interface SectionTabsProps {
  events: Story[];
  activeSection: SectionCode;
  activeView: 'paper' | 'saved' | 'archive';
  readIds: Set<string>;
  onSelectSection: (section: SectionCode) => void;
}

export function SectionTabs({
  events,
  activeSection,
  activeView,
  readIds,
  onSelectSection,
}: SectionTabsProps) {
  return (
    <nav
      id="section-tabs-anchor"
      aria-label="报纸版面导航"
      className="border-b border-[var(--rule-hairline)] bg-[var(--paper-canvas)] px-4 sm:px-8 lg:px-11"
    >
      <div className="grid grid-cols-2 divide-y divide-[var(--rule-hairline)] sm:grid-cols-5 sm:divide-x sm:divide-y-0">
        {SECTIONS.map((sec, idx) => {
          const stories = getSectionStories(events, sec.code);
          const secRead = stories.filter((s) => readIds.has(s.id)).length;
          const isActive = activeView === 'paper' && activeSection === sec.code;
          const isLastOddMobile = idx === SECTIONS.length - 1 && SECTIONS.length % 2 === 1;

          return (
            <button
              key={sec.code}
              type="button"
              onClick={() => onSelectSection(sec.code)}
              aria-current={isActive ? 'page' : undefined}
              className={`group relative px-3 py-3 text-left transition-colors sm:px-3.5 sm:py-3.5 ${
                isLastOddMobile ? 'col-span-2 sm:col-span-1' : ''
              } ${
                !isLastOddMobile && idx % 2 === 1
                  ? 'border-l border-[var(--rule-hairline)] sm:border-l-0'
                  : ''
              } ${
                isActive
                  ? 'bg-[var(--paper-soft)]'
                  : 'bg-transparent hover:bg-[var(--paper-soft)]/60'
              }`}
            >
              {/* Active terracotta top indicator bar */}
              <span
                aria-hidden="true"
                className={`absolute inset-x-0 top-0 h-[2.5px] transition-opacity duration-200 ${
                  isActive ? 'bg-[var(--accent-coral)] opacity-100' : 'opacity-0'
                }`}
              />

              <div className="flex items-baseline justify-between gap-2">
                <span
                  className={`font-mono-num text-[12px] font-medium tracking-[0.08em] ${
                    isActive
                      ? 'text-[var(--accent-coral)]'
                      : 'text-[var(--ink-muted)] group-hover:text-[var(--accent-coral)]'
                  }`}
                >
                  {sec.code}
                </span>
                <span className="font-mono-num text-[11px] text-[var(--ink-soft)]">
                  {secRead}/{stories.length}
                </span>
              </div>

              <div
                className={`font-serif-headline mt-0.5 text-[15px] font-medium ${
                  isActive ? 'text-[var(--ink-primary)]' : 'text-[var(--ink-strong)]'
                }`}
              >
                {sec.name}
              </div>

              <div className="font-mono-num mt-0.5 hidden truncate text-[10px] tracking-[0.12em] uppercase text-[var(--ink-soft)] lg:block">
                {sec.english}
              </div>
            </button>
          );
        })}
      </div>
    </nav>
  );
}
