import { useId, useMemo, useState, type MouseEvent, type ReactNode } from 'react';
import { ArrowUpRight, Calendar, ChevronDown, ChevronRight, ChevronUp, Clock } from 'lucide-react';
import type {
  AihotHeatPoint,
  AihotStoryDetail,
  StoryMedia,
  WorkbenchEventIndex,
  WorkbenchFeatureEvent,
} from '../types/news';
import { extractBeijingDay, formatBeijingClock, formatFlexibleTime } from '../utils/edition';
import { eventHref, featureHref, findFeatureEvent, isValidFeatureId, safeLink } from '../utils/reading';
import { StickyEventNav, type StickyEventNavItem } from './StickyEventNav';
import { renderInlineNodes } from './AihotPageReader';
import { SafeStoryPhoto, selectEditorialPhoto } from './SafeStoryPhoto';
import '../styles/aihot-reader.css';

export function hasUsableHeatData(heat?: AihotHeatPoint[] | null): boolean {
  if (!Array.isArray(heat) || heat.length < 3) return false;
  let valid = 0;
  for (const pt of heat) {
    if (
      pt &&
      typeof pt.hour === 'string' &&
      Number.isFinite(Date.parse(pt.hour)) &&
      typeof pt.heat === 'number' &&
      Number.isFinite(pt.heat)
    ) {
      valid++;
      if (valid >= 3) return true;
    }
  }
  return false;
}

const HOUR_MS = 3600 * 1000;
const BEIJING_OFFSET_MS = 8 * HOUR_MS;

function followInternal(e: MouseEvent<HTMLAnchorElement>, action: () => void) {
  if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  action();
}

function formatMonthDay(dayIso: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(dayIso);
  if (!m) return dayIso;
  return `${Number(m[2])}月${Number(m[3])}日`;
}

function formatMonthDayTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.valueOf())) return iso;
  const day = extractBeijingDay(iso);
  const clock = formatBeijingClock(iso, true);
  return clock ? `${formatMonthDay(day)} ${clock}` : formatMonthDay(day);
}

function formatRelativeOrDate(iso?: string | null): string {
  if (!iso) return '';
  return formatFlexibleTime(iso);
}

function niceStep(max: number): number {
  const raw = max / 4;
  const pow = 10 ** Math.floor(Math.log10(raw || 1));
  return ([1, 2, 2.5, 5, 10].map((m) => m * pow).find((s) => s >= raw) ?? raw) || 1;
}

type Pt = [number, number];

function curvePath(pts: Pt[]): string {
  if (pts.length === 0) return '';
  if (pts.length === 1) return `M${pts[0][0]},${pts[0][1]}`;
  let d = `M${pts[0][0]},${pts[0][1]}`;
  for (let i = 1; i < pts.length; i++) {
    const prev = pts[i - 1];
    const curr = pts[i];
    const cx = (prev[0] + curr[0]) / 2;
    d += ` C${cx},${prev[1]} ${cx},${curr[1]} ${curr[0]},${curr[1]}`;
  }
  return d;
}

function areaPath(pts: Pt[], bottom: number): string {
  if (pts.length < 2) return '';
  return `${curvePath(pts)} L${pts[pts.length - 1][0]},${bottom} L${pts[0][0]},${bottom} Z`;
}

const HEAT_RANGES = [
  { hours: 24, label: '24 小时' },
  { hours: 72, label: '3 天' },
  { hours: 168, label: '7 天' },
] as const;

function inRange(points: AihotHeatPoint[], hours: number): AihotHeatPoint[] {
  if (!points.length) return [];
  const end = Date.parse(points[points.length - 1].hour);
  return points.filter((p) => Date.parse(p.hour) >= end - hours * HOUR_MS);
}

