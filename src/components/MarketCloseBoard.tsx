import { useEffect, useRef, useState, type MouseEvent } from 'react';
import { ArrowRight, ArrowUpRight, CalendarOff, TrendingDown, TrendingUp } from 'lucide-react';
import { animate } from 'animejs';
import type { MarketKey, MarketSnapshot, Story } from '../types/news';
import { EASE_EDITORIAL, prefersReducedMotion } from '../utils/motion';
import { buildConciseAbstract } from '../utils/prose';
import {
  hasReadableMarketNews,
  marketNewsHref,
  matchEditionStoryByNews,
  safeLink,
  storyHref,
} from '../utils/reading';
import type { OpenStory } from './ReadingPaper';

interface MarketCloseBoardProps {
  data: MarketSnapshot | null;
  editionId?: string;
  editionStories?: Story[];
  updateStories?: Story[];
  onOpenStory?: OpenStory;
  onOpenMarketNews?: (edition: string, marketKey: MarketKey, index: number) => void;
}

function followStoryLink(event: MouseEvent<HTMLAnchorElement>, action: () => void) {
  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  action();
}

function formatDateCN(iso: string): string {
  if (!iso) return '';
  const d = new Date(`${iso}T12:00:00+08:00`);
  if (Number.isNaN(d.valueOf())) return iso;
  return new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    year: 'numeric',
    month: 'long',
    day: 'numeric',
    weekday: 'short',
  }).format(d);
}

