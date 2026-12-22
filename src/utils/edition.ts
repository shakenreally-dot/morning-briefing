import type {
  BriefingSection,
  BriefingSectionDefinition,
  IssueData,
  SectionCode,
  SectionDefinition,
  Story,
} from '../types/news';
import { buildConciseAbstract } from './prose';

export const BRIEFING_SECTIONS: BriefingSectionDefinition[] = [
  {
    key: 'finance',
    code: 'A',
    name: '金融与财经',
    english: 'FINANCE & RESEARCH',
    tagline: '宏观金融、A 股和港股收盘行情、交叉投行研报与今日券商晨会',
    sourceSections: ['A2', 'A3'],
  },
  {
    key: 'ai',
    code: 'B',
    name: '人工智能与科技',
    english: 'AI & TECHNOLOGY',
    tagline: '模型发布、产业监管与算力生态',
    sourceSections: ['B1'],
  },
  {
    key: 'world',
    code: 'C',
    name: '国际与时政',
    english: 'WORLD & POLITICS',
    tagline: '全球地缘动态、重点地区标注地图与要闻进展',
    sourceSections: ['C1'],
  },
];

export const SECTIONS: SectionDefinition[] = [
  {
    code: 'A1',
    name: '头版要闻',
    english: 'FRONT PAGE',
    tagline: '聚焦全报重磅与重要进展，宁缺毋滥，附全报导读',
  },
  {
    code: 'A2',
    name: '金融与财经',
    english: 'FINANCE & ECONOMY',
    tagline: '央行政策、主权预算、宏观数据与A 股和港股昨日收盘行情',
  },
  {
    code: 'A3',
    name: '研报与晨报',
    english: 'RESEARCH & BRIEFINGS',
    tagline: '当日交叉视角投行研报（中资看美国 · 美资看中国）与国内机构晨报精华',
  },
  {
    code: 'B1',
    name: '人工智能与科技',
    english: 'AI & TECHNOLOGY',
    tagline: '追踪模型发布、技术进展与产业动态',
  },
  {
    code: 'C1',
    name: '国际与时政',
    english: 'WORLD & POLITICS',
    tagline: '聚焦美国时政与全球地缘冲突，附世界地图标注；欧非仅报高溢出重大热点',
  },
];

const dayFormatter = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai',
  year: 'numeric',
  month: 'long',
  day: 'numeric',
  weekday: 'long',
});

const shortDayFormatter = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai',
  month: 'long',
  day: 'numeric',
  weekday: 'short',
});

const clockFormatter = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
});

const publishedFormatter = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai',
  month: 'numeric',
  day: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
});

const calendarFormatter = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai',
  month: 'long',
  day: 'numeric',
});

export function formatMastheadDate(isoDate: string): string {
  const stamp = new Date(`${isoDate}T12:00:00+08:00`);
  if (Number.isNaN(stamp.valueOf())) return isoDate;
  return dayFormatter.format(stamp);
}

export function formatCoverageWindow(since: string, cutoff: string): string {
  const sinceTrimmed = since?.trim();
  const cutoffTrimmed = cutoff?.trim();
  if (!sinceTrimmed || !cutoffTrimmed) {
    return '股市行情与券商晨会 · 当日晨间简报尚未出刊';
  }
  const s = new Date(sinceTrimmed);
  const c = new Date(cutoffTrimmed);
  if (Number.isNaN(s.valueOf()) || Number.isNaN(c.valueOf())) {
    return '股市行情与券商晨会 · 当日晨间简报尚未出刊';
  }
  return `采编窗口：北京时间 ${shortDayFormatter.format(s)} ${clockFormatter.format(s)} — ${shortDayFormatter.format(c)} ${clockFormatter.format(c)}`;
}

export function formatStoryTime(published: string, exactTime: boolean): string {
  if (!published?.trim()) return '';
  const stamp = new Date(published);
  if (Number.isNaN(stamp.valueOf())) return '';
  if (exactTime) {
    return `北京时间 ${publishedFormatter.format(stamp)}`;
  }
  return `${calendarFormatter.format(stamp)}（仅公布日期）`;
}

export function getSectionStories(events: Story[], section: SectionCode): Story[] {
  if (section === 'A1') {
    return events
      .filter((s) => typeof s.frontPageRank === 'number')
      .sort((a, b) => (a.frontPageRank ?? 99) - (b.frontPageRank ?? 99));
  }
  return events.filter((s) => s.section === section);
}

export function getSectionMeta(code: SectionCode): SectionDefinition {
  return SECTIONS.find((s) => s.code === code) ?? SECTIONS[0];
}

