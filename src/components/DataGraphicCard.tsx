import { useEffect, useRef } from 'react';
import type { DataGraphic } from '../types/news';
import { animateDataBars } from '../utils/motion';

interface DataGraphicCardProps {
  graphic: DataGraphic;
  compact?: boolean;
}

export function DataGraphicCard({ graphic, compact = false }: DataGraphicCardProps) {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const node = ref.current;
    if (!node || !graphic.bars?.length) return;

    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            animateDataBars(node);
            observer.disconnect();
            break;
          }
        }
      },
      { threshold: 0.2 },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [graphic]);

  const maxBar = graphic.bars ? Math.max(...graphic.bars.map((b) => b.value), 1) : 1;

  return (
    <figure
      ref={ref}
      className={`my-4 border border-[var(--rule-hairline)] bg-[var(--paper-soft)] ${
        compact ? 'p-4' : 'p-5'
      }`}
    >
      {/* Top kicker hairline */}
      <div className="flex items-center justify-between gap-3 border-b border-[var(--rule-hairline)] pb-2">
        <span className="font-mono-num text-[11px] font-medium tracking-[0.12em] uppercase text-[var(--accent-coral)]">
          {graphic.kicker}
        </span>
        <span className="h-[6px] w-[6px] bg-[var(--accent-coral)]" aria-hidden="true" />
      </div>

      {/* Graphic title */}
      <figcaption className="mt-3">
        <div className="font-serif-headline text-[1.0625rem] font-semibold leading-snug text-[var(--ink-primary)]">
          {graphic.title}
        </div>
        {graphic.subtitle && (
          <p className="mt-1 text-[12.5px] leading-relaxed text-[var(--ink-muted)]">
            {graphic.subtitle}
          </p>
        )}
      </figcaption>

      {/* Variant: Horizontal Bar Comparison */}
      {graphic.bars && graphic.bars.length > 0 && (
        <div className="mt-4 space-y-3.5">
          {graphic.bars.map((bar) => {
            const pct = Math.max(12, Math.round((bar.value / maxBar) * 100));
            return (
              <div key={bar.label}>
                <div className="mb-1 flex items-baseline justify-between gap-2 text-[13px]">
                  <span className="text-[var(--ink-strong)]">{bar.label}</span>
                  <span
                    className={`font-mono-num font-medium whitespace-nowrap ${
                      bar.accent ? 'text-[var(--accent-coral)]' : 'text-[var(--ink-primary)]'
                    }`}
                  >
                    {bar.display}
                  </span>
                </div>
                <div className="h-2.5 w-full bg-[var(--paper-card)]">
                  <div
                    className="editorial-bar-fill h-full origin-left"
                    style={{
                      width: `${pct}%`,
                      backgroundColor: bar.accent ? 'var(--accent-coral)' : 'var(--ink-primary)',
                    }}
                  />
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Variant: Key Stats Grid / Timeline Compare */}
      {graphic.stats && graphic.stats.length > 0 && (
        <div
          className={`mt-4 grid gap-px border border-[var(--rule-hairline)] bg-[var(--rule-hairline)] ${
            graphic.stats.length >= 4
              ? 'grid-cols-2'
              : graphic.stats.length === 3
                ? 'grid-cols-1 sm:grid-cols-3'
                : 'grid-cols-2'
          }`}
        >
          {graphic.stats.map((stat) => (
            <div key={stat.label} className="bg-[var(--paper-canvas)] px-3.5 py-3">
              <div className="text-[11.5px] font-medium text-[var(--ink-muted)]">
                {stat.label}
              </div>
              <div
                className={`mt-1.5 font-display text-[1.35rem] leading-snug font-semibold tracking-normal ${
                  stat.highlight ? 'text-[var(--accent-coral)]' : 'text-[var(--ink-primary)]'
                }`}
              >
                {stat.value}
              </div>
              {stat.note && (
                <div className="mt-1 text-[11.5px] leading-snug text-[var(--ink-soft)]">
                  {stat.note}
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      {/* Variant: FX Rates Board */}
      {graphic.rates && graphic.rates.length > 0 && (
        <div className="mt-3.5 overflow-x-auto border-t border-[var(--rule-ink)]">
          <table className="w-full border-collapse text-left text-[13px]">
            <thead>
              <tr className="border-b border-[var(--rule-hairline)] text-[11.5px] text-[var(--ink-muted)]">
                <th className="py-2 font-medium">币种</th>
                <th className="py-2 font-medium">代码</th>
                <th className="py-2 text-right font-medium">中间价</th>
                <th className="py-2 text-right font-medium">报价基准</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--rule-hairline-soft)]">
              {graphic.rates.map((r) => (
                <tr key={r.code} className="hover:bg-[var(--paper-card)]/50">
                  <td className="py-2 font-medium text-[var(--ink-strong)]">{r.pair}</td>
                  <td className="font-mono-num py-2 text-[12px] text-[var(--ink-muted)]">
                    {r.code}
                  </td>
                  <td className="font-mono-num py-2 text-right font-medium text-[var(--ink-primary)]">
                    {r.rate}
                  </td>
                  <td className="py-2 text-right text-[12px] text-[var(--ink-soft)]">{r.unit}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {graphic.footnote && (
        <div className="mt-3 border-t border-[var(--rule-hairline-soft)] pt-2 text-[11.5px] text-[var(--ink-soft)]">
          {graphic.footnote}
        </div>
      )}
    </figure>
  );
}
