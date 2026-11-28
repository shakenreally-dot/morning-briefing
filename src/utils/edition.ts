import type { SectionCode, SectionDefinition, Story } from '../types/news';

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
    tagline: '央行政策、主权预算、宏观数据与三地股市昨日收盘行情',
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
    tagline: '追踪各大 AI 公司模型发布与公司动态，顶部附 Arena 多领域实时盲测排行',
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
  return dayFormatter.format(new Date(`${isoDate}T12:00:00+08:00`));
}

export function formatCoverageWindow(since: string, cutoff: string): string {
  const s = new Date(since);
  const c = new Date(cutoff);
  return `采编窗口：北京时间 ${shortDayFormatter.format(s)} ${clockFormatter.format(s)} — ${shortDayFormatter.format(c)} ${clockFormatter.format(c)}`;
}

export function formatStoryTime(published: string, exactTime: boolean): string {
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

export function extractLeadSentence(text: string): string {
  const idx = text.indexOf('。');
  if (idx > 0 && idx < 95) {
    return text.slice(0, idx + 1);
  }
  return text.length > 78 ? `${text.slice(0, 76)}…` : text;
}
