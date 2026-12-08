import type { WorkbenchFeatureEvent } from '../types/news';
import { isCompanyLinkedFeatureId, readJson, safeLink } from './reading';

export const MODEL_CATEGORIES = [
  { id: 'overall', label: '综合' },
  { id: 'coding', label: '编程' },
  { id: 'reasoning', label: '科研' },
  { id: 'professional', label: '专业办公' },
  { id: 'knowledge', label: '知识问答' },
] as const;

export const AIHOT_LEADERBOARD = {
  url: 'https://aihot.news/leaderboard',
  sourcesUrl: 'https://aihot.news/leaderboard/sources',
  methodUrl: 'https://aihot.news/leaderboard/rules',
};

type CategoryId = (typeof MODEL_CATEGORIES)[number]['id'];
type FeedStatus = 'available' | 'partial' | 'unavailable';

interface ModelPricing {
  currency: 'USD' | 'CNY';
  cachedInput?: number;
  input?: number;
  output?: number;
  url?: string;
}

export interface RankedModel {
  rank: number;
  model: string;
  modelUrl?: string;
  provider: string;
  score: number;
  releaseDate?: string;
  coverage?: { count?: number; percent?: number };
  pricing?: ModelPricing;
  isDomestic?: boolean;
  isOpen?: boolean;
}

export interface ModelCategory {
  id: CategoryId;
  url?: string;
  fullUrl?: string;
  status: 'available' | 'unavailable';
  updatedAt?: string;
  sourceTotal?: number;
  benchmarkCount?: number;
  providerCount?: number;
  methodSummary?: string;
  rows: RankedModel[];
}

export interface ModelLeaderboard {
  status: FeedStatus;
  source: typeof AIHOT_LEADERBOARD;
  priceUrl?: string;
  updatedAt?: string;
  categories: ModelCategory[];
}

export interface CompanyUpdate {
  title: string;
  publishedAt: string;
  url: string;
  sourceName: string;
}

export interface CompanyMilestone {
  title: string;
  date: string;
  url: string;
  sourceName: string;
  category?: string;
}

export interface ModelCompany {
  id: string;
  name: string;
  region: 'CN' | 'US';
  sourceUrl?: string;
  status: 'available' | 'unavailable';
  updates: CompanyUpdate[];
  timeline: CompanyMilestone[];
  updatedAt?: string;
  stats?: { recentCount: number; windowDays: number };
}

export interface ModelCompanies {
  status: FeedStatus;
  updatedAt?: string;
  companies: ModelCompany[];
  sourceUrl?: string;
  linkedArticles?: WorkbenchFeatureEvent[];
}

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {};
}

function str(value: unknown): string | undefined {
  return typeof value === 'string' ? value.trim() || undefined : undefined;
}

function date(value: unknown): string | undefined {
  const text = str(value);
  return text && /^\d{4}-\d{2}-\d{2}(?:T|$)/.test(text) && Number.isFinite(Date.parse(text)) ? text : undefined;
}

function num(value: unknown): number | undefined {
  return typeof value === 'number' && Number.isFinite(value) ? value : undefined;
}

function unsigned(value: unknown): number | undefined {
  const parsed = num(value);
  return parsed !== undefined && parsed >= 0 ? parsed : undefined;
}

function count(value: unknown): number | undefined {
  const parsed = unsigned(value);
  return parsed !== undefined && Number.isInteger(parsed) ? parsed : undefined;
}

function bool(value: unknown): boolean | undefined {
  return typeof value === 'boolean' ? value : undefined;
}

