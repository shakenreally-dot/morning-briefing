import { useEffect, useRef, useState } from 'react';
import { ArrowUpRight, ChevronDown, Trophy } from 'lucide-react';
import { animate } from 'animejs';
import type { ArenaSnapshot } from '../types/news';
import { EASE_EDITORIAL, prefersReducedMotion } from '../utils/motion';

interface ArenaLeaderboardBoardProps {
  data: ArenaSnapshot | null;
}

export function ArenaLeaderboardBoard({ data }: ArenaLeaderboardBoardProps) {
  const [activeKey, setActiveKey] = useState<string>('text');
  const [showAll, setShowAll] = useState(false);
  const panelRef = useRef<HTMLDivElement>(null);

  const active =
    data?.categories.find((c) => c.key === activeKey) ?? data?.categories[0];

  useEffect(() => {
    const el = panelRef.current;
    if (!el || prefersReducedMotion()) return;
    animate(el, {
      opacity: [0.35, 1],
      translateX: [10, 0],
      duration: 240,
      ease: EASE_EDITORIAL,
      onComplete: () => {
        el.style.opacity = '';
        el.style.transform = '';
      },
    });
  }, [activeKey]);

  if (!data || !active) return null;

  const visibleModels = showAll ? active.models : active.models.slice(0, 6);
  const scores = active.models.map((m) => m.score);
  const maxScore = Math.max(...scores, 1);
  const minScore = Math.min(...scores, 0);
  const span = Math.max(maxScore - minScore, 30);

  return (
    <section
      aria-label="Arena 多领域大模型测试排行"
      className="mb-8 border border-[var(--rule-ink)] bg-[var(--paper-soft)]/70"
    >
      {/* Top Bar: Title + Official Date */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--rule-hairline)] bg-[var(--paper-canvas)] px-4 py-3 sm:px-5">
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <span className="inline-flex items-center gap-1.5 text-[11.5px] font-semibold tracking-[0.12em] uppercase text-[var(--accent-coral)]">
            <Trophy className="h-3.5 w-3.5" />
            <span>ARENA LEADERBOARD · 模型盲测排行</span>
          </span>
          <span className="text-[12.5px] text-[var(--ink-muted)]">
            当前领域快照：{active.publishDate || '最新'}
          </span>
        </div>

        <a
          href={data.sourceUrl}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex items-center gap-0.5 text-[12px] font-medium text-[var(--accent-coral)] hover:underline"
        >
          <span>LMArena 官方数据集</span>
          <ArrowUpRight className="h-3.5 w-3.5" />
        </a>
      </div>

      {/* Domain Switcher Buttons */}
      <div
        className="flex flex-wrap gap-1.5 border-b border-[var(--rule-ink)] bg-[var(--paper-soft)] px-4 py-2.5 sm:px-5"
        role="tablist"
        aria-label="切换 Arena 测试领域"
      >
        {data.categories.map((cat) => {
          const isSelected = cat.key === active.key;
          return (
            <button
              key={cat.key}
              type="button"
              role="tab"
              aria-selected={isSelected}
              onClick={() => {
                setActiveKey(cat.key);
                setShowAll(false);
              }}
              className={`border px-3 py-1.5 text-[13px] transition-colors ${
                isSelected
                  ? 'border-[var(--ink-primary)] bg-[var(--ink-primary)] font-semibold text-[var(--on-dark)]'
                  : 'border-[var(--rule-hairline)] bg-[var(--paper-canvas)] text-[var(--ink-strong)] hover:border-[var(--accent-coral)] hover:text-[var(--accent-coral)]'
              }`}
            >
              <span>{cat.label}</span>
            </button>
          );
        })}
      </div>

      {/* Leaderboard Table Panel */}
      <div ref={panelRef} role="tabpanel" className="p-4 sm:p-5">
        <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
          <div>
            <span className="text-[15px] font-semibold text-[var(--ink-primary)]">
              {active.label} · 排行
            </span>
            <span className="ml-2 text-[12.5px] text-[var(--ink-muted)]">
              — {active.description}
            </span>
          </div>
          <span className="text-[11.5px] text-[var(--ink-soft)]">
            {active.english} · TOP {visibleModels.length}
          </span>
        </div>

        <div className="overflow-x-auto border border-[var(--rule-hairline)] bg-[var(--paper-canvas)]">
          <table className="w-full border-collapse text-left text-[13.5px]">
            <thead>
              <tr className="border-b border-[var(--rule-ink)] bg-[var(--paper-soft)]/80 text-[12px] text-[var(--ink-muted)]">
                <th className="w-12 px-3 py-2.5 font-semibold">排名</th>
                <th className="px-3 py-2.5 font-semibold">模型名称</th>
                <th className="hidden px-3 py-2.5 font-semibold sm:table-cell">研发机构</th>
                <th className="hidden px-3 py-2.5 font-semibold md:table-cell">许可</th>
                <th className="px-3 py-2.5 text-right font-semibold">Arena 得分 / 95% 区间</th>
                <th className="hidden w-32 px-3 py-2.5 text-right font-semibold lg:table-cell">
                  相对刻度
                </th>
                <th className="hidden px-3 py-2.5 text-right font-semibold sm:table-cell">
                  评测样本
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--rule-hairline-soft)]">
              {visibleModels.map((row) => {
                const isTop3 = row.rank <= 3;
                const barWidth = Math.max(
                  18,
                  Math.min(100, Math.round(((row.score - (minScore - span * 0.25)) / (span * 1.25)) * 100)),
                );
                return (
                  <tr
                    key={`${active.key}-${row.rank}-${row.model}`}
                    className="transition-colors hover:bg-[var(--paper-soft)]/60"
                  >
                    <td className="px-3 py-2.5">
                      <span
                        className={`inline-flex h-6 w-6 items-center justify-center text-[12.5px] font-semibold ${
                          row.rank === 1
                            ? 'bg-[var(--accent-coral)] text-[var(--on-primary)]'
                            : isTop3
                              ? 'bg-[var(--paper-card)] text-[var(--ink-primary)]'
                              : 'text-[var(--ink-muted)]'
                        }`}
                      >
                        {row.rank}
                      </span>
                    </td>
                    <td className="px-3 py-2.5">
                      <div className="font-semibold text-[var(--ink-primary)]">{row.model}</div>
                      <div className="text-[11.5px] text-[var(--ink-muted)] sm:hidden">
                        {row.organization} · {row.license}
                      </div>
                    </td>
                    <td className="hidden px-3 py-2.5 text-[var(--ink-strong)] sm:table-cell">
                      {row.organization}
                    </td>
                    <td className="hidden px-3 py-2.5 md:table-cell">
                      <span
                        className={`inline-block border px-1.5 py-0.5 text-[11px] ${
                          row.license === '开源'
                            ? 'border-[#2f7d65]/40 text-[#2f7d65]'
                            : 'border-[var(--rule-hairline)] text-[var(--ink-muted)]'
                        }`}
                      >
                        {row.license}
                      </span>
                    </td>
                    <td className="px-3 py-2.5 text-right whitespace-nowrap">
                      <span
                        className={`text-[15px] font-semibold ${
                          row.rank === 1 ? 'text-[var(--accent-coral)]' : 'text-[var(--ink-primary)]'
                        }`}
                      >
                        {row.score.toLocaleString()}
                      </span>
                      {row.ci !== null && (
                        <span className="ml-1 text-[12px] text-[var(--ink-soft)]">±{row.ci}</span>
                      )}
                    </td>
                    <td className="hidden px-3 py-2.5 lg:table-cell">
                      <div className="ml-auto h-2 w-24 bg-[var(--paper-card)]">
                        <div
                          className="h-full"
                          style={{
                            width: `${barWidth}%`,
                            backgroundColor:
                              row.rank === 1 ? 'var(--accent-coral)' : 'var(--ink-primary)',
                          }}
                        />
                      </div>
                    </td>
                    <td className="hidden px-3 py-2.5 text-right text-[12.5px] text-[var(--ink-muted)] sm:table-cell">
                      {row.votes !== null ? `${row.votes.toLocaleString()} ${row.countUnit}` : '—'}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        {/* Footer: Expand Top 10 + Official Attribution */}
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-[12px] text-[var(--ink-soft)]">
          <div className="flex items-center gap-3">
            {active.models.length > 6 && (
              <button
                type="button"
                onClick={() => setShowAll((v) => !v)}
                className="inline-flex items-center gap-1 border border-[var(--rule-hairline)] bg-[var(--paper-canvas)] px-2.5 py-1 text-[12px] font-medium text-[var(--ink-strong)] hover:border-[var(--accent-coral)] hover:text-[var(--accent-coral)]"
              >
                <span>{showAll ? '收起至前 6 名' : `展开完整前 ${active.models.length} 名`}</span>
                <ChevronDown
                  className={`h-3.5 w-3.5 transition-transform duration-200 ${
                    showAll ? 'rotate-180' : ''
                  }`}
                />
              </button>
            )}
            <span>数据口径：{data.sourceLabel}（人类匿名盲测 Elo / 能力指数）</span>
          </div>
          <a
            href={data.arenaUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-0.5 text-[var(--ink-muted)] hover:text-[var(--accent-coral)]"
          >
            <span>arena.ai/leaderboard</span>
            <ArrowUpRight className="h-3 w-3" />
          </a>
        </div>
      </div>
    </section>
  );
}
