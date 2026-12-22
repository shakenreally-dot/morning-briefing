import { ArrowLeft, ArrowRight, RefreshCw, type LucideIcon } from 'lucide-react';
import type { MouseEvent } from 'react';
import type {
  BrokerBriefsData,
  EditionUpdates,
  IssueData,
  MarketKey,
  MarketSnapshot,
  ReadingEditionData,
  ResearchSnapshotData,
} from '../types/news';
import { formatMastheadDate, formatStoryTime, sortDailyStories } from '../utils/edition';
import { buildConciseAbstract } from '../utils/prose';
import { marketHref, mergeMarketResearchStories, safeLink, storyHref } from '../utils/reading';
import { BrokerMorningPanel, resolveBrokerLedger, type ResolvedBrokerRow } from './BrokerMorningPanel';
import { MarketCloseBoard } from './MarketCloseBoard';
import { NewspaperColumns } from './NewspaperColumns';
import type { OpenStory } from './ReadingPaper';

export interface MarketAdjacentEdition {
  id: string;
  date: string;
  preview?: boolean;
}

interface MarketEditionProps {
  issue: IssueData;
  issueUpdates?: EditionUpdates | null;
  market: MarketSnapshot | null;
  marketLoading?: boolean;
  researchLoading?: boolean;
  brokerLoading?: boolean;
  brokerData: BrokerBriefsData | null;
  researchSnapshot?: ResearchSnapshotData | null;
  readingData?: ReadingEditionData | null;
  isPreEdition?: boolean;
  previousEdition?: MarketAdjacentEdition;
  nextEdition?: MarketAdjacentEdition;
  onOpenStory: OpenStory;
  onOpenBroker: (row: ResolvedBrokerRow, edition: string) => void;
  onOpenMarketNews?: (edition: string, marketKey: MarketKey, index: number) => void;
  onSelectEdition: (id: string) => void;
  onRefresh?: () => void;
}

function follow(event: MouseEvent<HTMLAnchorElement>, action: () => void) {
  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  action();
}

