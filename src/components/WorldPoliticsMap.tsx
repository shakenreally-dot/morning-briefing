import { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowDown, ArrowUpRight, Compass, Globe2, MapPin } from 'lucide-react';
import { geoGraticule10, geoNaturalEarth1, geoPath } from 'd3-geo';
import { feature } from 'topojson-client';
import type { Feature, FeatureCollection, Geometry } from 'geojson';
import type { GeometryCollection, Topology } from 'topojson-specification';
import worldAtlasRaw from 'world-atlas/countries-110m.json';
import { animate } from 'animejs';
import type { Story } from '../types/news';
import { extractLeadSentence, formatStoryTime } from '../utils/edition';
import {
  clusterStoriesByLocation,
  formatCoordinates,
  type MapCluster,
  type MapTheater,
} from '../utils/geo';
import { EASE_EDITORIAL, prefersReducedMotion } from '../utils/motion';
import { ImportanceBadge } from './ImportanceBadge';

interface WorldPoliticsMapProps {
  stories: Story[];
  readIds: Set<string>;
  onJumpToStory: (story: Story) => void;
}

interface CountryProps {
  name?: string;
}

type CountryFeature = Feature<Geometry, CountryProps> & { id?: string | number };

interface ViewBoxTuple {
  x: number;
  y: number;
  w: number;
  h: number;
}

interface PlacedMarker {
  cluster: MapCluster;
  trueX: number;
  trueY: number;
  pinX: number;
  pinY: number;
  displaced: boolean;
  labelX: number;
  labelY: number;
  labelW: number;
  labelH: number;
  labelAnchor: 'left' | 'right' | 'center';
}

const MAP_W = 960;
const MAP_H = 468;
const ASPECT = MAP_W / MAP_H;

const THEATER_TABS: Array<{ key: MapTheater; label: string }> = [
  { key: 'world', label: '全球视图' },
  { key: 'europe', label: '欧洲' },
  { key: 'asia-me', label: '亚太·中东' },
  { key: 'americas-africa', label: '美洲·非洲' },
];

// Build land polygons once at module load (excluding Antarctica ISO '010' for clean editorial framing)
const worldTopology = worldAtlasRaw as unknown as Topology<{
  countries: GeometryCollection<CountryProps>;
}>;

const rawCountries = feature(
  worldTopology,
  worldTopology.objects.countries,
) as unknown as FeatureCollection<Geometry, CountryProps>;

const COUNTRY_FEATURES: CountryFeature[] = (rawCountries.features as CountryFeature[]).filter(
  (f) => String(f.id ?? '').padStart(3, '0') !== '010',
);

const FILTERED_WORLD: FeatureCollection<Geometry, CountryProps> = {
  type: 'FeatureCollection',
  features: COUNTRY_FEATURES,
};

const PROJECTION = geoNaturalEarth1().fitExtent(
  [
    [20, 18],
    [MAP_W - 20, MAP_H - 18],
  ],
  FILTERED_WORLD,
);

const PATH_GEN = geoPath(PROJECTION);
const GRATICULE_PATH = PATH_GEN(geoGraticule10()) || '';

const COUNTRY_PATHS = COUNTRY_FEATURES.map((f, idx) => ({
  key: `${f.id ?? idx}`,
  iso: String(f.id ?? '').padStart(3, '0'),
  name: f.properties?.name ?? '',
  d: PATH_GEN(f) || '',
})).filter((c) => c.d.length > 0);

function makeViewBoxForBounds(
  minLon: number,
  maxLat: number,
  maxLon: number,
  minLat: number,
): ViewBoxTuple {
  const tl = PROJECTION([minLon, maxLat]) ?? [0, 0];
  const br = PROJECTION([maxLon, minLat]) ?? [MAP_W, MAP_H];
  const cx = (tl[0] + br[0]) / 2;
  const cy = (tl[1] + br[1]) / 2;
  let w = Math.max(180, Math.abs(br[0] - tl[0]));
  let h = Math.max(100, Math.abs(br[1] - tl[1]));
  if (w / h > ASPECT) {
    h = w / ASPECT;
  } else {
    w = h * ASPECT;
  }
  const x = Math.max(0, Math.min(MAP_W - w, cx - w / 2));
  const y = Math.max(0, Math.min(MAP_H - h, cy - h / 2));
  return { x, y, w, h };
}

