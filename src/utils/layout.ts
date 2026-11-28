import type { Story } from '../types/news';

export interface LayoutOptions {
  preferGraphicOverPhoto?: boolean;
}

/**
 * Estimate vertical pixel height of a StoryArticle card inside a standard (~540px) broadsheet column.
 * Used across A1, A2, A3, B1, and C1 to balance independent newspaper columns dynamically.
 */
export function estimateStoryHeight(story: Story, opts: LayoutOptions = {}): number {
  const preferGraphic = Boolean(opts.preferGraphicOverPhoto);
  const showPhoto = Boolean(story.media) && !(preferGraphic && story.graphic);
  const showGraphic = Boolean(story.graphic) && (preferGraphic || !story.media);

  const titleLines = Math.ceil((story.title?.length || 20) / 15);
  const summaryLines = Math.ceil((story.summary?.length || 100) / 24);
  const graphicHeight = showGraphic
    ? story.graphic?.variant === 'bars'
      ? 235
      : story.graphic?.variant === 'rates'
        ? 250
        : 215
    : 0;

  // Rendered 16:9 photo inside ~540px column + figcaption + vertical margins adds ~380px
  return 115 + titleLines * 36 + summaryLines * 27 + (showPhoto ? 380 : 0) + graphicHeight;
}

export interface BalancedBroadsheet {
  /** Full-width horizontal feature banner (for 1-story fallback, odd count lead visual, or Banner+Grid balance) */
  bannerLead: Story | null;
  /** Independent height-balanced left column */
  leftCol: Story[];
  /** Independent height-balanced right column */
  rightCol: Story[];
  /** Shorter-column timelines to auto-expand when residual gap remains */
  autoExpandTimelineIds: Set<string>;
  /** Lopsided 2-story pair (1 visual + 1 short text) rendered stacked vertically with horizontal lead */
  stackedPair: Story[] | null;
}

interface IndexedStory {
  story: Story;
  idx: number;
  h: number;
}

function lptBalance(items: IndexedStory[]): {
  left: IndexedStory[];
  right: IndexedStory[];
  leftH: number;
  rightH: number;
} {
  const sorted = [...items].sort((a, b) => b.h - a.h || a.idx - b.idx);
  const left: IndexedStory[] = [];
  const right: IndexedStory[] = [];
  let leftH = 0;
  let rightH = 0;

  for (const item of sorted) {
    if (leftH <= rightH) {
      left.push(item);
      leftH += item.h;
    } else {
      right.push(item);
      rightH += item.h;
    }
  }

  // Restore original editorial order inside each column
  left.sort((a, b) => a.idx - b.idx);
  right.sort((a, b) => a.idx - b.idx);
  return { left, right, leftH, rightH };
}

/**
 * Dynamic broadsheet layout engine used by ALL sections (A1 lower tiers, A2, A3, B1, C1).
 * Automatically chooses between full-width horizontal banner, stacked visual+text pair,
 * or independent LPT height-balanced dual columns based on today's actual story count & visual height.
 */
export function buildBalancedBroadsheet(
  stories: Story[],
  opts: LayoutOptions = {},
): BalancedBroadsheet {
  const empty: BalancedBroadsheet = {
    bannerLead: null,
    leftCol: [],
    rightCol: [],
    autoExpandTimelineIds: new Set(),
    stackedPair: null,
  };
  if (stories.length === 0) return empty;
  if (stories.length === 1) {
    return { ...empty, bannerLead: stories[0] };
  }

  const preferGraphic = Boolean(opts.preferGraphicOverPhoto);

  if (stories.length === 2) {
    const h0 = estimateStoryHeight(stories[0], opts);
    const h1 = estimateStoryHeight(stories[1], opts);
    const hasVisual0 = Boolean(stories[0].media || stories[0].graphic);
    const hasVisual1 = Boolean(stories[1].media || stories[1].graphic);
    if (Math.abs(h0 - h1) > 135 && hasVisual0 !== hasVisual1) {
      const visualFirst = hasVisual0 ? [stories[0], stories[1]] : [stories[1], stories[0]];
      return { ...empty, stackedPair: visualFirst };
    }
    const autoExpand = new Set<string>();
    if (Math.abs(h0 - h1) > 85) {
      const shorter = h0 < h1 ? stories[0] : stories[1];
      if (shorter.timeline.length > 0) autoExpand.add(shorter.id);
    }
    return {
      ...empty,
      leftCol: [stories[0]],
      rightCol: [stories[1]],
      autoExpandTimelineIds: autoExpand,
    };
  }

  const indexedAll: IndexedStory[] = stories.map((story, idx) => ({
    story,
    idx,
    h: estimateStoryHeight(story, opts),
  }));

  // Option A: Place ALL stories in independent height-balanced 2 columns
  const pureLpt = lptBalance(indexedAll);
  const pureGap = Math.abs(pureLpt.leftH - pureLpt.rightH);

  // Option B: Extract lead story as a full-width horizontal deck (5+7 split) when doing so
  // yields tighter balance across remaining columns (especially odd story counts -> N-1 even!).
  let bannerLead: Story | null = null;
  let chosen = pureLpt;

  const firstVisualIdx = stories.findIndex(
    (s) => Boolean((s.media && !preferGraphic) || s.graphic),
  );
  const candidateLeadIdx = firstVisualIdx >= 0 ? firstVisualIdx : stories.length % 2 === 1 ? 0 : -1;

  if (candidateLeadIdx >= 0 && (stories.length % 2 === 1 || candidateLeadIdx === 0)) {
    const leadItem = indexedAll[candidateLeadIdx];
    const restItems = indexedAll.filter((_, i) => i !== candidateLeadIdx);
    if (restItems.length >= 2) {
      const withBanner = lptBalance(restItems);
      const bannerGap = Math.abs(withBanner.leftH - withBanner.rightH);
      const isOddLead = stories.length % 2 === 1 && candidateLeadIdx === 0;
      if (isOddLead || bannerGap + 35 < pureGap) {
        bannerLead = leadItem.story;
        chosen = withBanner;
      }
    }
  }

  // Compensate residual height gap (> 95px) by auto-expanding timelines in the shorter column
  const autoExpandTimelineIds = new Set<string>();
  const residualGap = Math.abs(chosen.leftH - chosen.rightH);
  if (residualGap > 95) {
    const shorter = chosen.leftH < chosen.rightH ? chosen.left : chosen.right;
    let remaining = residualGap;
    for (const item of shorter) {
      if (item.story.timeline.length > 0 && remaining > 55) {
        autoExpandTimelineIds.add(item.story.id);
        remaining -= item.story.timeline.length * 42 + 40;
      }
    }
  }

  return {
    bannerLead,
    leftCol: chosen.left.map((x) => x.story),
    rightCol: chosen.right.map((x) => x.story),
    autoExpandTimelineIds,
    stackedPair: null,
  };
}