export function getAdjacentSection(
  current: SectionCode,
  delta: -1 | 1,
): SectionDefinition | null {
  const idx = SECTIONS.findIndex((s) => s.code === current);
  const nextIdx = idx + delta;
  if (nextIdx < 0 || nextIdx >= SECTIONS.length) return null;
  return SECTIONS[nextIdx];
}

export function extractLeadSentence(text: string, title?: string): string {
  return buildConciseAbstract(text, { title, maxChars: 120, maxSentences: 2 });
}

/**
 * Format Beijing clock time "HH:mm" strictly when an exact timestamp is present.
 * Returns empty string for date-only values or when exactTime === false (never fabricates a clock time).
 */
export function formatBeijingClock(value?: string, exactTime?: boolean): string {
  if (!value || exactTime === false) return '';
  const trimmed = value.trim();
  if (!trimmed || /^\d{4}-\d{2}-\d{2}$/.test(trimmed) || !/[T ]\d{2}:\d{2}/.test(trimmed)) {
    return '';
  }
  const stamp = new Date(trimmed);
  if (Number.isNaN(stamp.valueOf())) return '';
  return clockFormatter.format(stamp);
}

/**
 * Extract Beijing calendar day "YYYY-MM-DD" from ISO datetime or pure date string.
 */
export function extractBeijingDay(value?: string): string {
  if (!value) return '';
  const trimmed = value.trim();
  if (!trimmed) return '';
  if (/^\d{4}-\d{2}-\d{2}$/.test(trimmed)) return trimmed;
  const stamp = new Date(trimmed);
  if (Number.isNaN(stamp.valueOf())) return '';
  return new Intl.DateTimeFormat('sv-SE', {
    timeZone: 'Asia/Shanghai',
    dateStyle: 'short',
  }).format(stamp);
}

export function formatFlexibleTime(value?: string): string {
  if (!value) return '';
  const trimmed = value.trim();
  if (!trimmed) return '';
  if (/^\d{4}-\d{2}-\d{2}$/.test(trimmed)) {
    const stamp = new Date(`${trimmed}T12:00:00+08:00`);
    return Number.isNaN(stamp.valueOf()) ? trimmed : calendarFormatter.format(stamp);
  }
  const stamp = new Date(trimmed);
  if (Number.isNaN(stamp.valueOf())) return trimmed;
  return publishedFormatter.format(stamp);
}

export function mapStoryToBriefingSection(story: Story): BriefingSection {
  if (story.section === 'A2' || story.section === 'A3') return 'finance';
  if (story.section === 'B1') return 'ai';
  if (story.section === 'C1') return 'world';
  if (story.topic === 'AI') return 'ai';
  if (story.topic === '政治') return 'world';
  return 'finance';
}

export function getBriefingSectionMeta(key: BriefingSection): BriefingSectionDefinition {
  return BRIEFING_SECTIONS.find((item) => item.key === key) ?? BRIEFING_SECTIONS[0];
}

export function getBriefingSectionStories(events: Story[], key: BriefingSection): Story[] {
  return events.filter((story) => mapStoryToBriefingSection(story) === key);
}

export function getAdjacentBriefingSection(
  current: BriefingSection,
  delta: -1 | 1,
): BriefingSectionDefinition | null {
  const idx = BRIEFING_SECTIONS.findIndex((item) => item.key === current);
  const nextIdx = idx + delta;
  if (nextIdx < 0 || nextIdx >= BRIEFING_SECTIONS.length) return null;
  return BRIEFING_SECTIONS[nextIdx];
}

function storyRankScore(story: Story, index: number): [number, number, number, number, number] {
  const frontRank = typeof story.frontPageRank === 'number' ? story.frontPageRank : 999;
  const importance = typeof story.importance === 'number' ? story.importance : 0;
  const priority = typeof story.priority === 'number' ? story.priority : 0;
  const score = typeof story.score === 'number' ? story.score : 0;
  return [frontRank, -importance, -priority, -score, index];
}

export function sortDailyStories(stories: Story[]): Story[] {
  return [...stories].sort((first, second) => {
    const a = first.newsJudgment;
    const b = second.newsJudgment;
    return (b?.impact ?? second.importance ?? 0) - (a?.impact ?? first.importance ?? 0) ||
      Number(first.section === 'C1') - Number(second.section === 'C1') ||
      (second.priority ?? 0) - (first.priority ?? 0) ||
      second.published.localeCompare(first.published);
  });
}

function compareRankTuple(
  a: [number, number, number, number, number],
  b: [number, number, number, number, number],
): number {
  for (let i = 0; i < a.length; i++) {
    if (a[i] !== b[i]) return a[i] - b[i];
  }
  return 0;
}

function storyIdentityKey(story: Story): string {
  return story.eventId || story.id;
}

