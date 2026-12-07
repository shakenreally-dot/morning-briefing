import { useEffect, useState, type KeyboardEvent, type ReactNode } from 'react';
import { ArrowLeft, ArrowUpRight, RefreshCw, Search } from 'lucide-react';
import {
  AIHOT_LEADERBOARD,
  MODEL_CATEGORIES,
  readModelCompanies,
  readModelLeaderboard,
  type CompanyUpdate,
  type ModelCategory,
  type ModelCompany,
  type RankedModel,
} from '../utils/aihotModels';
import { formatFlexibleTime } from '../utils/edition';
import '../styles/models.css';

const INITIAL_ROWS = 10;
const scoreFormat = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 1, maximumFractionDigits: 2 });
const priceFormats = {
  CNY: new Intl.NumberFormat('zh-CN', { style: 'currency', currency: 'CNY', maximumFractionDigits: 6 }),
  USD: new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 6 }),
};
const priceColumns = [
  { key: 'cachedInput', label: '缓存命中', compact: '缓存' },
  { key: 'input', label: '输入价格', compact: '输入' },
  { key: 'output', label: '输出价格', compact: '输出' },
] as const;
const regions = [
  { id: 'CN', label: '中国' },
  { id: 'US', label: '美国' },
] as const;

type FeedResult<T> = {
  data?: T | null;
  refreshFailed?: boolean;
};

function useFeed<T>(load: (signal: AbortSignal) => Promise<T | null>, revision: number) {
  const [response, setResponse] = useState<FeedResult<T>>({});
  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal).then((next) => {
      if (controller.signal.aborted) return;
      setResponse((previous) =>
        next === null && previous.data ? { data: previous.data, refreshFailed: true } : { data: next },
      );
    }).catch(() => {
      if (controller.signal.aborted) return;
      setResponse((previous) => ({ data: previous.data ?? null, refreshFailed: Boolean(previous.data) }));
    });
    return () => controller.abort();
  }, [load, revision]);
  return response;
}

function OutLink({ href, children, className }: { href: string; children: ReactNode; className?: string }) {
  return (
    <a className={className ?? 'models-out-link'} href={href} target="_blank" rel="noopener noreferrer">
      {children}
      <ArrowUpRight size={14} aria-hidden="true" />
    </a>
  );
}

function MissingValue() {
  return <span className="models-muted" aria-label="暂无数据">—</span>;
}

function UpdatedAt({ value }: { value?: string }) {
  const text = formatFlexibleTime(value);
  return text ? <time dateTime={value}>资料更新于北京时间 {text}</time> : null;
}

function ModelCoverage({ coverage }: { coverage: RankedModel['coverage'] }) {
  if (!coverage || (coverage.count === undefined && coverage.percent === undefined)) {
    return <MissingValue />;
  }
  return (
    <>
      {coverage.count !== undefined && <span>{coverage.count} 项评测</span>}
      {coverage.percent !== undefined && <small className="models-muted">覆盖 {coverage.percent}%</small>}
    </>
  );
}

function modelPrice(model: RankedModel, key: (typeof priceColumns)[number]['key']) {
  const price = model.pricing?.[key];
  return model.pricing && price !== undefined ? priceFormats[model.pricing.currency].format(price) : undefined;
}