function distinctRanges(points: AihotHeatPoint[]) {
  const seen = new Set<string>();
  return HEAT_RANGES.filter((r) => {
    const shown = inRange(points, r.hours);
    const key = `${shown.length}:${shown[0]?.hour ?? ''}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

function timeTicks(t0: number, t1: number): Array<{ t: number; label: string; wide: boolean }> {
  const span = (t1 - t0) / HOUR_MS;
  const step = ([1, 2, 3, 6, 12, 24, 48].find((s) => span / s <= 6) ?? 72) * HOUR_MS;
  const out: Array<{ t: number; label: string; wide: boolean }> = [];
  for (let t = Math.ceil((t0 + BEIJING_OFFSET_MS) / step) * step - BEIJING_OFFSET_MS; t <= t1; t += step) {
    const iso = new Date(t).toISOString();
    const clock = formatBeijingClock(iso, true);
    const day = extractBeijingDay(iso);
    out.push({
      t,
      label: clock === '00:00' ? formatMonthDay(day) : clock,
      wide: Math.round((t + BEIJING_OFFSET_MS) / step) % 2 === 1,
    });
  }
  if (out.length <= 4) {
    for (const tick of out) tick.wide = false;
  }
  return out;
}

function StoryHeatChart({ points: all }: { points: AihotHeatPoint[] }) {
  const gradId = `heat-${useId().replace(/[^\w-]/g, '')}`;
  const [active, setActive] = useState<number | null>(null);
  const ranges = useMemo(() => distinctRanges(all), [all]);
  const [hours, setHours] = useState<number>(168);
  const range = ranges.find((r) => r.hours === hours) ?? ranges[ranges.length - 1];
  const points = useMemo(() => inRange(all, range?.hours ?? 168), [all, range]);

  const series = useMemo(() => {
    if (!points.length) return [];
    const byHour = new Map(points.map((p) => [Date.parse(p.hour), p]));
    const start = Date.parse(points[0].hour);
    const end = Date.parse(points[points.length - 1].hour);
    const out: Array<{ t: number; p: AihotHeatPoint | null }> = [];
    for (let t = start; t <= end; t += HOUR_MS) {
      out.push({ t, p: byHour.get(t) ?? null });
    }
    return out;
  }, [points]);

  const geometry = useMemo(() => {
    const seen = series.filter((s) => s.p);
    if (seen.length < 3) return null;
    const last = seen[seen.length - 1];
    const peak = seen.reduce((a, b) => (b.p!.heat > a.p!.heat ? b : a));
    const dayAgo = series.find((s) => s.t === last.t - 24 * HOUR_MS)?.p;
    const change =
      dayAgo && dayAgo.heat > 0
        ? Math.round(((last.p!.heat - dayAgo.heat) / dayAgo.heat) * 100)
        : null;

    const step = niceStep(peak.p!.heat);
    const top = Math.max(step, Math.ceil(peak.p!.heat / step) * step);
    const ticks = Array.from({ length: Math.round(top / step) + 1 }, (_, i) => i * step);
    const t0 = series[0].t;
    const t1 = series[series.length - 1].t;
    const span = Math.max(HOUR_MS, t1 - t0);
    const x = (t: number) => ((t - t0) / span) * 100;
    const y = (v: number) => (1 - v / top) * 100;

    const runs: Pt[][] = [];
    let run: Pt[] = [];
    for (const s of series) {
      if (s.p) run.push([x(s.t), y(s.p.heat)]);
      else if (run.length) {
        runs.push(run);
        run = [];
      }
    }
    if (run.length) runs.push(run);

    return {
      seen,
      last,
      peak,
      change,
      ticks,
      x,
      y,
      line: runs.map(curvePath).join(' '),
      area: runs.map((r) => areaPath(r, 100)).join(' '),
      labels: timeTicks(t0, t1),
    };
  }, [series]);

  if (!geometry) {
    return (
      <p className="mt-3 rounded-[10px] bg-[var(--aihot-bg-sunk)] px-4 py-8 text-center text-[13px] text-[var(--aihot-ink-4)]">
        数据还在积累中，暂时画不出趋势。
      </p>
    );
  }

  const { seen, last, peak, change, ticks, x, y, line, area, labels } = geometry;
  const cur = active !== null ? seen[active] : null;
  const pick = (clientX: number, rect: DOMRect) => {
    const px = ((clientX - rect.left) / rect.width) * 100;
    let best = 0;
    seen.forEach((s, i) => {
      if (Math.abs(x(s.t) - px) < Math.abs(x(seen[best].t) - px)) best = i;
    });
    setActive(best);
  };

  return (
    <div className="mt-3.5">
      <div className="flex flex-col-reverse gap-3 sm:flex-row sm:items-start sm:justify-between">
        <dl className="aihot-heat-stats">
          <div>
            <dt>最新采样</dt>
            <dd>
              <span className="aihot-heat-num">{Math.round(last.p!.heat)}</span>
              <span className="text-[12px] text-[var(--aihot-ink-4)]">
                {formatMonthDayTime(new Date(last.t).toISOString())}
              </span>
            </dd>
          </div>
          <div>
            <dt>最高热度</dt>
            <dd>
              <span className="aihot-heat-num">{Math.round(peak.p!.heat)}</span>
              <span className="text-[12px] text-[var(--aihot-ink-4)]">
                {formatMonthDayTime(new Date(peak.t).toISOString())}
              </span>
            </dd>
          </div>
          <div>
            <dt>近 24 小时变化</dt>
            <dd>
              <span
                className="aihot-heat-num"
                style={{
                  color:
                    change === null
                      ? 'var(--aihot-ink-4)'
                      : change > 0
                        ? 'var(--aihot-hot)'
                        : 'var(--aihot-ink)',
                }}
              >
                {change === null ? '–' : `${change > 0 ? '+' : ''}${change}%`}
              </span>
            </dd>
          </div>
        </dl>

        {ranges.length > 1 && (
          <div className="aihot-variant-tabs self-start" role="tablist" aria-label="时间范围">
            {ranges.map((r) => {
              const isSelected = r.hours === range?.hours;
              return (
                <button
                  key={r.hours}
                  type="button"
                  role="tab"
                  aria-selected={isSelected}
                  onClick={() => {
                    setActive(null);
                    setHours(r.hours);
                  }}
                  className={`aihot-variant-tab border-0 bg-transparent cursor-pointer${isSelected ? ' is-current' : ''}`}
                >
                  {r.label}
                </button>
              );
            })}
          </div>
        )}
      </div>

      <div className="aihot-heat-canvas">
        {ticks.map((v) => (
          <span
            key={v}
            aria-hidden="true"
            className="absolute left-0 w-7 -translate-y-1/2 text-right text-[11px] leading-none text-[var(--aihot-ink-4)]"
            style={{ top: `${y(v)}%` }}
          >
            {v}
          </span>
        ))}
        <div
          className="relative h-full w-full select-none"
          role="img"
          aria-label={`热度走势，${formatMonthDayTime(new Date(last.t).toISOString())} 采样值 ${Math.round(last.p!.heat)}，最高热度 ${Math.round(peak.p!.heat)}`}
          tabIndex={0}
          onKeyDown={(e) => {
            if (e.key === 'ArrowRight') {
              setActive((a) => Math.min(seen.length - 1, a === null ? seen.length - 1 : a + 1));
            } else if (e.key === 'ArrowLeft') {
              setActive((a) => Math.max(0, a === null ? seen.length - 1 : a - 1));
            } else if (e.key === 'Escape') {
              setActive(null);
            } else {
              return;
            }
            e.preventDefault();
          }}
          onPointerMove={(e) => pick(e.clientX, e.currentTarget.getBoundingClientRect())}
          onPointerDown={(e) => pick(e.clientX, e.currentTarget.getBoundingClientRect())}
          onPointerLeave={(e) => e.pointerType === 'mouse' && setActive(null)}
          onBlur={() => setActive(null)}
        >
          <svg
            viewBox="0 0 100 100"
            preserveAspectRatio="none"
            className="absolute inset-0 h-full w-full overflow-visible"
            aria-hidden="true"
          >
            {ticks.map((v) => (
              <line
                key={v}
                x1="0"
                x2="100"
                y1={y(v)}
                y2={y(v)}
                stroke={v === 0 ? 'var(--aihot-line-strong)' : 'var(--aihot-line-soft)'}
                vectorEffect="non-scaling-stroke"
              />
            ))}
          </svg>
          <svg
            viewBox="0 0 100 100"
            preserveAspectRatio="none"
            className="absolute inset-0 h-full w-full overflow-visible"
            style={{ color: 'var(--aihot-accent)' }}
            aria-hidden="true"
          >
            <defs>
              <linearGradient id={gradId} x1="0" x2="0" y1="0" y2="1">
                <stop offset="0" stopColor="currentColor" stopOpacity="0.2" />
                <stop offset="1" stopColor="currentColor" stopOpacity="0" />
              </linearGradient>
            </defs>
            <path d={area} fill={`url(#${gradId})`} />
            <path
              d={line}
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinejoin="round"
              strokeLinecap="round"
              vectorEffect="non-scaling-stroke"
            />
          </svg>

          {cur && (
            <>
              <span
                className="pointer-events-none absolute inset-y-0 w-px -translate-x-1/2"
                style={{ left: `${x(cur.t)}%`, background: 'var(--aihot-line-strong)' }}
              />
              <span
                className="pointer-events-none absolute h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full"
                style={{
                  left: `${x(cur.t)}%`,
                  top: `${y(cur.p!.heat)}%`,
                  background: 'var(--aihot-accent)',
                  boxShadow: '0 0 0 2px #ffffff',
                }}
              />
              <div
                className="pointer-events-none absolute top-0 z-10 whitespace-nowrap rounded-[8px] border bg-white px-2.5 py-1.5 text-[12px] shadow-md"
                style={{
                  borderColor: 'var(--aihot-line)',
                  ...(x(cur.t) > 55
                    ? { right: `calc(${100 - x(cur.t)}% + 10px)` }
                    : { left: `calc(${x(cur.t)}% + 10px)` }),
                }}
              >
                <div className="text-[var(--aihot-ink-4)]">
                  {formatMonthDayTime(new Date(cur.t).toISOString())}
                </div>
                <div className="text-[var(--aihot-ink-2)]">
                  热度 <b className="font-semibold text-[var(--aihot-ink)]">{cur.p!.heat.toFixed(1)}</b>
                  <span className="mx-1 text-[var(--aihot-ink-4)]">·</span>
                  {cur.p!.participants} 位参与者
                </div>
              </div>
            </>
          )}
        </div>
      </div>

      <div className="aihot-heat-xaxis" aria-hidden="true">
        {labels.map(({ t, label, wide }) => {
          const left = x(t);
          return (
            <span
              key={t}
              className={`absolute whitespace-nowrap text-[11px] leading-none text-[var(--aihot-ink-4)] ${
                left < 6 ? '' : left > 94 ? '-translate-x-full' : '-translate-x-1/2'
              } ${wide ? 'max-sm:hidden' : ''}`}
              style={{ left: `${left}%` }}
            >
              {label}
            </span>
          );
        })}
      </div>

      <p className="mt-4 text-[12px] leading-relaxed text-[var(--aihot-ink-4)]">
        曲线仅统计同一批持续追踪的来源，数值可能与实时总热度不同。
      </p>
    </div>
  );
}

export function hasStoryDevelopments(
  story: AihotStoryDetail, articles?: Map<string, string>, primaryId?: string,
): boolean {
  const items = story.developments ?? [];
  if (items.length !== 1) return items.length > 1;
  const article = articles?.get(items[0].representative.id);
  return Boolean(article && article !== primaryId);
}

interface AihotStoryReaderProps {
  story: AihotStoryDetail;
  headingId?: string;
  allEvents: WorkbenchFeatureEvent[];
  reportArticleMap?: Map<string, string>;
  primaryArticleId?: string;
  reportSourceMap?: Map<string, string>;
  eventIndex?: WorkbenchEventIndex | null;
  onOpenFeature: (id: string) => void;
  onOpenEvent?: (eventId: string) => void;
  originalUrl?: string;
  order?: 'desc' | 'asc';
  onOrderChange?: (order: 'desc' | 'asc') => void;
  developmentsExpanded?: boolean;
  onDevelopmentsExpandedChange?: (expanded: boolean) => void;
  warmPaperTheme?: boolean;
  primaryContent?: ReactNode;
  primaryMedia?: StoryMedia;
}

export function AihotStoryReader({
  story,
  headingId = 'feature-detail-heading',
  allEvents,
  reportArticleMap,
  primaryArticleId,
  reportSourceMap,
  eventIndex,
  onOpenFeature,
  onOpenEvent,
  originalUrl,
  order: controlledOrder,
  onOrderChange,
  developmentsExpanded: controlledDevExpanded,
  onDevelopmentsExpandedChange,
  warmPaperTheme = false,
  primaryContent,
  primaryMedia,
}: AihotStoryReaderProps) {
  const [internalOrder, setInternalOrder] = useState<'desc' | 'asc'>('desc');
  const [internalDevExpanded, setInternalDevExpanded] = useState(false);

  const order = controlledOrder ?? internalOrder;
  const setOrder = (next: 'desc' | 'asc') => {
    setInternalOrder(next);
    onOrderChange?.(next);
  };

  const devExpanded = controlledDevExpanded ?? internalDevExpanded;
  const setDevExpanded = (next: boolean) => {
    setInternalDevExpanded(next);
    onDevelopmentsExpandedChange?.(next);
  };

  const statusMeta =
    story.status === 'active'
      ? { label: '持续更新', tone: 'tone-hot' }
      : story.status === 'watching'
        ? { label: '观察中', tone: 'tone-amber' }
        : { label: '历史事件', tone: 'tone-neutral' };

  const hasHeat = useMemo(() => hasUsableHeatData(story.heat), [story.heat]);
  const hasWhyHot = Boolean(
    story.whyHot &&
      (story.whyHot.participants48h > 0 ||
        story.whyHot.newParticipants6h > 0 ||
        story.whyHot.recentReports24h > 0 ||
        story.whyHot.rank != null),
  );

  const developments = useMemo(
    () =>
      [...(story.developments ?? [])].sort((a, b) =>
        order === 'desc'
          ? Date.parse(b.firstReportAt) - Date.parse(a.firstReportAt)
          : Date.parse(a.firstReportAt) - Date.parse(b.firstReportAt),
      ),
    [story.developments, order],
  );
  const hasDevelopments = (!primaryContent && !primaryArticleId) && story.developments?.length === 1 ||
    hasStoryDevelopments(story, reportArticleMap, primaryArticleId);
  const single = developments.length === 1;

  const hasPrimaryContent = Boolean(primaryContent);
  const navItems = useMemo<StickyEventNavItem[]>(() => {
    const list: StickyEventNavItem[] = [
      hasPrimaryContent
        ? {
            key: 'body',
            label: '正文',
            sectionId: 'event-body',
            headingId,
          }
        : {
            key: 'overview',
            label: '事件概览',
            sectionId: 'event-overview',
            headingId: 'event-overview-heading',
          },
    ];
    if (hasDevelopments) {
      list.push({
        key: 'developments',
        label: '事件进展',
        sectionId: 'event-developments',
        headingId: 'event-developments-heading',
      });
    }
    if (hasHeat) {
      list.push({
        key: 'heat',
        label: '热度走势',
        sectionId: 'event-heat',
        headingId: 'event-heat-heading',
      });
    }
    return list;
  }, [hasHeat, hasDevelopments, hasPrimaryContent, headingId]);

  const hasDigestInline = Array.isArray(story.digestInline) && story.digestInline.length > 0;
  const overview =
    story.digest || hasDigestInline
      ? {
          label: 'AI 综述',
          text: story.digest ?? '',
          inlineNodes: hasDigestInline ? story.digestInline : undefined,
          note: story.digestUpdatedAt
            ? `AI 根据报道生成 · ${formatRelativeOrDate(story.digestUpdatedAt)}更新`
            : 'AI 根据报道生成',
        }
      : story.summary
        ? { label: '事件摘要', text: story.summary, inlineNodes: undefined, note: null }
        : story.excerpt
          ? {
              label: '报道摘要',
              text: story.excerpt.text,
              inlineNodes: undefined,
              note: `摘自 ${story.excerpt.sourceName}`,
            }
          : null;

  const storyOriginHref =
    safeLink(originalUrl) || `https://aihot.news/story/${encodeURIComponent(story.publicId)}`;

  const storyOriginHost = new URL(storyOriginHref).hostname;
  const storyOriginIsAihot = storyOriginHost === 'aihot.news' || storyOriginHost === 'www.aihot.news';

  const hasOfficialReports = Boolean(story.officialReports && story.officialReports.length > 0);
  const hasTopics = Boolean(story.topics && story.topics.length > 0);
  const hasAsideContent = Boolean(hasWhyHot || hasOfficialReports || hasTopics);

  const fallbackLeadPhoto = !hasPrimaryContent ? selectEditorialPhoto(primaryMedia, 'detail') : undefined;

  const renderItemLink = (itemId: string, text: string, className: string, withChevron = false) => {
    const mappedArticleId = reportArticleMap?.get(itemId);
    const matched =
      findFeatureEvent(allEvents, `aihot-item-${itemId}`) ??
      findFeatureEvent(allEvents, `company-item-${itemId}`);
    const targetArticleId = mappedArticleId ||
      (!reportSourceMap?.has(itemId) && matched?.hasReaderFile && (matched.selectedPage || matched.fullTextStatus === 'complete')
        ? matched.id : undefined);
    if (targetArticleId) {
      return (
        <a
          href={featureHref(targetArticleId)}
          onClick={(e) => followInternal(e, () => onOpenFeature(targetArticleId))}
          className={className}
        >
          {text}
          {withChevron && <ChevronRight size={14} className="ml-0.5 inline -translate-y-px" aria-hidden="true" />}
        </a>
      );
    }
    const directSourceHref = safeLink(reportSourceMap?.get(itemId));
    return (
      <a
        href={directSourceHref || `https://aihot.news/items/${encodeURIComponent(itemId)}`}
        target="_blank"
        rel="noopener noreferrer"
        className={className}
      >
        {text} <span className="whitespace-nowrap text-[12px] font-normal text-[var(--aihot-ink-4)]">来源 ↗</span>
      </a>
    );
  };

  const latestDevPreview = story.developments?.[0];

  return (
    <div className={`aihot-reader-root${warmPaperTheme ? ' wb-event-surface' : ''}`}>
      <div className={`aihot-story-wrap${hasAsideContent ? '' : ' is-single-col'}`}>
        {!hasPrimaryContent && (
          <header className="aihot-story-header">
            <div className="aihot-story-kicker">
              {story.status !== 'settled' && <span>热点事件</span>}
              <span className={`aihot-status-badge ${statusMeta.tone}`}>{statusMeta.label}</span>
            </div>

            <h1 id={headingId} tabIndex={-1} className="aihot-story-title">
              {story.title}
            </h1>

            <div className="aihot-story-stats">
              {story.firstReportAt && (
                <span className="aihot-story-stat">
                  <Calendar size={15} className="text-[var(--aihot-ink-4)]" aria-hidden="true" />
                  <b>
                    <time dateTime={story.firstReportAt}>
                      {formatMonthDay(extractBeijingDay(story.firstReportAt))}
                    </time>
                  </b>
                  首报
                </span>
              )}
              {story.latestAt && (
                <span className="aihot-story-stat">
                  <Clock size={15} className="text-[var(--aihot-ink-4)]" aria-hidden="true" />
                  <span>{formatRelativeOrDate(story.latestAt)}更新</span>
                </span>
              )}
              <a
                href={storyOriginHref}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 font-medium text-[var(--aihot-accent)] hover:underline"
              >
                <span>{storyOriginIsAihot ? 'AIHOT 原专题' : '查看原文'}</span>
                <ArrowUpRight size={14} aria-hidden="true" />
              </a>
            </div>
          </header>
        )}

        <StickyEventNav items={navItems} />

        <div className={`aihot-story-grid${hasAsideContent ? '' : ' is-single-col'}`}>
          <div className="aihot-story-col">
            {hasPrimaryContent ? (
              <section id="event-body" className="wb-event-primary-section">
                {primaryContent}
              </section>
            ) : (
              <section id="event-overview" className="aihot-card" aria-labelledby="event-overview-heading">
                <div className="aihot-card-head">
                  <h2 id="event-overview-heading" tabIndex={-1} className="aihot-card-title">
                    事件概览
                  </h2>
                  {overview?.label && <span className="aihot-card-right">{overview.label}</span>}
                </div>
                {fallbackLeadPhoto && (
                  <div className="mt-4">
                    <SafeStoryPhoto
                      photo={fallbackLeadPhoto}
                      className={
                        fallbackLeadPhoto.aspect === 'portrait' ||
                        fallbackLeadPhoto.editorialValue?.placement === 'small'
                          ? 'max-w-sm'
                          : ''
                      }
                      priority
                    />
                  </div>
                )}
                {overview ? (
                  <>
                    <p className="aihot-story-digest">
                      {overview.inlineNodes
                        ? renderInlineNodes(overview.inlineNodes, 'digest', { allEvents, onOpenFeature })
                        : overview.text}
                    </p>
                    {overview.note && (
                      <p className="mt-2 text-[12px] text-[var(--aihot-ink-4)]">{overview.note}</p>
                    )}
                  </>
                ) : (
                  <p className="mt-3 text-[13.5px] text-[var(--aihot-ink-4)]">
                    暂未提供事件综述，请查看下方进展或前往原来源阅读。
                  </p>
                )}

                {story.latest && (
                  <div className="aihot-story-latest">
                    <div className="flex items-center gap-2.5 text-[12px]">
                      <span className="font-semibold text-[var(--aihot-ink)]">最新进展</span>
                      {story.latestAt && (
                        <span className="text-[var(--aihot-ink-4)]">
                          {formatMonthDayTime(story.latestAt)}
                        </span>
                      )}
                    </div>
                    {story.latestReport?.id ? (
                      renderItemLink(
                        story.latestReport.id,
                        story.latest,
                        'mt-1.5 inline-block text-[14px] leading-[1.7] text-[var(--aihot-ink-2)] no-underline hover:text-[var(--aihot-accent)]',
                        true,
                      )
                    ) : (
                      <p className="mt-1.5 text-[14px] leading-[1.7] text-[var(--aihot-ink-2)]">
                        {story.latest}
                      </p>
                    )}
                  </div>
                )}
              </section>
            )}

            {/* One independently readable report is directly accessible. Longer lists can expand. */}
            {hasDevelopments && (
              <section
                id="event-developments"
                className="aihot-card"
                aria-labelledby="event-developments-heading"
              >
                <div className="aihot-card-head">
                  <div>
                    <h2 id="event-developments-heading" tabIndex={-1} className="aihot-card-title">
                      事件进展
                    </h2>
                    {!single && <p className="aihot-card-sub">{developments.length} 个进展</p>}
                  </div>
                  {!single && <div className="flex flex-wrap items-center gap-2">
                    {devExpanded && (
                      <select
                        className="aihot-select"
                        value={order}
                        onChange={(e) => setOrder(e.target.value as 'desc' | 'asc')}
                        aria-label="事件进展排序"
                      >
                        <option value="desc">最新在前</option>
                        <option value="asc">最早在前</option>
                      </select>
                    )}
                    <button
                      type="button"
                      aria-expanded={devExpanded}
                      onClick={() => setDevExpanded(!devExpanded)}
                      className="wb-dev-toggle-btn"
                    >
                      <span>{devExpanded ? '收起进展' : `展开全部 ${developments.length} 个进展`}</span>
                      {devExpanded ? (
                        <ChevronUp size={14} aria-hidden="true" />
                      ) : (
                        <ChevronDown size={14} aria-hidden="true" />
                      )}
                    </button>
                  </div>}
                </div>

                {!single && !devExpanded && latestDevPreview && (
                  <div className="wb-dev-collapsed-preview">
                    <span className="wb-dev-collapsed-badge">最新</span>
                    <span className="text-[12px] text-[var(--aihot-ink-4)]">
                      {formatMonthDayTime(latestDevPreview.firstReportAt)}
                    </span>
                    {renderItemLink(
                      latestDevPreview.representative.id,
                      latestDevPreview.title,
                      'min-w-0 flex-1 text-[13.5px] font-medium leading-snug text-[var(--aihot-ink-2)] hover:text-[var(--aihot-accent)]',
                      true,
                    )}
                  </div>
                )}

                {(single || devExpanded) && (
                  <ol className="aihot-dev-list">
                    {developments.map((d) => {
                      const isLatest = d.factId === story.developments[0]?.factId;
                      return (
                        <li key={d.factId} className="aihot-dev-item">
                          <span
                            className={`aihot-dev-dot${isLatest ? ' is-latest' : ''}`}
                            aria-hidden="true"
                          />
                          <div className="text-[12px] text-[var(--aihot-ink-4)]">
                            {formatMonthDayTime(d.firstReportAt)}
                          </div>
                          {renderItemLink(
                            d.representative.id,
                            single ? d.representative.title : d.title,
                            'mt-0.5 block text-[15px] font-semibold leading-snug text-[var(--aihot-ink)] no-underline hover:text-[var(--aihot-accent)]',
                          )}
                          <div className="mt-0.5 truncate text-[12.5px] text-[var(--aihot-ink-4)]">
                            {d.representative.source.name}{!single && <>：{d.representative.title}</>}
                          </div>
                        </li>
                      );
                    })}
                  </ol>
                )}
              </section>
            )}

            {/* Heat Chart — strictly rendered only when real usable heat samples exist */}
            {hasHeat && (
              <section id="event-heat" className="aihot-card" aria-labelledby="event-heat-heading">
                <h2 id="event-heat-heading" tabIndex={-1} className="aihot-card-title">
                  本事件热度走势
                </h2>
                <StoryHeatChart points={story.heat ?? []} />
              </section>
            )}

            {/* Related Stories */}
            {story.related.length > 0 && (
              <section className="aihot-card" aria-labelledby="story-related-heading">
                <h2 id="story-related-heading" className="aihot-card-title">
                  相关事件
                </h2>
                <ul className="mt-2 divide-y divide-[var(--aihot-line-soft)] list-none p-0">
                  {story.related.map((rel) => {
                    const candidateId = `aihot-${rel.publicId}`;
                    const mappedEventId = eventIndex?.features?.[candidateId];
                    const hasMappedEvent = Boolean(
                      mappedEventId && isValidFeatureId(mappedEventId) && onOpenEvent,
                    );
                    const matched = !hasMappedEvent
                      ? findFeatureEvent(allEvents, candidateId)
                      : undefined;
                    const href = hasMappedEvent
                      ? eventHref(mappedEventId!)
                      : matched
                        ? featureHref(matched.id)
                        : `https://aihot.news/story/${encodeURIComponent(rel.publicId)}`;
                    const handleClick = hasMappedEvent
                      ? (e: MouseEvent<HTMLAnchorElement>) =>
                          followInternal(e, () => onOpenEvent!(mappedEventId!))
                      : matched
                        ? (e: MouseEvent<HTMLAnchorElement>) =>
                            followInternal(e, () => onOpenFeature(matched.id))
                        : undefined;
                    const isInternal = Boolean(handleClick);
                    return (
                      <li key={rel.publicId}>
                        <a
                          href={href}
                          onClick={handleClick}
                          target={isInternal ? undefined : '_blank'}
                          rel={isInternal ? undefined : 'noopener noreferrer'}
                          className="group flex items-baseline gap-3 py-3 no-underline"
                        >
                          {rel.relation === 'storyline' && (
                            <span className="shrink-0 text-[12px] text-[var(--aihot-ink-4)]">
                              同一故事线
                            </span>
                          )}
                          <span className="min-w-0 flex-1 text-[14.5px] font-medium text-[var(--aihot-ink-2)] group-hover:text-[var(--aihot-accent)]">
                            {rel.title}
                          </span>
                          <ChevronRight
                            size={14}
                            className="shrink-0 self-center text-[var(--aihot-ink-4)]"
                            aria-hidden="true"
                          />
                        </a>
                      </li>
                    );
                  })}
                </ul>
              </section>
            )}
          </div>

          {hasAsideContent && (
            <aside className="aihot-story-aside" aria-label="事件信息">
              {hasWhyHot && story.whyHot && (
                <section className="aihot-rail-card">
                  <h2 className="aihot-rail-card-title">为什么热</h2>
                  <p className="mt-2 text-[12.5px] leading-[1.75] text-[var(--aihot-ink-3)]">
                    过去 48 小时，有{' '}
                    <b className="font-semibold text-[var(--aihot-ink)]">
                      {story.whyHot.participants48h}
                    </b>{' '}
                    个账号或机构报道、讨论了这件事，最近 6 小时新增{' '}
                    <b className="font-semibold text-[var(--aihot-ink)]">
                      {story.whyHot.newParticipants6h}
                    </b>{' '}
                    个。
                  </p>
                  {story.whyHot.observationComplete === false && (
                    <p className="mt-2 text-[12px] leading-relaxed text-[var(--aihot-ink-4)]">
                      部分来源近期更新不完整，实际讨论范围可能更大。
                    </p>
                  )}
                  <p className="mt-2 text-[12px] text-[var(--aihot-ink-4)]">
                    <span>{story.whyHot.recentReports24h}</span> 篇近期报道
                    {story.whyHot.rank ? (
                      <>
                        <span className="mx-1">·</span>
                        <span className="text-[var(--aihot-accent)]">
                          热点榜第 {story.whyHot.rank} 名
                        </span>
                      </>
                    ) : null}
                  </p>
                </section>
              )}

              {hasOfficialReports && (
                <section className="aihot-rail-card">
                  <div className="flex items-baseline justify-between gap-2">
                    <h2 className="aihot-rail-card-title">官方一手</h2>
                    <span className="text-[11.5px] text-[var(--aihot-ink-4)]">
                      {story.officialReports.length} 篇
                    </span>
                  </div>
                  <p className="mt-1 text-[12px] text-[var(--aihot-ink-4)]">直接了解当事方的说法</p>
                  <ul className="mt-1 divide-y divide-[var(--aihot-line-soft)] list-none p-0">
                    {story.officialReports.slice(0, 5).map((r) => (
                      <li key={r.id} className="py-3">
                        <div className="truncate text-[11.5px] text-[var(--aihot-ink-4)]">
                          {r.source.name}
                        </div>
                        {renderItemLink(
                          r.id,
                          r.title,
                          'mt-1 block text-[13.5px] font-semibold leading-[1.6] text-[var(--aihot-ink)] no-underline hover:text-[var(--aihot-accent)]',
                          true,
                        )}
                      </li>
                    ))}
                  </ul>
                </section>
              )}

              {hasTopics && (
                <section className="aihot-rail-card">
                  <h2 className="aihot-rail-card-title">主题</h2>
                  <div className="aihot-topics-list mt-2.5">
                    {story.topics.map((topic) => (
                      <a
                        key={topic.slug}
                        href={`https://aihot.news/topics/${encodeURIComponent(topic.slug)}`}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="aihot-chip"
                      >
                        {topic.name}
                      </a>
                    ))}
                  </div>
                </section>
              )}
            </aside>
          )}
        </div>
      </div>
    </div>
  );
}