/**
 * Daily Briefing reading-order selector:
 * 1. Lead headline: #1 front-page lead (or highest editorial priority).
 * 2. Cross-section Top 3: pick 3 non-repeating stories excluding Lead,
 *    preferring 1 top story from each of the 3 unified sections (Finance, AI, World)
 *    before filling any empty slot from remaining highest-ranked stories.
 */
export function selectDailyLeadAndTop3(events: Story[]): {
  lead: Story | null;
  top3: Story[];
} {
  if (!events.length) return { lead: null, top3: [] };

  const ranked = events
    .map((story, index) => ({ story, rank: storyRankScore(story, index) }))
    .sort((a, b) => compareRankTuple(a.rank, b.rank));

  const lead = ranked[0].story;
  const usedKeys = new Set<string>([storyIdentityKey(lead), lead.id]);

  const remaining = ranked.filter(({ story }) => {
    const key = storyIdentityKey(story);
    if (usedKeys.has(key) || usedKeys.has(story.id)) return false;
    return true;
  });

  const picked: Array<{ story: Story; rank: [number, number, number, number, number] }> = [];
  const sectionOrder: BriefingSection[] = ['finance', 'ai', 'world'];

  // First pass: pick top editorial candidate from each of the 3 unified sections
  for (const sec of sectionOrder) {
    const candidate = remaining.find(({ story }) => {
      const key = storyIdentityKey(story);
      return (
        !usedKeys.has(key) &&
        !usedKeys.has(story.id) &&
        mapStoryToBriefingSection(story) === sec
      );
    });
    if (candidate) {
      picked.push(candidate);
      usedKeys.add(storyIdentityKey(candidate.story));
      usedKeys.add(candidate.story.id);
    }
  }

  // Second pass: if fewer than 3 (e.g., an issue lacks stories in one section), fill cleanly
  for (const candidate of remaining) {
    if (picked.length >= 3) break;
    const key = storyIdentityKey(candidate.story);
    if (usedKeys.has(key) || usedKeys.has(candidate.story.id)) continue;
    picked.push(candidate);
    usedKeys.add(key);
    usedKeys.add(candidate.story.id);
  }

  picked.sort((a, b) => compareRankTuple(a.rank, b.rank));
  return {
    lead,
    top3: picked.slice(0, 3).map((item) => item.story),
  };
}

/**
 * Project the front-page stories for the Daily Briefing paper (lead included):
 * - When issue.frontPageIds is present, preserve the full reviewed lineup and its order.
 * - For older issues without frontPageIds, stably project lead + cross-section top 3 + remaining sorted stories (max 10).
 * Search, archive, and deep links remain backed by the full issue.events archive.
 */
export function selectDailyFrontPageStories(
  issue: Pick<IssueData, 'events' | 'frontPageIds'>,
  excludedStoryIds: Set<string> = new Set(),
  limit = Math.max(10, issue.frontPageIds?.length ?? 0),
): Story[] {
  const newsroom = issue.events.filter(
    (story) => !excludedStoryIds.has(story.id) && story.section !== 'A3',
  );
  if (Array.isArray(issue.frontPageIds) && issue.frontPageIds.length > 0) {
    const projected: Story[] = [];
    const seen = new Set<string>();
    for (const id of issue.frontPageIds) {
      if (projected.length >= limit) break;
      const found =
        newsroom.find((s) => s.id === id || s.aliases?.includes(id) || s.eventId === id) ??
        issue.events.find((s) => s.id === id || s.aliases?.includes(id) || s.eventId === id);
      if (!found || seen.has(found.id)) continue;
      seen.add(found.id);
      projected.push(found);
    }
    if (projected.length > 0) return projected;
  }

  const front = selectDailyLeadAndTop3(newsroom);
  const featuredIds = new Set<string>();
  const ordered: Story[] = [];
  const pushUnique = (story: Story | null | undefined) => {
    if (!story || featuredIds.has(story.id)) return;
    featuredIds.add(story.id);
    ordered.push(story);
  };
  pushUnique(front.lead);
  for (const s of front.top3) pushUnique(s);
  for (const s of sortDailyStories(newsroom)) {
    if (ordered.length >= limit) break;
    pushUnique(s);
  }
  return ordered.slice(0, limit);
}

/** The contents, read counter and paper must use exactly the same edition order. */
export function editionLineup(issue: IssueData, excludedStoryIds: Set<string> = new Set()) {
  const front = selectDailyFrontPageStories(issue, excludedStoryIds);
  const seen = new Set(front.map(story => story.id));
  const supplements = issue.events.filter(story => {
    if (story.editionReview?.role !== 'supplement' || seen.has(story.id)) return false;
    seen.add(story.id);
    return true;
  });
  return { front, supplements, all: [...front, ...supplements] };
}
