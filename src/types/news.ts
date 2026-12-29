export type Topic = '金融' | '财经' | '研报' | 'AI' | '政治';
export type Region = '国内' | '海外';
export type SectionCode = 'A1' | 'A2' | 'A3' | 'B1' | 'C1';
export type BriefingSection = 'finance' | 'ai' | 'world';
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

export interface EditorialImageValue {
  relevance: number;
  information: number;
  quality: number;
  placement: 'large' | 'small' | 'omit';
  reason: string;
}

export interface EvidenceTimelineEntry {
  date: string;
  text: string;
  url: string;
  locator: string;
  kind: 'background' | 'development';
}

export interface NewsJudgment {
  kind: string;
  impact: number;
  reason: string;
  required: boolean;
  series?: string;
}

export interface StoryMedia {
  kind: 'photo';
  src: string;
  caption: string;
  credit: string;
  alt?: string;
  sourceUrl?: string;
  sourceLocator?: string;
  rightsUrl?: string;
  rightsLabel?: string;
  rightsLocator?: string;
  rightsNotice?: string;
  afterText?: string;
  afterSource?: string;
  preview?: boolean;
  aspect?: 'landscape' | 'wide' | 'portrait';
  editorialValue?: EditorialImageValue;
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
  body?: string;
  content?: string;
  paragraphs?: Array<ReadingParagraph | string>;
  leadNote?: string;
  authority: AuthoritySource;
  sources?: StorySource[];
  eventId?: string;
  aliases?: string[];
  relatedEvents?: RelatedEvent[];
  financeSourceDigest?: string;
  updateKind?: 'development' | 'breaking' | 'supplement';
  addedAt?: string;
  timeline: TimelineEntry[];
  evidenceTimeline?: EvidenceTimelineEntry[];
  newsJudgment?: NewsJudgment;
  useEditionReader?: boolean;
  editionReview?: {
    role: 'front' | 'supplement' | 'archive';
    score: number;
    eventDate: string;
    sourcePublished: string;
    reason: string;
    factors: { reach: number; change: number; relevance: number; evidence: number };
  };
  replay?: { label: string; asOf: string };
  media?: StoryMedia;
  photos?: StoryMedia[];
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
  revisedAt?: string;
  issueNumber: string;
  storyCount: number;
  frontPageIds?: string[];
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
   A2 Market Closing Board (A-Shares / Hong Kong, with historical keys)
   ========================================================================== */
export type MarketKey = 'cn' | 'us' | 'hk';

export interface MarketIndexQuote {
  name: string;
  symbol: string;
  previousClose?: number;
  previousDate?: string;
  quotedAtLocal?: string;
  sourceUrl?: string;
  reference?: { label: string; url: string; locator: string };
  close: string;
  change: string;
  pct: number;
  tradingDate?: string;
}

export interface MarketSectorMove {
  name: string;
  code?: string;
  pct: number;
  leader?: string;
}

export interface MarketSessionNews {
  publishedAt?: string;
  locator?: string;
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
  sessionNoteSource?: { label: string; url: string; locator: string };
  closedReason?: string;
  indices: MarketIndexQuote[];
  missingIndices?: string[];
  sectors: MarketSectorMove[];
  news: MarketSessionNews[];
  sourceNote: string;
}

export interface MarketSnapshot {
  asOfDate: string;
  generatedAt: string;
  editionDate?: string;
  archivedFrom?: string;
  missingMarkets?: MarketKey[];
  unpricedNews?: MarketSessionNews[];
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

/* ==========================================================================
   Shaken Workbench: Cross-Domain Features, Broker Briefings & Reading Details
   ========================================================================== */
export interface BriefingSectionDefinition {
  key: BriefingSection;
  code: string;
  name: string;
  english: string;
  tagline: string;
  sourceSections: SectionCode[];
}

export interface WorkbenchSource {
  name?: string;
  label?: string;
  url?: string;
  publishedAt?: string;
  angle?: string;
  locator?: string;
}

export interface WorkbenchTimelineMedia {
  kind?: 'photo' | 'image';
  src?: string;
  url?: string;
  caption?: string;
  credit?: string;
  alt?: string;
  sourceUrl?: string;
  sourceLocator?: string;
  rightsUrl?: string;
  rightsLabel?: string;
  rightsLocator?: string;
  rightsNotice?: string;
  preview?: boolean;
  aspect?: 'landscape' | 'wide' | 'portrait';
  editorialValue?: EditorialImageValue;
}

export interface WorkbenchCanonicalRef {
  id: string;
  date: string;
  kind?: string;
}

export interface WorkbenchTimelineItem {
  at?: string;
  date?: string;
  title?: string;
  summary?: string;
  text?: string;
  sources?: WorkbenchSource[];
  sourceUrl?: string;
  canonical?: WorkbenchCanonicalRef;
  media?: WorkbenchTimelineMedia;
}

export interface WorkbenchRelatedItem {
  id?: string;
  title?: string;
  url?: string;
  reason?: string;
  date?: string;
  canonical?: WorkbenchCanonicalRef;
}

export interface WorkbenchStructuredOverview {
  background?: string;
  recent?: string;
  current?: string;
  summary?: string;
}

export interface AihotPhoto {
  kind?: string;
  src?: string;
  url?: string;
  alt?: string;
  caption?: string;
  credit?: string;
  sourceUrl?: string;
  rightsLabel?: string;
  rightsUrl?: string;
  width?: number;
  height?: number;
}

export interface AihotInlineNode {
  text?: string;
  tag?: string;
  url?: string;
  children?: AihotInlineNode[];
  photo?: AihotPhoto;
}

export interface AihotLinkRef {
  text: string;
  url: string;
}

export interface AihotTableCell {
  tag?: 'th' | 'td' | string;
  colspan?: number;
  rowspan?: number;
  scope?: string;
  inline?: AihotInlineNode[];
  text?: string;
}

export interface AihotTableRow {
  group?: 'thead' | 'tbody' | 'tfoot' | string;
  cells: AihotTableCell[];
}

export interface AihotListEntry {
  blocks?: AihotBlock[];
  inline?: AihotInlineNode[];
  text?: string;
}

export interface AihotBlock {
  kind:
    | 'paragraph'
    | 'heading'
    | 'quote'
    | 'figure'
    | 'figcaption'
    | 'list'
    | 'image'
    | 'video'
    | 'audio'
    | 'table'
    | 'code'
    | 'separator'
    | string;
  id?: string;
  level?: number;
  text?: string;
  url?: string;
  poster?: string;
  sourceUrl?: string;
  embed?: boolean;
  inline?: AihotInlineNode[];
  links?: AihotLinkRef[];
  blocks?: AihotBlock[];
  entries?: AihotListEntry[];
  items?: string[];
  ordered?: boolean;
  photo?: AihotPhoto;
  captionBlocks?: AihotBlock[];
  container?: string;
  headers?: string[];
  rows?: string[][];
  tableRows?: AihotTableRow[];
  captionInline?: AihotInlineNode[];
}

export interface AihotRelatedReport {
  id?: string;
  title: string;
  sourceName?: string;
  url?: string;
  originalUrl?: string;
  timelineAt?: string;
  timeText?: string;
}

export interface AihotBodyVariant {
  text: string;
  url: string;
  current?: boolean;
}

export interface AihotSectionDisclosure {
  heading?: string;
  blocks?: AihotBlock[];
}

export interface AihotSection {
  kind:
    | 'subtitle'
    | 'guide'
    | 'reason'
    | 'same-event'
    | 'item-progress'
    | 'related-reports'
    | 'body'
    | 'gallery'
    | 'quoted-post'
    | 'source'
    | 'topics'
    | 'related-story'
    | string;
  title?: string;
  heading?: string;
  headingInline?: AihotInlineNode[];
  blocks?: AihotBlock[];
  links?: AihotLinkRef[];
  reports?: AihotRelatedReport[];
  factId?: string;
  fallbackUrl?: string;
  variants?: AihotBodyVariant[];
  notices?: AihotBlock[];
  disclosure?: string | AihotSectionDisclosure;
}

export interface AihotPublicationPart {
  kind?: 'span' | 'time' | string;
  inline?: AihotInlineNode[];
  text?: string;
}

export interface AihotPage {
  title: string;
  titleInline?: AihotInlineNode[];
  byline?: string;
  publicationParts?: AihotPublicationPart[];
  publicationText?: string;
  publishedAt?: string;
  source?: { name?: string; url?: string };
  sections: AihotSection[];
}

export interface AihotStoryReportView {
  id: string;
  title: string;
  publishedAt: string;
  selected?: boolean;
  summary?: string | null;
  source: {
    id?: string;
    name: string;
    firstParty?: boolean;
  };
}

export interface AihotStoryDevelopment {
  factId: string;
  firstReportAt: string;
  reportCount: number;
  title: string;
  representative: AihotStoryReportView;
}

export interface AihotHeatPoint {
  hour: string;
  heat: number;
  participants: number;
}

export interface AihotStoryDetail {
  publicId: string;
  title: string;
  status: 'active' | 'watching' | 'settled' | string;
  reportCount: number;
  sourceCount: number;
  firstReportAt?: string | null;
  latestAt?: string | null;
  latest?: string | null;
  latestReport?: { id: string } | null;
  digest?: string | null;
  digestInline?: AihotInlineNode[] | null;
  digestUpdatedAt?: string | null;
  summary?: string | null;
  excerpt?: { text: string; sourceName: string } | null;
  mentions?: Array<{ href: string; names: string[] }>;
  developments: AihotStoryDevelopment[];
  timeline: AihotStoryReportView[];
  officialReports: AihotStoryReportView[];
  heat: AihotHeatPoint[];
  whyHot?: {
    participants48h: number;
    newParticipants6h: number;
    recentReports24h: number;
    observationComplete?: boolean;
    rank?: number | null;
  };
  topics: Array<{ name: string; slug: string }>;
  related: Array<{ publicId: string; title: string; relation?: string }>;
}

export interface WorkbenchFeatureEvent {
  selectedPage?: boolean;
  id: string;
  title: string;
  format?: 'article' | 'event';
  hasReaderFile?: boolean;
  readerSourceVersion?: string;
  readerWithdrawn?: boolean;
  intraday?: boolean;
  feedOrder?: number;
  timelineAt?: string;
  // On AIHOT selected cards timelineAt is the group anchor. Only this field dates the item.
  itemTimelineAt?: string;
  timeBasis?: 'timeline' | 'discovered' | 'published' | string;
  publishedAt?: string;
  exactTime?: boolean;
  category?: string;
  upstreamCategory?: string;
  summary?: string;
  guide?: string | string[];
  guideByline?: string;
  guideSources?: ReadingSourceRef[];
  guideLinks?: AihotLinkRef[];
  body?: string;
  content?: string;
  bodyBlocks?: AihotBlock[];
  bodyType?: 'reported' | 'licensed';
  bodyLanguage?: string;
  byline?: string;
  translationByline?: string;
  readingKind?: string;
  fullTextStatus?: 'complete' | 'unavailable' | string;
  fullTextReason?: string;
  licenseName?: string;
  licenseEvidenceUrl?: string;
  licenseEvidenceLocator?: string;
  aihotPage?: AihotPage;
  storyDetail?: AihotStoryDetail;
  relatedStory?: { title: string; url: string };
  relatedReports?: AihotRelatedReport[];
  detailUrl?: string;
  originalUrl?: string;
  upstreamOriginalUrl?: string;
  sourceName?: string;
  paragraphs?: Array<ReadingParagraph | string>;
  keyPoints?: string[];
  originalTitle?: string;
  aiScore?: number;
  reason?: string;
  updatedAt?: string;
  sources?: WorkbenchSource[];
  timeline?: WorkbenchTimelineItem[];
  evidenceTimeline?: EvidenceTimelineEntry[];
  related?: WorkbenchRelatedItem[];
  origin?: 'aihot' | 'briefing' | string;
  attribution?: { name?: string; url?: string };
  canonical?: WorkbenchCanonicalRef;
  overview?: string | WorkbenchStructuredOverview;
  background?: string;
  recent?: string;
  sourceUrl?: string;
  url?: string;
  canonicalUrl?: string;
  media?: StoryMedia;
  photos?: StoryMedia[];
  hotRank?: number;
  reportCount?: number;
  sourceCount?: number;
  attention?: number;
  heat?: number;
  score?: number;
  priority?: number;
  rank?: number;
  featured?: boolean;
  aliases?: string[];
}

export interface WorkbenchSelectionStatus {
  checkedAt: string;
  hotCheckedAt?: string;
  timelineCheckedAt?: string;
  timelineVerifiedCount?: number;
}

export interface WorkbenchFeaturesData {
  timelineComplete?: boolean;
  updatedAt?: string;
  aihotStatus?: 'available' | 'unavailable';
  sync?: WorkbenchSelectionStatus & { selected: string[]; ranked: string[]; primary?: Record<string, string> };
  events: WorkbenchFeatureEvent[];
  hotEvents?: WorkbenchFeatureEvent[];
}

export interface WorkbenchEventIndex {
  features: Record<string, string>;
  issues: Record<string, Record<string, string>>;
}

export interface WorkbenchEventReport {
  id: string;
  title: string;
  fullTextStatus?: 'complete' | 'unavailable';
  sourceName: string;
  sourceUrl?: string;
  originalUrl?: string;
  publishedAt?: string;
  summary?: string;
  articleId?: string;
  edition?: string;
  storyId?: string;
}

export interface WorkbenchEventDetail {
  id: string;
  title: string;
  overview?: string;
  sourceUrl?: string;
  primaryArticleId?: string;
  primaryMedia?: StoryMedia;
  storyDetail?: AihotStoryDetail;
  timeline?: WorkbenchTimelineItem[];
  evidenceTimeline?: EvidenceTimelineEntry[];
  reports: WorkbenchEventReport[];
}

export const FIXED_BROKER_NAMES = [
  '中信证券',
  '中金公司',
  '中信建投',
  '华泰证券',
  '国泰海通',
] as const;

export type FixedBrokerName = (typeof FIXED_BROKER_NAMES)[number];

export interface BrokerTopicItem {
  locator?: string;
  publishedAt?: string;
  title?: string;
  topic?: string;
  judgment?: string;
  summary?: string;
  guide?: string | string[];
  body?: string;
  content?: string;
  paragraphs?: Array<ReadingParagraph | string>;
  keyPoints?: string[];
  originalTitle?: string;
  aiScore?: number;
  reason?: string;
  sourceUrl?: string;
  sourceName?: string;
}

export interface BrokerBriefItem {
  fullTextVerified?: boolean;
  name: string;
  slug?: string;
  status: 'verified' | 'pending';
  guide?: string | string[];
  summary?: string;
  body?: string;
  paragraphs?: Array<ReadingParagraph | string>;
  judgment?: string;
  reason?: string;
  reasons?: string[];
  publishedAt?: string;
  sourceName?: string;
  sourceUrl?: string;
  sourceType?: string;
  storyId?: string;
  stance?: string;
  theme?: string;
  meetingTitle?: string;
  sourceSection?: string;
  judgmentLocator?: string;
  reasonLocator?: string;
  crosscheckUrl?: string;
  reportReference?: {
    title: string;
    url: string;
    column: string;
    columnDate: string;
    reportDate?: string;
  };
  wechatAccount?: string;
  accountEntryUrl?: string;
  pendingReason?: string;
  topics?: Array<string | BrokerTopicItem>;
  extraTopics?: Array<string | BrokerTopicItem>;
  supplementaryTopics?: Array<string | BrokerTopicItem>;
  themes?: Array<string | BrokerTopicItem>;
}

export interface BrokerBriefsData {
  date: string;
  updatedAt?: string;
  brokers: BrokerBriefItem[];
}

export interface ReadingSourceRef {
  name?: string;
  label?: string;
  url?: string;
  publishedAt?: string;
  locator?: string;
}

export interface ReadingParagraph {
  text: string;
  sources?: ReadingSourceRef[];
  role?: 'judgment' | 'reason';
}

export interface ResearchSnapshotData {
  date: string;
  updatedAt?: string;
  events: Story[];
}

export type ReadingBodyType = 'synthesis' | 'licensed' | 'reported' | 'brief' | 'limited';

export interface ReadingArticle {
  sourceLinkOnly?: boolean;
  readerWithdrawn?: boolean;
  editionLocalBody?: boolean;
  originalBodyBlocks?: AihotBlock[];
  primaryArticleId?: string;
  primaryMedia?: StoryMedia;
  guide?: string | string[];
  guideByline?: string;
  guideSources?: ReadingSourceRef[];
  guideLinks?: AihotLinkRef[];
  bodyType?: ReadingBodyType;
  readingKind?: string;
  bodyBlocks?: AihotBlock[];
  bodyLanguage?: string;
  fullTextStatus?: 'complete' | 'unavailable' | string;
  fullTextReason?: string;
  aihotPage?: AihotPage;
  paragraphs?: Array<ReadingParagraph | string>;
  summary?: string;
  body?: string;
  content?: string;
  keyPoints?: string[];
  byline?: string;
  translationByline?: string;
  reason?: string;
  relatedStory?: { title: string; url: string };
  relatedReports?: AihotRelatedReport[];
  detailUrl?: string;
  originalUrl?: string;
  upstreamOriginalUrl?: string;
  sourceUrl?: string;
  sourceName?: string;
  licenseName?: string;
  licenseEvidenceUrl?: string;
  licenseEvidenceLocator?: string;
  licenseNote?: string;
  limitation?: string;
  limitationNote?: string;
  notice?: string;
  evidenceType?: string;
  method?: string;
  updatedAt?: string;
}

export interface ReadingEditionData {
  date: string;
  updatedAt?: string;
  articles: Record<string, ReadingArticle>;
}