function list(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function status(value: unknown): FeedStatus | undefined {
  return value === 'available' || value === 'partial' || value === 'unavailable' ? value : undefined;
}

function getPricing(value: unknown): ModelPricing | undefined {
  const fields = record(value);
  if (fields.unit !== 'per_million_tokens' || (fields.currency !== 'USD' && fields.currency !== 'CNY')) {
    return undefined;
  }
  return {
    currency: fields.currency,
    cachedInput: unsigned(fields.cachedInput),
    input: unsigned(fields.input),
    output: unsigned(fields.output),
    url: safeLink(str(fields.url)),
  };
}

function getModel(value: unknown): RankedModel[] {
  const fields = record(value);
  const rank = count(fields.rank);
  const model = str(fields.model);
  const score = num(fields.score);
  if (!rank || !model || score === undefined) return [];
  const coverage = record(fields.coverage);
  const percent = unsigned(coverage.percent);
  return [{
    rank, model, score,
    provider: str(fields.provider) ?? '',
    modelUrl: safeLink(str(fields.modelUrl)),
    releaseDate: date(fields.releaseDate),
    coverage: {
      count: count(coverage.count),
      percent: percent !== undefined && percent <= 100 ? percent : undefined,
    },
    pricing: getPricing(fields.pricing),
    isDomestic: bool(fields.isDomestic),
    isOpen: bool(fields.isOpen),
  }];
}

export async function readModelLeaderboard(signal: AbortSignal): Promise<ModelLeaderboard | null> {
  const raw = record(await readJson<unknown>('workbench/leaderboard.json', signal));
  if (!status(raw.status) || !Array.isArray(raw.categories)) return null;
  const dataById = new Map(list(raw.categories).map(record).map((fields) => [fields.id, fields]));
  const categories = MODEL_CATEGORIES.map(({ id }): ModelCategory => {
    const fields = dataById.get(id) ?? {};
    const rows = fields.status === 'available' ? list(fields.rows).flatMap(getModel) : [];
    return {
      id,
      url: safeLink(str(fields.url)),
      fullUrl: safeLink(str(fields.fullUrl)),
      status: rows.length ? 'available' : 'unavailable',
      updatedAt: date(fields.updatedAt),
      sourceTotal: count(fields.sourceTotal),
      benchmarkCount: count(fields.benchmarkCount),
      providerCount: count(fields.providerCount),
      methodSummary: str(fields.methodSummary),
      rows,
    };
  });
  const upstream = record(raw.source);
  const available = categories.filter((category) => category.status === 'available').length;
  return {
    status: available === categories.length ? 'available' : available > 0 ? 'partial' : 'unavailable',
    source: {
      url: safeLink(str(upstream.url)) ?? AIHOT_LEADERBOARD.url,
      sourcesUrl: safeLink(str(upstream.sourcesUrl) ?? str(upstream.benchmarkSourceUrl)) ?? AIHOT_LEADERBOARD.sourcesUrl,
      methodUrl: safeLink(str(upstream.methodUrl)) ?? AIHOT_LEADERBOARD.methodUrl,
    },
    priceUrl: safeLink(str(upstream.priceUrl)),
    updatedAt: date(raw.updatedAt),
    categories,
  };
}

function getCompanyUpdate(value: unknown): CompanyUpdate[] {
  const fields = record(value);
  const title = str(fields.title);
  const url = safeLink(str(fields.url));
  const sourceName = str(fields.sourceName);
  const publishedAt = date(fields.publishedAt);
  if (!title || !url || !sourceName || !publishedAt) return [];
  return [{ title, url, sourceName, publishedAt }];
}

function getMilestone(value: unknown): CompanyMilestone[] {
  const fields = record(value);
  const title = str(fields.title);
  const url = safeLink(str(fields.url));
  const sourceName = str(fields.sourceName);
  const stamp = str(fields.date);
  if (!title || !url || !sourceName || !stamp || !/^\d{4}(?:-\d{2}(?:-\d{2})?)?$/.test(stamp)) return [];
  const fullDate = stamp.length === 4 ? `${stamp}-01-01` : stamp.length === 7 ? `${stamp}-01` : stamp;
  const parsed = new Date(fullDate);
  if (!Number.isFinite(parsed.getTime()) || parsed.toISOString().slice(0, 10) !== fullDate) return [];
  return [{ title, url, sourceName, date: stamp, category: str(fields.category) }];
}

function getCompany(value: unknown): ModelCompany[] {
  const fields = record(value);
  const id = str(fields.id);
  const name = str(fields.name);
  if (!id || !name || (fields.region !== 'CN' && fields.region !== 'US')) return [];
  const verified = fields.status === 'available';
  const stats = record(fields.stats);
  const recentCount = count(stats.recentCount);
  const windowDays = count(stats.windowDays);
  const updates = verified
    ? list(fields.updates).flatMap(getCompanyUpdate)
      .sort((first, second) => Date.parse(second.publishedAt) - Date.parse(first.publishedAt))
    : [];
  return [{
    id, name, updates,
    timeline: verified ? list(fields.timeline).flatMap(getMilestone)
      .sort((first, second) => second.date.localeCompare(first.date)) : [],
    updatedAt: date(fields.updatedAt),
    region: fields.region,
    sourceUrl: safeLink(str(fields.sourceUrl)),
    status: verified ? 'available' : 'unavailable',
    stats: recentCount !== undefined && windowDays ? { recentCount, windowDays } : undefined,
  }];
}

function sanitizeLinkedArticles(value: unknown): WorkbenchFeatureEvent[] {
  if (!Array.isArray(value)) return [];
  const byId = new Map<string, WorkbenchFeatureEvent>();
  for (const item of value) {
    if (!item || typeof item !== 'object' || Array.isArray(item)) continue;
    const candidate = item as WorkbenchFeatureEvent;
    const id = str(candidate.id);
    const title = str(candidate.title);
    if (!id || !title || !isCompanyLinkedFeatureId(id)) continue;
    if (!byId.has(id)) {
      byId.set(id, { ...candidate, id, title });
    }
  }
  return [...byId.values()];
}

export async function readModelCompanies(signal: AbortSignal): Promise<ModelCompanies | null> {
  const raw = record(await readJson<unknown>('workbench/companies.json', signal));
  const published = status(raw.status);
  if (!published || !Array.isArray(raw.companies)) return null;
  const companies = list(raw.companies).flatMap(getCompany);
  const available = companies.filter((company) => company.status === 'available').length;
  const linkedArticles = sanitizeLinkedArticles(raw.linkedArticles);
  return {
    status: !available ? 'unavailable' : published === 'partial' || available < companies.length ? 'partial' : 'available',
    updatedAt: date(raw.updatedAt),
    companies,
    sourceUrl: safeLink(str(record(raw.source).url)),
    ...(linkedArticles.length ? { linkedArticles } : {}),
  };
}
