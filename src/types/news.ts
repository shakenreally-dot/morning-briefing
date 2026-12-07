export type Topic = '金融' | '财经' | '研报' | 'AI' | '政治';
export type Region = '国内' | '海外';
export type SectionCode = 'A1' | 'A2' | 'A3' | 'B1' | 'C1';
export type ImportanceTier = 3 | 2 | 1;

export interface ResearchMeta {
  /** cn_on_us = 中资投行看美国经济 | us_on_cn = 美资投行看中国经济 | cn_morning = 国内机构晨报 */
  kind: 'cn_on_us' | 'us_on_cn' | 'cn_morning';
  institution: string;
  targetEconomy: string;
  stance?: '偏多' | '中性' | '谨慎';
  sourceType: '一手研报' | '媒体援引' | '机构晨报';
}

export interface ResearchReading {
  judgment?: string;
  reasons?: string[];
  evidenceType?: string;
  evidenceUrl?: string;
  evidenceLocator?: string;
  judgmentLocators?: string[];
  reasonLocators?: string[];
  corroboratingSources?: StorySource[];
}

export interface AuthoritySource {
  label: string;
  url: string;
  keyword?: string;
}

export interface TimelineEntry {
  date: string;
  text: string;
}

export interface StorySource {
  label: string;
  url: string;
  publishedAt?: string;
  angle?: string;
}

export interface RelatedEvent {
  id: string;
  title: string;
  date: string;
}

export interface StoryMedia {
  kind: 'photo';
  src: string;
  caption: string;
  credit: string;
  aspect?: 'landscape' | 'wide' | 'portrait';
}

export interface StatItem {
  label: string;
  value: string;
  unit?: string;
  note?: string;
  highlight?: boolean;
}

export interface BarDatum {
  label: string;
  value: number;
  display: string;
  accent?: boolean;
}

export interface RateRow {
  pair: string;
  code: string;
  rate: string;
  unit: string;
}

export interface DataGraphic {
  variant: 'bars' | 'stats' | 'rates' | 'timeline-compare';
  kicker: string;
  title: string;
  subtitle?: string;
  footnote?: string;
  stats?: StatItem[];
  bars?: BarDatum[];
  rates?: RateRow[];
}

export interface StoryLocation {
  /** Concise Chinese place label, e.g. "霍尔木兹海峡" / "布鲁塞尔" / "阿萨达巴德" */
  name: string;
  /** Country or supra-national polity label, e.g. "伊朗" / "欧盟" / "荷兰" */
  country: string;
  /** Geographic theater for quick map focus */
  theater: 'europe' | 'asia-me' | 'americas-africa';
  /** ISO 3166-1 numeric 3-digit string matching world-atlas/countries-110m.json */
  isoNumeric?: string;
  lat: number;
  lon: number;
}

export interface Story {
  id: string;
  title: string;
  topic: Topic;
  region: Region;
  role: string;
  published: string;
  exact_time: boolean;
  priority: number;
  score: number;
  /** Editorial importance 1-5 (5 = ◆◆◆ 重磅, 4 = ◆◆◇ 重要, 3 = ◆◇◇ 关注) */
  importance?: number;
  summary: string;
  leadNote?: string;
  authority: AuthoritySource;
  sources?: StorySource[];
  eventId?: string;
  aliases?: string[];
  relatedEvents?: RelatedEvent[];
  updateKind?: 'development' | 'breaking';
  timeline: TimelineEntry[];
  media?: StoryMedia;
  graphic?: DataGraphic;
  location?: StoryLocation;
  researchMeta?: ResearchMeta;
  research?: ResearchReading;
  /** Editorial curation tags */
  section: SectionCode;
  frontPageRank?: number; // 1 = Lead hero, 2-5 = A1 supporting stories
  briefOnly?: boolean; // For C1 long-tail politics rendered in compact briefs rail
}

export interface SourceStatus {
  id: string;
  name: string;
  section: string;
  url: string;
  status: string;
  count: number;
  reason?: string;
}

export interface IssueMeta {
  id: string;
  date: string;
  preview: boolean;
  cutoff: string;
  since: string;
  publish: string;
  issueNumber: string;
  storyCount: number;
}

export interface IssueData extends IssueMeta {
  events: Story[];
  sources: SourceStatus[];
}

export interface EditionUpdates {
  date: string;
  updatedAt: string;
  events: Story[];
  sourceAdditions?: Record<string, StorySource[]>;
  redirects?: Record<string, { id: string; date: string }>;
}

export interface SectionDefinition {
  code: SectionCode;
  name: string;
  english: string;
  tagline: string;
}

/* ==========================================================================
   A2 Market Closing Board (A-Shares / US Equities / Hong Kong)
   ========================================================================== */
export type MarketKey = 'cn' | 'us' | 'hk';

export interface MarketIndexQuote {
  name: string;
  symbol: string;
  close: string;
  change: string;
  pct: number;
}

export interface MarketSectorMove {
  name: string;
  code?: string;
  pct: number;
  leader?: string;
}

export interface MarketSessionNews {
  tag: string;
  title: string;
  summary: string;
  sourceLabel: string;
  sourceUrl: string;
}

export interface MarketTabData {
  key: MarketKey;
  label: string;
  english: string;
  status: 'open' | 'closed';
  tradingDate: string;
  sessionNote: string;
  closedReason?: string;
  indices: MarketIndexQuote[];
  sectors: MarketSectorMove[];
  news: MarketSessionNews[];
  sourceNote: string;
}

export interface MarketSnapshot {
  asOfDate: string;
  generatedAt: string;
  markets: MarketTabData[];
}

/* ==========================================================================
   B1 LMArena Multi-Domain Leaderboard
   ========================================================================== */
export interface ArenaModelRow {
  rank: number;
  model: string;
  organization: string;
  license: '开源' | '闭源';
  licenseRaw: string;
  score: number;
  ci: number | null;
  votes: number | null;
  countUnit: string;
}

export interface ArenaCategoryBoard {
  key: string;
  label: string;
  english: string;
  description: string;
  publishDate: string;
  models: ArenaModelRow[];
}

export interface ArenaSnapshot {
  generatedAt: string;
  sourceLabel: string;
  sourceUrl: string;
  arenaUrl: string;
  categories: ArenaCategoryBoard[];
}