const THEATER_VIEWBOXES: Record<MapTheater, ViewBoxTuple> = {
  world: { x: 0, y: 0, w: MAP_W, h: MAP_H },
  europe: makeViewBoxForBounds(-16, 65, 42, 33),
  'asia-me': makeViewBoxForBounds(30, 56, 146, -12),
  'americas-africa': makeViewBoxForBounds(-128, 56, 56, -38),
};

interface Rect {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}

function rectsOverlap(a: Rect, b: Rect, pad = 0): boolean {
  return !(
    a.x2 + pad <= b.x1 ||
    b.x2 + pad <= a.x1 ||
    a.y2 + pad <= b.y1 ||
    b.y2 + pad <= a.y1
  );
}

/**
 * Computes pin repulsion (so close European cities like The Hague & Brussels never stack
 * invisibly on top of each other) plus collision-avoiding editorial map callout labels.
 */
function layoutMarkers(
  clusters: MapCluster[],
  activeKey: string | null,
  vb: ViewBoxTuple,
): PlacedMarker[] {
  const s = vb.w / MAP_W; // scale factor relative to full world view

  const nodes = clusters.map((cluster) => {
    const pt = PROJECTION([cluster.location.lon, cluster.location.lat]) ?? [MAP_W / 2, MAP_H / 2];
    return {
      cluster,
      trueX: pt[0],
      trueY: pt[1],
      pinX: pt[0],
      pinY: pt[1],
    };
  });

  // Gentle deterministic pairwise separation for pins within 18*s units
  const minDist = 18.5 * s;
  for (let iter = 0; iter < 14; iter++) {
    for (let i = 0; i < nodes.length; i++) {
      for (let j = i + 1; j < nodes.length; j++) {
        const a = nodes[i];
        const b = nodes[j];
        let dx = b.pinX - a.pinX;
        let dy = b.pinY - a.pinY;
        const dist = Math.hypot(dx, dy);
        if (dist < minDist) {
          if (dist < 0.01) {
            dx = 0.7;
            dy = 0.7;
          } else {
            dx /= dist;
            dy /= dist;
          }
          const push = (minDist - dist) * 0.56;
          a.pinX -= dx * push;
          a.pinY -= dy * push;
          b.pinX += dx * push;
          b.pinY += dy * push;
        }
      }
    }
  }

  // Clamp displaced pins cleanly inside map bounds
  const margin = 14 * s;
  for (const n of nodes) {
    n.pinX = Math.max(margin, Math.min(MAP_W - margin, n.pinX));
    n.pinY = Math.max(margin, Math.min(MAP_H - margin, n.pinY));
  }

  // Reserve pin discs as obstacles for label placement
  const pinRadius = 9.5 * s;
  const occupied: Rect[] = nodes.map((n) => ({
    x1: n.pinX - pinRadius,
    y1: n.pinY - pinRadius,
    x2: n.pinX + pinRadius,
    y2: n.pinY + pinRadius,
  }));

  // Prioritize active marker first, then feature clusters
  const order = nodes
    .map((n, idx) => ({ n, idx }))
    .sort((a, b) => {
      const aAct = a.n.cluster.key === activeKey ? 1 : 0;
      const bAct = b.n.cluster.key === activeKey ? 1 : 0;
      if (bAct !== aAct) return bAct - aAct;
      return a.idx - b.idx;
    });

  const placedByIndex: PlacedMarker[] = new Array(nodes.length);
  const labelH = 16.5 * s;
  const padGap = 2.5 * s;
  const offset = 10.5 * s;

  for (const { n, idx } of order) {
    const labelText = n.cluster.location.name;
    const estChars = [...labelText].reduce((acc, ch) => acc + (ch.charCodeAt(0) > 255 ? 1 : 0.6), 0);
    const labelW = Math.max(32, estChars * 9.8 + 11) * s;

    const candidates: Array<{
      x: number;
      y: number;
      anchor: 'left' | 'right' | 'center';
    }> = [
      // Right
      { x: n.pinX + offset, y: n.pinY - labelH / 2, anchor: 'left' },
      // Left
      { x: n.pinX - offset - labelW, y: n.pinY - labelH / 2, anchor: 'right' },
      // Top-right
      { x: n.pinX + offset * 0.75, y: n.pinY - offset * 0.75 - labelH, anchor: 'left' },
      // Bottom-right
      { x: n.pinX + offset * 0.75, y: n.pinY + offset * 0.75, anchor: 'left' },
      // Top-left
      { x: n.pinX - offset * 0.75 - labelW, y: n.pinY - offset * 0.75 - labelH, anchor: 'right' },
      // Bottom-left
      { x: n.pinX - offset * 0.75 - labelW, y: n.pinY + offset * 0.75, anchor: 'right' },
      // Directly above
      { x: n.pinX - labelW / 2, y: n.pinY - offset - labelH, anchor: 'center' },
      // Directly below
      { x: n.pinX - labelW / 2, y: n.pinY + offset, anchor: 'center' },
    ];

    let chosen = candidates[0];
    let bestScore = Number.POSITIVE_INFINITY;

    for (let cIdx = 0; cIdx < candidates.length; cIdx++) {
      const c = candidates[cIdx];
      const box: Rect = {
        x1: c.x,
        y1: c.y,
        x2: c.x + labelW,
        y2: c.y + labelH,
      };
      let penalty = cIdx * 0.15; // slight preference for right/left canonical slots
      if (box.x1 < vb.x + 6 * s || box.x2 > vb.x + vb.w - 6 * s) penalty += 18;
      if (box.y1 < vb.y + 6 * s || box.y2 > vb.y + vb.h - 6 * s) penalty += 18;

      for (const occ of occupied) {
        if (rectsOverlap(box, occ, padGap)) {
          penalty += 12;
        }
      }
      if (penalty < bestScore) {
        bestScore = penalty;
        chosen = c;
      }
      if (penalty < 0.2) break;
    }

    occupied.push({
      x1: chosen.x,
      y1: chosen.y,
      x2: chosen.x + labelW,
      y2: chosen.y + labelH,
    });

    placedByIndex[idx] = {
      cluster: n.cluster,
      trueX: n.trueX,
      trueY: n.trueY,
      pinX: n.pinX,
      pinY: n.pinY,
      displaced: Math.hypot(n.pinX - n.trueX, n.pinY - n.trueY) > 2.5 * s,
      labelX: chosen.x,
      labelY: chosen.y,
      labelW,
      labelH,
      labelAnchor: chosen.anchor,
    };
  }

  return placedByIndex;
}