export function MarketEdition({
  issue,
  issueUpdates,
  market,
  marketLoading,
  researchLoading = false,
  brokerLoading = false,
  brokerData,
  researchSnapshot,
  readingData,
  isPreEdition = false,
  previousEdition,
  nextEdition,
  onOpenStory,
  onOpenBroker,
  onOpenMarketNews,
  onSelectEdition,
  onRefresh,
}: MarketEditionProps) {
  const { rows, excludedStoryIds } = resolveBrokerLedger(issue.date, issue.events, brokerData);
  const research = sortDailyStories(
    mergeMarketResearchStories(issue.events, researchSnapshot, excludedStoryIds, readingData),
  );
  const marketNames = { cn: 'A股', hk: '港股' };
  const missing = (['cn', 'hk'] as const).filter(
    (key) => market && !market.markets.some((row) => row.key === key),
  );
  const preEditionCloseStatus = '当日日报尚未出刊，暂未留存昨日A股与港股收盘行情。';
  const editionLink = (
    target: MarketAdjacentEdition | undefined,
    label: string,
    Icon: LucideIcon,
  ) =>
    target && (
      <a
        className="inline-flex items-center gap-1.5 hover:underline"
        href={marketHref(target.id)}
        onClick={(event) => follow(event, () => onSelectEdition(target.id))}
      >
        <Icon size={15} aria-hidden="true" /> {label} {target.date}
      </a>
    );

  return (
    <main id="main" tabIndex={-1} className="wb-shell market-edition px-4 py-6 sm:px-9 lg:px-12">
      <header className="border-b-2 border-[var(--rule-ink)] pb-5">
        <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2">
          <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <time className="font-ui text-[13px] text-[var(--ink-muted)]" dateTime={issue.date}>
              {formatMastheadDate(issue.date)}
            </time>
            {issue.preview && (
              <span className="font-ui border border-[var(--accent-coral)] px-1.5 py-0.5 text-[11px] font-medium text-[var(--accent-coral-deep)]">
                试刊
              </span>
            )}
            {isPreEdition && (
              <span className="font-ui border border-[var(--accent-coral)] bg-[var(--accent-coral-tint)] px-2 py-0.5 text-[11px] font-semibold text-[var(--accent-coral-deep)]">
                {market && !research.length && !brokerData ? '收盘行情快照' : '09:30 股市晨报'}
              </span>
            )}
          </div>
          {onRefresh && (
            <button
              type="button"
              onClick={onRefresh}
              title="检查最新机构观点、晨会与日报进展"
              aria-label="刷新股市数据"
              className="font-ui inline-flex items-center gap-1 rounded-[4px] border border-[var(--rule-hairline)] px-2.5 py-1 text-[12px] text-[var(--ink-strong)] transition-colors hover:border-[var(--accent-coral)] hover:text-[var(--accent-coral-deep)]"
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              <span>刷新</span>
            </button>
          )}
        </div>
        <h1
          id="market-edition-heading"
          tabIndex={-1}
          className="font-serif-headline mt-1 text-[2.6rem] font-semibold leading-none sm:text-[3.5rem]"
        >
          股市
        </h1>
        {(previousEdition || nextEdition) && (
          <nav
            aria-label="股市刊期"
            className="font-ui mt-4 flex flex-wrap gap-x-6 gap-y-3 text-[13px] text-[var(--accent-coral-deep)]"
          >
            {editionLink(previousEdition, '上一期', ArrowLeft)}
            {editionLink(nextEdition, '下一期', ArrowRight)}
          </nav>
        )}
      </header>

      <section aria-labelledby="market-close-heading" className="mt-6">
        <h2 id="market-close-heading" className="press-feed-heading font-serif-headline">
          A股与港股收盘行情
        </h2>
        {market ? (
          <MarketCloseBoard
            data={market}
            editionId={issue.id}
            editionStories={issue.events}
            updateStories={issueUpdates?.events}
            onOpenStory={onOpenStory}
            onOpenMarketNews={onOpenMarketNews}
          />
        ) : (
          <p
            role="status"
            className="font-ui mb-7 border-t border-[var(--rule-hairline)] py-4 text-[14px] text-[var(--ink-muted)]"
          >
            {marketLoading
              ? '正在载入本期行情…'
              : isPreEdition
                ? preEditionCloseStatus
                : '本期未留存A股与港股收盘行情快照。'}
          </p>
        )}
        {missing.length > 0 && (
          <p data-market-missing className="font-ui mb-5 text-[13px] text-[var(--ink-muted)]">
            {missing.map((key) => marketNames[key]).join('、')}缺少该期可核实的收盘快照。
          </p>
        )}
        {missing.includes('cn') && market?.unpricedNews?.map((item) => (
          <article key={item.sourceUrl} className="press-cell">
            <h3>{item.tag} · {item.title}</h3>
            <p>{item.summary}</p>
            <a className="underline" href={safeLink(item.sourceUrl)} target="_blank" rel="noreferrer">
              {item.sourceLabel} · {item.locator}
            </a>
          </article>
        ))}
      </section>

      <BrokerMorningPanel
        issueStories={issue.events}
        editionId={issue.id}
        date={issue.date}
        updatedAt={brokerData?.date === issue.date ? brokerData.updatedAt : undefined}
        loading={brokerLoading}
        unavailable={!brokerLoading && !brokerData && rows.every((row) => row.status !== 'verified')}
        rows={rows}
        onOpenStory={onOpenStory}
        onOpenBroker={onOpenBroker}
      />

      <section aria-labelledby="market-research-heading" className="mt-8">
        <h2 id="market-research-heading" className="press-feed-heading font-serif-headline">
          投行研报与机构观点
        </h2>
        {research.length > 0 ? (
          <NewspaperColumns>
            {research.map((story) => {
              const abstract = buildConciseAbstract(story.research?.judgment || story.summary, {
                title: story.title,
                maxChars: 155,
                maxSentences: 3,
              });
              return (
                <li key={story.id}>
                  <article className="press-cell wb-stretched-card">
                    <div className="wb-meta-line">
                      <span>{story.researchMeta?.institution ?? story.authority?.label}</span>
                      <time dateTime={story.published}>
                        {formatStoryTime(story.published, story.exact_time)}
                      </time>
                    </div>
                    <h3>
                      <a
                        href={storyHref(issue.id, story)}
                        className="wb-stretched-link"
                        onClick={(event) => follow(event, () => onOpenStory(story, issue.id))}
                      >
                        {story.title}
                      </a>
                    </h3>
                    {abstract && <p className="press-abstract">{abstract}</p>}
                  </article>
                </li>
              );
            })}
          </NewspaperColumns>
        ) : (
          <p className="font-ui mb-7 py-3 text-[14px] text-[var(--ink-muted)]">
            {researchLoading ? '正在载入机构观点快照…' : '本期没有可核对的研报与机构观点。'}
          </p>
        )}
      </section>
    </main>
  );
}