function RankingTable({
  rows,
  priced,
  commonPriceUrl,
}: {
  rows: RankedModel[];
  priced: boolean;
  commonPriceUrl?: string;
}) {
  return (
    <table className="models-table">
      <thead>
        <tr>
          <th scope="col">名次</th>
          <th scope="col">模型 / 厂商</th>
          <th scope="col" className="models-wide-field">上线日期</th>
          <th scope="col" className="models-wide-field">评测覆盖</th>
          {priced && priceColumns.map((column) => (
            <th scope="col" key={column.key} className="models-wide-field">
              {column.label}
              <small>每百万 Token</small>
            </th>
          ))}
          <th scope="col" className="models-score">AIHOT 评分</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((model) => {
          const compactPrices = priceColumns
            .flatMap(({ key, compact }) => {
              const price = modelPrice(model, key);
              return price ? [`${compact} ${price}`] : [];
            })
            .join(' · ');
          return (
            <tr key={`${model.rank}-${model.model}`}>
              <td className="models-number">{model.rank}</td>
              <th scope="row">
                {model.modelUrl ? <OutLink href={model.modelUrl}>{model.model}</OutLink> : model.model}
                {model.provider && <small className="models-muted">{model.provider}</small>}
                <div className="models-compact-fields">
                  {model.releaseDate && <time dateTime={model.releaseDate}>上线 {model.releaseDate.slice(0, 10)}</time>}
                  <ModelCoverage coverage={model.coverage} />
                  {compactPrices && <small className="models-compact-prices">{compactPrices}</small>}
                </div>
                {model.pricing?.url && model.pricing.url !== commonPriceUrl && (
                  <OutLink href={model.pricing.url} className="models-price-source">价格出处</OutLink>
                )}
              </th>
              <td className="models-wide-field">
                {model.releaseDate
                  ? <time dateTime={model.releaseDate}>{model.releaseDate.slice(0, 10)}</time>
                  : <MissingValue />}
              </td>
              <td className="models-wide-field"><ModelCoverage coverage={model.coverage} /></td>
              {priced && priceColumns.map(({ key }) => (
                <td key={key} className="models-wide-field models-number">
                  {modelPrice(model, key) ?? <MissingValue />}
                </td>
              ))}
              <td className="models-score models-number">{scoreFormat.format(model.score)}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

function CategoryPanel({
  category,
  label,
  boardUpdatedAt,
  priceUrl,
}: {
  category: ModelCategory;
  label: string;
  boardUpdatedAt?: string;
  priceUrl?: string;
}) {
  const [query, setQuery] = useState('');
  const [domestic, setDomestic] = useState(false);
  const [open, setOpen] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const rows = category.rows;
  const fullBoard = category.fullUrl ?? category.url;
  const hasDomestic = rows.some((row) => row.isDomestic === true);
  const hasOpen = rows.some((row) => row.isOpen === true);
  const needle = query.trim().normalize('NFKC').toLowerCase();
  const matches = rows.filter((row) =>
    (!domestic || row.isDomestic === true) && (!open || row.isOpen === true) &&
    (!needle || `${row.model} ${row.provider}`.normalize('NFKC').toLowerCase().includes(needle)),
  );
  const visibleRows = expanded ? matches : matches.slice(0, INITIAL_ROWS);
  const priced = rows.some((row) => priceColumns.some(({ key }) => row.pricing?.[key] !== undefined));

  return (
    <>
      <div className="models-category-summary">
        <p>{category.methodSummary || 'AIHOT 将第三方实测成绩换算到统一分尺，排名按评分计算。'}</p>
        <div className="models-meta">
          {category.benchmarkCount !== undefined && <span>{category.benchmarkCount} 项评测</span>}
          {category.providerCount !== undefined && <span>{category.providerCount} 家评测机构</span>}
          {category.updatedAt !== boardUpdatedAt && <UpdatedAt value={category.updatedAt} />}
        </div>
      </div>

      {category.status === 'available' ? (
        <>
          <div className="models-toolbar">
            <div className="models-toolbar-title">
              <h3>{label}榜</h3>
              <span className="models-muted">
                {category.sourceTotal && category.sourceTotal > rows.length
                  ? `本站收录 ${rows.length} / ${category.sourceTotal} 个模型`
                  : `${rows.length} 个模型`}
              </span>
            </div>
            <div className="models-filters">
              <label className="models-search">
                <Search size={15} aria-hidden="true" />
                <input
                  type="search"
                  aria-label="搜索模型或厂商"
                  placeholder="搜索模型或厂商"
                  value={query}
                  onChange={(event) => { setQuery(event.target.value); setExpanded(false); }}
                />
              </label>
              {hasDomestic && (
                <label className="models-filter">
                  <input type="checkbox" checked={domestic} onChange={(event) => { setDomestic(event.target.checked); setExpanded(false); }} />
                  国产模型
                </label>
              )}
              {hasOpen && (
                <label className="models-filter">
                  <input type="checkbox" checked={open} onChange={(event) => { setOpen(event.target.checked); setExpanded(false); }} />
                  开源模型
                </label>
              )}
            </div>
          </div>
          {priced && <p className="models-mobile-unit">报价以原币显示，每百万 Token</p>}
          <div aria-live="polite">
            {visibleRows.length ? (
              <RankingTable rows={visibleRows} priced={priced} commonPriceUrl={priceUrl} />
            ) : (
              <p className="models-status">没有符合当前条件的模型。</p>
            )}
          </div>
          <div className="models-table-footer">
            {matches.length > INITIAL_ROWS && (
              <button className="models-button" type="button" onClick={() => setExpanded((value) => !value)}>
                {expanded ? '收起至前 10 名' : `展示更多（另 ${matches.length - INITIAL_ROWS} 个）`}
              </button>
            )}
            {fullBoard && (
              <OutLink href={fullBoard}>
                {category.fullUrl ? '查看 AIHOT 完整榜单（Markdown）' : '查看 AIHOT 榜单'}
              </OutLink>
            )}
          </div>
        </>
      ) : (
        <p className="models-status">这份榜单暂未取得可核验的名次。</p>
      )}
    </>
  );
}

function UpdateItem({ update, showSummary = false }: { update: CompanyUpdate; showSummary?: boolean }) {
  return (
    <div className="models-update">
      <OutLink href={update.url} className="models-update-title">{update.title}</OutLink>
      {showSummary && update.summary && update.summary !== update.title && <p>{update.summary}</p>}
      <div className="models-meta">
        <span>{update.sourceName}</span>
        <time dateTime={update.publishedAt}>{formatFlexibleTime(update.publishedAt)}</time>
      </div>
    </div>
  );
}

function CompanyCard({ company }: { company: ModelCompany }) {
  const [latest, ...earlier] = company.updates;
  return (
    <article className="models-company-card">
      <h4>{company.sourceUrl ? <OutLink href={company.sourceUrl}>{company.name}</OutLink> : company.name}</h4>
      {latest ? (
        <>
          <UpdateItem update={latest} showSummary />
          {earlier.length > 0 && (
            <details className="models-company-more">
              <summary>更多动态（{earlier.length}）</summary>
              {earlier.map((update) => <UpdateItem key={update.url} update={update} />)}
            </details>
          )}
        </>
      ) : (
        <p className="models-muted">
          {company.status === 'available' ? '暂无入选动态。' : '暂无已核验动态。'}
        </p>
      )}
      {company.stats && <p className="models-meta models-company-total">专题近 {company.stats.windowDays} 天 {company.stats.recentCount} 条</p>}
    </article>
  );
}

interface ModelsPageProps {
  onBack: () => void;
}

export function ModelsPage({ onBack }: ModelsPageProps) {
  const [revision, setRevision] = useState(0);
  const [activeIndex, setActiveIndex] = useState(0);
  const { data: leaderboard, refreshFailed: leaderboardRefreshFailed } = useFeed(readModelLeaderboard, revision);
  const { data: companies, refreshFailed: companiesRefreshFailed } = useFeed(readModelCompanies, revision);
  const active = MODEL_CATEGORIES[activeIndex];
  const category = leaderboard?.categories.find(({ id }) => id === active.id);
  const source = leaderboard?.source ?? AIHOT_LEADERBOARD;

  function handleTabKey(event: KeyboardEvent<HTMLButtonElement>) {
    let index: number;
    switch (event.key) {
      case 'ArrowLeft': index = (activeIndex + MODEL_CATEGORIES.length - 1) % MODEL_CATEGORIES.length; break;
      case 'ArrowRight': index = (activeIndex + 1) % MODEL_CATEGORIES.length; break;
      case 'Home': index = 0; break;
      case 'End': index = MODEL_CATEGORIES.length - 1; break;
      default: return;
    }
    event.preventDefault();
    setActiveIndex(index);
    event.currentTarget.parentElement?.querySelectorAll<HTMLButtonElement>('[role="tab"]')[index]?.focus();
  }

  return (
    <div className="wb-shell">
      <header className="wb-masthead">
        <div className="wb-masthead-row wb-top-safe-left">
          <button type="button" onClick={onBack} className="models-button">
            <ArrowLeft size={16} aria-hidden="true" />返回
          </button>
          <button type="button" onClick={() => setRevision((number) => number + 1)} className="models-button">
            <RefreshCw size={14} aria-hidden="true" />刷新页面数据
          </button>
        </div>
      </header>

      <main id="main" tabIndex={-1} className="models-main">
        <section aria-labelledby="models-heading">
          <div className="models-heading">
            <div>
              <h1 id="models-heading" tabIndex={-1}>大模型排行榜</h1>
              <div className="models-meta">
                <OutLink href={source.url}>榜单数据源 AIHOT</OutLink>
                <UpdatedAt value={leaderboard?.updatedAt} />
              </div>
            </div>
            <div className="models-source-links">
              <OutLink href={source.sourcesUrl}>评测来源</OutLink>
              <OutLink href={source.methodUrl}>评分方法</OutLink>
              {leaderboard?.priceUrl && <OutLink href={leaderboard.priceUrl}>价格来源</OutLink>}
            </div>
          </div>

          <div className="models-tabs" role="tablist" aria-label="榜单类别">
            {MODEL_CATEGORIES.map(({ id, label }, index) => (
              <button
                key={id}
                id={`models-tab-${id}`}
                type="button"
                role="tab"
                tabIndex={index === activeIndex ? 0 : -1}
                aria-selected={index === activeIndex}
                aria-controls="models-category"
                onClick={() => setActiveIndex(index)}
                onKeyDown={handleTabKey}
              >
                {label}
              </button>
            ))}
          </div>

          <div
            id="models-category"
            role="tabpanel"
            aria-labelledby={`models-tab-${active.id}`}
            tabIndex={0}
          >
            {leaderboardRefreshFailed && <p className="models-status" role="status">刷新未完成，当前显示上一次读取的榜单。</p>}
            {leaderboard?.status === 'partial' && <p className="models-status">部分分类暂未取得可核验数据。</p>}
            {leaderboard === undefined
              ? <p className="models-status" role="status">正在载入模型榜…</p>
              : leaderboard === null
                ? <p className="models-status" role="status">模型榜暂无法载入，可直接查看 AIHOT。</p>
                : category && (
                  <CategoryPanel
                    key={category.id}
                    category={category}
                    label={active.label}
                    boardUpdatedAt={leaderboard.updatedAt}
                    priceUrl={leaderboard.priceUrl}
                  />
                )}
          </div>
        </section>

        <section className="models-companies" aria-labelledby="model-companies-heading">
          <div className="models-heading">
            <h2 id="model-companies-heading">中美 AI 公司动态</h2>
            <div className="models-meta">
              {companies?.sourceUrl && <OutLink href={companies.sourceUrl}>AIHOT 专题</OutLink>}
              <UpdatedAt value={companies?.updatedAt} />
            </div>
          </div>
          {companiesRefreshFailed && <p className="models-status" role="status">刷新未完成，当前显示上一次读取的公司动态。</p>}
          {companies === undefined && <p className="models-status" role="status">正在载入公司动态…</p>}
          {companies === null && <p className="models-status" role="status">公司动态暂无法载入。</p>}
          {companies?.status === 'partial' && <p className="models-status">部分公司暂无可核验动态。</p>}
          {companies?.status === 'unavailable' && <p className="models-status">暂未取得可核验的公司动态。</p>}
          {companies && regions.map(({ id, label }) => {
            const region = companies.companies.filter((company) => company.region === id);
            if (!region.length) return null;
            return (
              <section key={id} className="models-company-region" aria-labelledby={`models-region-${id}`}>
                <h3 id={`models-region-${id}`}>{label}</h3>
                <div className="models-company-grid">
                  {region.map((company) => <CompanyCard key={company.id} company={company} />)}
                </div>
              </section>
            );
          })}
        </section>
      </main>
    </div>
  );
}