export function MarketCloseBoard({
  data,
  editionId,
  editionStories = [],
  updateStories = [],
  onOpenStory,
  onOpenMarketNews,
}: MarketCloseBoardProps) {
  const [activeKey, setActiveKey] = useState<MarketKey>('cn');
  const panelRef = useRef<HTMLDivElement>(null);

  const markets = data?.markets.filter((row) => row.key === 'cn' || row.key === 'hk') ?? [];
  const active = markets.find((m) => m.key === activeKey) ?? markets[0];

  // OpenMotion Tab Switch micro-transition (200ms gentle opacity + 10px x-settle)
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

  const sessionSource = safeLink(active.sessionNoteSource?.url);
  const legacyTurnover = /沪深成交约 19,998 亿元|主板成交 2,571\.40 亿港元/u;
  const sessionNote = active.tradingDate !== '2026-11-27' && legacyTurnover.test(active.sessionNote) && !sessionSource
    ? '正常交易日' : active.sessionNote;

  const maxAbsSector = active.sectors.length
    ? Math.max(...active.sectors.map((s) => Math.abs(s.pct)), 1)
    : 1;

  return (
    <section
      aria-label="昨日股市收盘行情"
      className="mb-8 border border-[var(--rule-ink)] bg-[var(--paper-soft)]/70"
    >
      {/* Top Bar: Masthead Kicker + A股 / 港股 Toggle Buttons */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--rule-ink)] bg-[var(--paper-canvas)] px-4 py-3 sm:px-5">
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <span className="font-mono-num text-[11.5px] font-semibold tracking-[0.12em] uppercase text-[var(--accent-coral)]">
            MARKET CLOSE · 昨日收盘行情
          </span>
          <span className="text-[13px] font-medium text-[var(--ink-primary)]">
            {formatDateCN(data.asOfDate)}
          </span>
          {active.status === 'closed' ? (
            <span className="border border-[var(--ink-muted)] bg-[var(--paper-card)] px-2 py-0.5 text-[11.5px] font-semibold text-[var(--ink-primary)]">
              休市
            </span>
          ) : (
            <span className="text-[12px] text-[var(--ink-muted)]">
              {sessionNote}
              {sessionSource && (
                <a className="ml-2 underline underline-offset-2" href={sessionSource} target="_blank"
                  rel="noreferrer" title={active.sessionNoteSource?.locator}>{active.sessionNoteSource?.label}</a>
              )}
            </span>
          )}
        </div>

        {/* Market Switcher Buttons */}
        <div
          className="inline-flex border border-[var(--rule-ink)] bg-[var(--paper-soft)] p-0.5"
          role="tablist"
          aria-label="切换股市市场"
        >
          {markets.map((market) => {
            const isSelected = market.key === active.key;
            return (
              <button
                key={market.key}
                type="button"
                role="tab"
                aria-selected={isSelected}
                onClick={() => setActiveKey(market.key)}
                className={`relative px-3.5 py-1.5 text-[13px] transition-colors ${
                  isSelected
                    ? 'bg-[var(--ink-primary)] font-semibold text-[var(--on-dark)]'
                    : 'text-[var(--ink-strong)] hover:bg-[var(--paper-card)] hover:text-[var(--ink-primary)]'
                }`}
              >
                <span>{market.label}</span>
                {market.status === 'closed' && (
                  <span
                    className={`ml-1.5 text-[11px] ${
                      isSelected ? 'text-[var(--accent-coral)]' : 'text-[var(--ink-soft)]'
                    }`}
                  >
                    休市
                  </span>
                )}
              </button>
            );
          })}
        </div>
      </div>

      {/* Active Market Content */}
      <div ref={panelRef} role="tabpanel" className="p-4 sm:p-5">
        {active.status === 'closed' ? (
          <div className="flex flex-col items-center justify-center border border-dashed border-[var(--rule-strong)] bg-[var(--paper-canvas)] px-6 py-10 text-center">
            <CalendarOff className="h-6 w-6 text-[var(--ink-muted)]" />
            <div className="font-serif-headline mt-2.5 text-[1.5rem] font-semibold text-[var(--ink-primary)]">
              {active.label}昨日休市
            </div>
            {Boolean(active.missingIndices?.length) && (
              <p className="mt-2 text-[12px] text-[var(--ink-muted)]">
                {active.missingIndices?.join('、')}缺少该交易日可核实的收盘数据。
              </p>
            )}
            <p className="mt-1.5 max-w-lg text-[13.5px] text-[var(--ink-muted)]">
              {active.closedReason || `${formatDateCN(data.asOfDate)}为非交易日，暂无当日收盘数据。`}
            </p>
            {sessionSource && (
              <a className="mt-2 text-sm underline" href={sessionSource} target="_blank"
                rel="noreferrer" title={active.sessionNoteSource?.locator}>
                {active.sessionNoteSource?.label} · 休市安排
              </a>
            )}
          </div>
        ) : (
          <>
            {/* Row 1: 4 Major Indices Strip */}
            <div className={`grid gap-px border border-[var(--rule-hairline)] bg-[var(--rule-hairline)] ${active.indices.length === 3 ? 'grid-cols-1 sm:grid-cols-3' : 'grid-cols-2 lg:grid-cols-4'}`}>
              {active.indices.map((idx) => {
                const isUp = idx.pct >= 0;
                const colorClass = isUp ? 'text-[#b94a38]' : 'text-[#2f7d65]';
                const reference = safeLink(idx.reference?.url || idx.sourceUrl);
                return (
                  <div
                    key={idx.symbol}
                    className="min-w-0 bg-[var(--paper-canvas)] px-2.5 py-3 sm:px-4"
                  >
                    <div className="flex flex-wrap items-baseline justify-between gap-x-2">
                      <span className="text-[13px] font-semibold text-[var(--ink-strong)]">
                        {idx.name}
                      </span>
                      {reference ? (
                        <a className="font-mono-num text-[11px] text-[var(--ink-soft)] underline underline-offset-2"
                          href={reference} title={idx.reference?.locator} aria-label={idx.symbol+' · '+(idx.reference?.label || '收盘数据')}
                          target="_blank" rel="noopener noreferrer">{idx.symbol} ↗</a>
                      ) : (
                        <span className="font-mono-num text-[11px] text-[var(--ink-soft)]">{idx.symbol}</span>
                      )}
                    </div>
                    <div className="font-display mt-1.5 text-[1.5rem] font-semibold leading-tight text-[var(--ink-primary)]">
                      {idx.close}
                    </div>
                    <div
                      className={`mt-1 flex flex-wrap items-center gap-x-1 text-[13px] font-semibold ${colorClass}`}
                    >
                      {isUp ? (
                        <TrendingUp className="h-3.5 w-3.5 shrink-0" />
                      ) : (
                        <TrendingDown className="h-3.5 w-3.5 shrink-0" />
                      )}
                      <span>
                        {isUp ? '+' : ''}
                        {idx.pct.toFixed(2)}%
                      </span>
                      <span className="font-normal text-[12px] opacity-85">({idx.change})</span>
                    </div>
                  </div>
                );
              })}
            </div>

            {/* Row 2: Two-Column Detail — Left: Major Sectors | Right: Intraday / Session News */}
            {(active.key === 'cn' || active.sectors.length > 0 || active.news.length > 0) && (
            <div className="mt-5 grid grid-cols-1 gap-6 lg:grid-cols-12 lg:gap-0">
              {/* Left 5 cols: Major Sector Moves */}
              {active.sectors.length > 0 && <div className="lg:col-span-5 lg:border-r lg:border-[var(--rule-hairline)] lg:pr-6">
                <div className="mb-3 flex items-baseline justify-between border-b border-[var(--rule-hairline)] pb-1.5">
                  <h3 className="text-[13.5px] font-semibold text-[var(--ink-primary)]">
                    主要板块涨跌幅
                  </h3>
                  <span className="text-[11.5px] text-[var(--ink-soft)]">红涨绿跌</span>
                </div>

                <ul className="space-y-2.5">
                  {active.sectors.map((sec) => {
                    const isUp = sec.pct >= 0;
                    const widthPct = Math.max(8, Math.round((Math.abs(sec.pct) / maxAbsSector) * 100));
                    return (
                      <li key={sec.name} className="text-[13px]">
                        <div className="mb-1 flex items-baseline justify-between gap-2">
                          <div className="flex min-w-0 items-baseline gap-2">
                            <span className="truncate font-medium text-[var(--ink-strong)]">
                              {sec.name}
                            </span>
                            {sec.code && (
                              <span className="text-[11px] text-[var(--ink-soft)]">{sec.code}</span>
                            )}
                            {sec.leader && (
                              <span className="truncate text-[11.5px] text-[var(--ink-soft)]">
                                领涨：{sec.leader}
                              </span>
                            )}
                          </div>
                          <span
                            className={`shrink-0 font-semibold ${
                              isUp ? 'text-[#b94a38]' : 'text-[#2f7d65]'
                            }`}
                          >
                            {isUp ? '+' : ''}
                            {sec.pct.toFixed(2)}%
                          </span>
                        </div>
                        <div className="h-1.5 w-full bg-[var(--paper-card)]">
                          <div
                            className="h-full transition-all duration-300"
                            style={{
                              width: `${widthPct}%`,
                              backgroundColor: isUp ? '#b94a38' : '#2f7d65',
                            }}
                          />
                        </div>
                      </li>
                    );
                  })}
                </ul>
              </div>}

              {/* Right 7 cols: Session News & Market Drivers */}
              <div className={active.sectors.length ? 'lg:col-span-7 lg:pl-6' : 'lg:col-span-12'}>
                <div className="mb-3 flex items-baseline justify-between border-b border-[var(--rule-hairline)] pb-1.5">
                  <h3 className="text-[13.5px] font-semibold text-[var(--ink-primary)]">
                    {active.key === 'cn' ? 'A股午评、收评与板块异动' : '昨日盘间与收盘要闻'}
                  </h3>
                  <span className="text-[11.5px] text-[var(--ink-soft)]">
                    {active.english} BRIEF
                  </span>
                </div>

                {active.key === 'cn' && (
                  <div className="flex flex-wrap gap-x-4 text-xs text-[var(--ink-muted)]">
                    {['午评', '收评', '板块异动'].filter(
                      (tag) => !active.news.some((item) => item.tag === tag),
                    ).map((tag) => <span key={tag}>{tag}待核</span>)}
                  </div>
                )}
                {active.news.length > 0 ? (
                  <div className="divide-y divide-[var(--rule-hairline)]">
                    {active.news.map((item, i) => {
                      const matchedMorning = !item.locator && editionId
                        ? matchEditionStoryByNews(item, editionStories)
                        : undefined;
                      const matchedUpdate =
                        !item.locator && !matchedMorning && editionId
                          ? matchEditionStoryByNews(item, updateStories)
                          : undefined;
                      const matchedStory = matchedMorning ?? matchedUpdate;
                      const isUpdateMatch = Boolean(matchedUpdate && !matchedMorning);
                      const matchedStoryHref =
                        matchedStory && editionId && onOpenStory
                          ? storyHref(editionId, matchedStory, isUpdateMatch)
                          : undefined;
                      const standaloneBriefHref =
                        !matchedStoryHref &&
                        editionId &&
                        onOpenMarketNews &&
                        hasReadableMarketNews(item)
                          ? marketNewsHref(editionId, active.key, i)
                          : undefined;
                      const internalHref = matchedStoryHref ?? standaloneBriefHref;
                      const concise = buildConciseAbstract(item.summary, {
                        title: item.title,
                        maxChars: 150,
                        maxSentences: 3,
                      });
                      return (
                        <article
                          key={i}
                          className={`py-3 first:pt-0 last:pb-0${internalHref ? ' wb-stretched-card' : ''}`}
                        >
                          <div className="mb-1 flex items-center gap-2">
                            <span className="shrink-0 border border-[var(--accent-coral)] px-1.5 py-0.5 text-[11px] font-medium text-[var(--accent-coral)]">
                              {item.tag}
                            </span>
                            <h4 className="text-[14.5px] font-semibold leading-snug text-[var(--ink-primary)]">
                              {matchedStoryHref && matchedStory && onOpenStory ? (
                                <a
                                  href={matchedStoryHref}
                                  className="wb-stretched-link transition-colors hover:text-[var(--accent-coral-deep)] hover:underline"
                                  onClick={(e) =>
                                    followStoryLink(e, () =>
                                      onOpenStory(matchedStory, editionId!, isUpdateMatch),
                                    )
                                  }
                                >
                                  {item.title}
                                </a>
                              ) : standaloneBriefHref && onOpenMarketNews && editionId ? (
                                <a
                                  href={standaloneBriefHref}
                                  className="wb-stretched-link transition-colors hover:text-[var(--accent-coral-deep)] hover:underline"
                                  onClick={(e) =>
                                    followStoryLink(e, () =>
                                      onOpenMarketNews(editionId, active.key, i),
                                    )
                                  }
                                >
                                  {item.title}
                                </a>
                              ) : (
                                item.title
                              )}
                            </h4>
                          </div>
                          {concise && (
                            <p className="mt-1 line-clamp-4 text-[13.5px] leading-relaxed text-[var(--ink-body)]">
                              {concise}
                            </p>
                          )}
                          <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[12px]">
                            {matchedStoryHref && (
                              <span
                                className="inline-flex items-center gap-0.5 font-medium text-[var(--ink-strong)]"
                                aria-hidden="true"
                              >
                                <span>同刊报道</span>
                                <ArrowRight className="h-3.5 w-3.5" />
                              </span>
                            )}
                            {standaloneBriefHref && (
                              <span
                                className="inline-flex items-center gap-0.5 font-medium text-[var(--ink-strong)]"
                                aria-hidden="true"
                              >
                                <span>站内摘要</span>
                                <ArrowRight className="h-3.5 w-3.5" />
                              </span>
                            )}
                            {item.publishedAt && <time dateTime={item.publishedAt}>{item.publishedAt.slice(11, 16)}</time>}
                            {safeLink(item.sourceUrl) && (
                              <a
                                href={safeLink(item.sourceUrl)}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="wb-card-control inline-flex items-center gap-0.5 font-medium text-[var(--accent-coral)] hover:underline"
                              >
                                <span>权威出处：{item.sourceLabel}</span>
                                <ArrowUpRight className="h-3.5 w-3.5" />
                              </a>
                            )}
                          </div>
                        </article>
                      );
                    })}
                  </div>
                ) : null}
              </div>
            </div>

            )}
            {/* Footer Attribution */}
            <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-[var(--rule-hairline)] pt-2.5 text-[11.5px] text-[var(--ink-soft)]">
              <span>{active.sourceNote}</span>
              <span>交易日期 {active.tradingDate}</span>
            </div>
          </>
        )}
      </div>
    </section>
  );
}