export function WorldPoliticsMap({
  stories,
  readIds,
  onJumpToStory,
}: WorldPoliticsMapProps) {
  const clusters = useMemo(() => clusterStoriesByLocation(stories), [stories]);
  const [selectedKey, setSelectedKey] = useState<string | null>(() => clusters[0]?.key ?? null);
  const [theater, setTheater] = useState<MapTheater>('world');
  const [viewBox, setViewBox] = useState<ViewBoxTuple>(THEATER_VIEWBOXES.world);
  const viewBoxRef = useRef<ViewBoxTuple>(THEATER_VIEWBOXES.world);
  const rafRef = useRef<number | null>(null);
  const cardRef = useRef<HTMLDivElement>(null);

  // Reset selected cluster whenever issue / filter changes and previous key disappears
  useEffect(() => {
    if (!clusters.length) {
      setSelectedKey(null);
      return;
    }
    setSelectedKey((prev) =>
      prev && clusters.some((c) => c.key === prev) ? prev : clusters[0].key,
    );
  }, [clusters]);

  // Smooth SVG viewBox interpolation when switching map theaters
  useEffect(() => {
    const target = THEATER_VIEWBOXES[theater];
    if (rafRef.current) cancelAnimationFrame(rafRef.current);

    if (prefersReducedMotion()) {
      viewBoxRef.current = target;
      setViewBox(target);
      return;
    }

    const from = { ...viewBoxRef.current };
    const start = performance.now();
    const duration = 320;

    const tick = (now: number) => {
      const t = Math.min(1, (now - start) / duration);
      const eased = 1 - Math.pow(1 - t, 3);
      const next: ViewBoxTuple = {
        x: from.x + (target.x - from.x) * eased,
        y: from.y + (target.y - from.y) * eased,
        w: from.w + (target.w - from.w) * eased,
        h: from.h + (target.h - from.h) * eased,
      };
      viewBoxRef.current = next;
      setViewBox(next);
      if (t < 1) {
        rafRef.current = requestAnimationFrame(tick);
      }
    };

    rafRef.current = requestAnimationFrame(tick);
    return () => {
      if (rafRef.current) cancelAnimationFrame(rafRef.current);
    };
  }, [theater]);

  const activeCluster = useMemo(
    () => clusters.find((c) => c.key === selectedKey) ?? clusters[0] ?? null,
    [clusters, selectedKey],
  );

  // Subtle OpenMotion fade-settle on the right-hand dispatch panel when active region changes
  useEffect(() => {
    const el = cardRef.current;
    if (!el || !activeCluster || prefersReducedMotion()) return;
    animate(el, {
      opacity: [0.42, 1],
      translateY: [6, 0],
      duration: 210,
      ease: EASE_EDITORIAL,
      onComplete: () => {
        el.style.opacity = '';
        el.style.transform = '';
      },
    });
  }, [activeCluster?.key]);

  const isoToCluster = useMemo(() => {
    const map = new Map<string, MapCluster>();
    for (const c of clusters) {
      if (c.location.isoNumeric && !map.has(c.location.isoNumeric)) {
        map.set(c.location.isoNumeric, c);
      }
    }
    return map;
  }, [clusters]);

  const placedMarkers = useMemo(
    () => layoutMarkers(clusters, activeCluster?.key ?? null, viewBox),
    [clusters, activeCluster?.key, viewBox],
  );

  // Render active marker last so its callout tag always floats cleanly above neighbors
  const orderedMarkers = useMemo(() => {
    return [...placedMarkers].sort((a, b) => {
      const aAct = a.cluster.key === activeCluster?.key ? 1 : 0;
      const bAct = b.cluster.key === activeCluster?.key ? 1 : 0;
      return aAct - bAct;
    });
  }, [placedMarkers, activeCluster?.key]);

  if (!stories.length || !activeCluster) return null;

  const s = viewBox.w / MAP_W;
  const activeIso = activeCluster.location.isoNumeric;

  return (
    <section
      aria-label="国际与时政世界地图标注"
      className="mb-8 border border-[var(--rule-ink)] bg-[var(--paper-soft)]/70"
    >
      {/* Top Bar: Masthead Kicker + Theater Focus Toggle */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--rule-ink)] bg-[var(--paper-canvas)] px-4 py-3 sm:px-5">
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <span className="inline-flex items-center gap-1.5 font-mono-num text-[11.5px] font-semibold tracking-[0.12em] uppercase text-[var(--accent-coral)]">
            <Globe2 className="h-3.5 w-3.5" />
            WORLD DISPATCH MAP · 国际时政地理标注
          </span>
          <span className="font-mono-num text-[12.5px] text-[var(--ink-muted)]">
            本期标注 <strong className="font-semibold text-[var(--ink-primary)]">{clusters.length}</strong>{' '}
            处地区 · 共 <strong className="font-semibold text-[var(--ink-primary)]">{stories.length}</strong>{' '}
            篇报道
          </span>
        </div>

        {/* Theater View Switcher */}
        <div
          className="inline-flex flex-wrap border border-[var(--rule-ink)] bg-[var(--paper-soft)] p-0.5"
          role="tablist"
          aria-label="切换世界地图区域视角"
        >
          {THEATER_TABS.map((tab) => {
            const active = theater === tab.key;
            return (
              <button
                key={tab.key}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setTheater(tab.key)}
                className={`px-3 py-1 text-[12.5px] transition-colors ${
                  active
                    ? 'bg-[var(--ink-primary)] font-semibold text-[var(--on-dark)]'
                    : 'text-[var(--ink-strong)] hover:bg-[var(--paper-card)] hover:text-[var(--ink-primary)]'
                }`}
              >
                {tab.label}
              </button>
            );
          })}
        </div>
      </div>

      {/* Main 12-Col Body: Left 8 Cols Vector Map | Right 4 Cols Selected Location Dispatch */}
      <div className="grid grid-cols-1 lg:grid-cols-12">
        {/* Vector Editorial World Map */}
        <div className="relative bg-[#f7f4ec] lg:col-span-8">
          <svg
            viewBox={`${viewBox.x.toFixed(1)} ${viewBox.y.toFixed(1)} ${viewBox.w.toFixed(1)} ${viewBox.h.toFixed(1)}`}
            className="block h-auto w-full select-none"
            role="img"
            aria-label="国际与时政新闻世界地图，点击红色标注点可查看对应地区报道"
          >
            {/* Warm-paper ocean backdrop */}
            <rect x={0} y={0} width={MAP_W} height={MAP_H} fill="#f7f4ec" />

            {/* Faint cartographic graticule */}
            <path
              d={GRATICULE_PATH}
              fill="none"
              stroke="#e6dfd4"
              strokeWidth={0.6 * s}
              strokeDasharray={`${2.2 * s} ${2.2 * s}`}
            />

            {/* Country Polygons */}
            <g>
              {COUNTRY_PATHS.map((country) => {
                const matchedCluster = isoToCluster.get(country.iso);
                const isActiveCountry = Boolean(activeIso && country.iso === activeIso);
                const fill = isActiveCountry
                  ? 'rgba(204, 120, 92, 0.32)'
                  : matchedCluster
                    ? '#e2d2be'
                    : '#ece6da';
                const stroke = isActiveCountry
                  ? '#cc785c'
                  : matchedCluster
                    ? '#bfa58a'
                    : '#cfc7b9';
                return (
                  <path
                    key={country.key}
                    d={country.d}
                    fill={fill}
                    stroke={stroke}
                    strokeWidth={(isActiveCountry ? 1.05 : 0.55) * s}
                    className={matchedCluster ? 'cursor-pointer transition-colors duration-200' : undefined}
                    onClick={matchedCluster ? () => setSelectedKey(matchedCluster.key) : undefined}
                  />
                );
              })}
            </g>

            {/* Latitude reference ticks (world view only, understated editorial atlas detail) */}
            {theater === 'world' && (
              <g className="pointer-events-none" opacity={0.55}>
                {[60, 30, 0, -30].map((lat) => {
                  const pt = PROJECTION([-174, lat]);
                  if (!pt) return null;
                  const label = lat === 0 ? '0°' : lat > 0 ? `${lat}°N` : `${Math.abs(lat)}°S`;
                  return (
                    <text
                      key={lat}
                      x={10}
                      y={pt[1] + 3}
                      fontSize={9}
                      fill="#8a8277"
                      fontFamily="var(--font-editorial)"
                    >
                      {label}
                    </text>
                  );
                })}
              </g>
            )}

            {/* News Location Markers & Non-Overlapping Callout Tags */}
            <g>
              {orderedMarkers.map((m) => {
                const isSelected = m.cluster.key === activeCluster.key;
                const count = m.cluster.stories.length;
                const pinR = (isSelected ? 6.8 : count > 1 ? 6.2 : 5.1) * s;
                const fontSize = (isSelected ? 10.6 : 9.8) * s;

                return (
                  <g
                    key={m.cluster.key}
                    role="button"
                    tabIndex={0}
                    aria-label={`${m.cluster.location.name}（${m.cluster.location.country}），共 ${count} 篇报道`}
                    aria-pressed={isSelected}
                    className="cursor-pointer outline-none"
                    onClick={() => setSelectedKey(m.cluster.key)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        setSelectedKey(m.cluster.key);
                      }
                    }}
                  >
                    {/* True geographic anchor + hairline leader when pin was gently separated */}
                    {m.displaced && (
                      <>
                        <line
                          x1={m.trueX}
                          y1={m.trueY}
                          x2={m.pinX}
                          y2={m.pinY}
                          stroke={isSelected ? '#cc785c' : '#8d8173'}
                          strokeWidth={0.9 * s}
                          strokeDasharray={`${2 * s} ${1.5 * s}`}
                        />
                        <circle
                          cx={m.trueX}
                          cy={m.trueY}
                          r={2.1 * s}
                          fill={isSelected ? '#cc785c' : '#5e5850'}
                        />
                      </>
                    )}

                    {/* Calm ambient halo on the single active pin */}
                    {isSelected && (
                      <>
                        <circle
                          cx={m.pinX}
                          cy={m.pinY}
                          r={14.5 * s}
                          fill="rgba(204, 120, 92, 0.16)"
                          className="map-active-halo"
                        />
                        <circle
                          cx={m.pinX}
                          cy={m.pinY}
                          r={10.2 * s}
                          fill="none"
                          stroke="#cc785c"
                          strokeWidth={1.1 * s}
                          strokeOpacity={0.7}
                        />
                      </>
                    )}

                    {/* Core Terracotta Pin */}
                    <circle
                      cx={m.pinX}
                      cy={m.pinY}
                      r={pinR}
                      fill={isSelected ? '#b35b3f' : '#cc785c'}
                      stroke="#faf9f5"
                      strokeWidth={1.7 * s}
                    />

                    {/* Story count numeral inside pin when >= 2 stories cluster at one city */}
                    {count > 1 && (
                      <text
                        x={m.pinX}
                        y={m.pinY + 3.1 * s}
                        textAnchor="middle"
                        fontSize={8.8 * s}
                        fontWeight={700}
                        fill="#faf9f5"
                        fontFamily="var(--font-editorial)"
                      >
                        {count}
                      </text>
                    )}

                    {/* Crisp Warm-Paper Editorial Callout Tag */}
                    <g className="pointer-events-none">
                      <rect
                        x={m.labelX}
                        y={m.labelY}
                        width={m.labelW}
                        height={m.labelH}
                        rx={1.5 * s}
                        fill={isSelected ? '#181715' : '#faf9f5'}
                        fillOpacity={isSelected ? 0.95 : 0.92}
                        stroke={isSelected ? '#cc785c' : '#cfc6b8'}
                        strokeWidth={(isSelected ? 1.1 : 0.75) * s}
                      />
                      <text
                        x={m.labelX + m.labelW / 2}
                        y={m.labelY + m.labelH * 0.69}
                        textAnchor="middle"
                        fontSize={fontSize}
                        fontWeight={isSelected ? 600 : 500}
                        fill={isSelected ? '#faf9f5' : '#181715'}
                        fontFamily="var(--font-editorial)"
                      >
                        {m.cluster.location.name}
                      </text>
                    </g>
                  </g>
                );
              })}
            </g>
          </svg>

          {/* Understated Map Legend Bar */}
          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--rule-hairline)] bg-[var(--paper-canvas)]/90 px-4 py-2 text-[11.5px] text-[var(--ink-soft)]">
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
              <span className="inline-flex items-center gap-1.5">
                <span className="inline-block h-2.5 w-2.5 rounded-full bg-[var(--accent-coral)] ring-2 ring-[var(--paper-canvas)]" />
                <span>本期国际新闻标注点（数字表示同地多篇）</span>
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="inline-block h-2.5 w-3.5 border border-[#bfa58a] bg-[#e2d2be]" />
                <span>涉事国家/地区</span>
              </span>
            </div>
            <span className="font-mono-num">Natural Earth 1:110m</span>
          </div>
        </div>

        {/* Right 4 Columns: Active Location Dispatch Card */}
        <div className="flex flex-col border-t border-[var(--rule-hairline)] bg-[var(--paper-canvas)] lg:col-span-4 lg:border-t-0 lg:border-l">
          <div className="border-b border-[var(--rule-hairline)] bg-[var(--paper-soft)]/65 px-4 py-3">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 text-[14.5px] font-semibold text-[var(--ink-primary)]">
                <MapPin className="h-4 w-4 shrink-0 text-[var(--accent-coral)]" />
                <span>
                  {activeCluster.location.name} · {activeCluster.location.country}
                </span>
              </div>
              <span className="shrink-0 border border-[var(--accent-coral)] bg-[var(--accent-coral-tint)] px-1.5 py-0.5 font-mono-num text-[11px] font-semibold text-[var(--accent-coral-active)]">
                {activeCluster.stories.length} 篇
              </span>
            </div>
            <div className="mt-1 flex items-center gap-1.5 font-mono-num text-[11.5px] text-[var(--ink-soft)]">
              <Compass className="h-3 w-3 shrink-0" />
              <span>{formatCoordinates(activeCluster.location.lat, activeCluster.location.lon)}</span>
            </div>
          </div>

          <div
            ref={cardRef}
            className="flex-1 divide-y divide-[var(--rule-hairline)] overflow-y-auto px-4 py-3 lg:max-h-[348px]"
          >
            {activeCluster.stories.map((story) => {
              const isRead = readIds.has(story.id);
              return (
                <article key={story.id} className="py-3 first:pt-0 last:pb-0">
                  <div className="mb-1.5 flex flex-wrap items-center justify-between gap-1.5 font-mono-num text-[11px] text-[var(--ink-muted)]">
                    <span className="inline-flex items-center gap-1.5">
                      <ImportanceBadge story={story} size="sm" />
                      <span className="text-[var(--accent-coral)]">{story.role}</span> ·{' '}
                      {formatStoryTime(story.published, story.exact_time)}
                    </span>
                    {story.briefOnly && (
                      <span className="border border-[var(--rule-hairline)] bg-[var(--paper-soft)] px-1.5 py-0.2 text-[10.5px] text-[var(--ink-soft)]">
                        简讯栏
                      </span>
                    )}
                  </div>

                  <button
                    type="button"
                    onClick={() => onJumpToStory(story)}
                    className={`font-serif-headline block text-left text-[15px] font-semibold leading-snug transition-colors hover:text-[var(--accent-coral)] ${
                      isRead ? 'text-[var(--ink-muted)]' : 'text-[var(--ink-primary)]'
                    }`}
                  >
                    {story.title}
                  </button>

                  <p className="mt-1.5 line-clamp-3 text-[13px] leading-relaxed text-[var(--ink-body)]">
                    {extractLeadSentence(story.summary)}
                  </p>

                  <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 text-[12px]">
                    <button
                      type="button"
                      onClick={() => onJumpToStory(story)}
                      className="inline-flex items-center gap-1 border border-[var(--rule-ink)] bg-[var(--paper-soft)] px-2.5 py-1 text-[11.5px] font-medium text-[var(--ink-primary)] transition-colors hover:border-[var(--accent-coral)] hover:text-[var(--accent-coral)]"
                    >
                      <span>定位至下方正文</span>
                      <ArrowDown className="h-3 w-3" />
                    </button>

                    <a
                      href={story.authority.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-0.5 text-[11.5px] font-medium text-[var(--accent-coral)] hover:underline"
                    >
                      <span className="max-w-[140px] truncate">{story.authority.label}</span>
                      <ArrowUpRight className="h-3 w-3 shrink-0" />
                    </a>
                  </div>
                </article>
              );
            })}
          </div>
        </div>
      </div>

      {/* Bottom Quick-Index Strip: All Annotated Locations for 1-Click Access */}
      <div className="border-t border-[var(--rule-hairline)] bg-[var(--paper-canvas)] px-4 py-2.5 sm:px-5">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="mr-1 text-[11.5px] font-medium text-[var(--ink-soft)]">
            已标注地区：
          </span>
          {clusters.map((c) => {
            const isSelected = c.key === activeCluster.key;
            return (
              <button
                key={c.key}
                type="button"
                onClick={() => setSelectedKey(c.key)}
                aria-pressed={isSelected}
                className={`inline-flex items-center gap-1 border px-2 py-0.5 text-[12px] transition-colors ${
                  isSelected
                    ? 'border-[var(--accent-coral)] bg-[var(--ink-primary)] font-medium text-[var(--on-dark)]'
                    : 'border-[var(--rule-hairline)] bg-[var(--paper-soft)] text-[var(--ink-strong)] hover:border-[var(--accent-coral)] hover:text-[var(--ink-primary)]'
                }`}
              >
                <span>{c.location.name}</span>
                <span
                  className={`text-[11px] ${
                    isSelected ? 'text-[var(--accent-coral)]' : 'text-[var(--ink-soft)]'
                  }`}
                >
                  {c.location.country}
                  {c.stories.length > 1 ? ` (${c.stories.length})` : ''}
                </span>
              </button>
            );
          })}
        </div>
      </div>
    </section>
  );
}
