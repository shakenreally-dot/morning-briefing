import { ArrowLeft, ArrowRight, type LucideIcon } from 'lucide-react';
import type { MouseEvent } from 'react';
import type { BrokerBriefsData, IssueData, IssueMeta, MarketSnapshot } from '../types/news';
import { formatMastheadDate, formatStoryTime, sortDailyStories } from '../utils/edition';
import { marketHref, storyHref } from '../utils/reading';
import { BrokerMorningPanel, resolveBrokerLedger } from './BrokerMorningPanel';
import { MarketCloseBoard } from './MarketCloseBoard';
import { NewspaperColumns } from './NewspaperColumns';
import type { OpenStory } from './ReadingPaper';

interface MarketEditionProps {
  issue: IssueData;
  market: MarketSnapshot | null;
  marketLoading?: boolean;
  brokerData: BrokerBriefsData | null;
  previousEdition?: IssueMeta;
  nextEdition?: IssueMeta;
  onOpenStory: OpenStory;
  onSelectEdition: (id: string) => void;
}

function follow(event: MouseEvent<HTMLAnchorElement>, action: () => void) {
  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  action();
}

export function MarketEdition({
  issue, market, marketLoading, brokerData, previousEdition, nextEdition, onOpenStory, onSelectEdition,
}: MarketEditionProps) {
  const { rows, excludedStoryIds } = resolveBrokerLedger(issue.date, issue.events, brokerData);
  const research = sortDailyStories(issue.events.filter((story) =>
    story.section === 'A3' && story.researchMeta?.kind !== 'cn_morning' && !excludedStoryIds.has(story.id),
  ));
  const marketNames = { cn: 'A股', hk: '港股', us: '美股' };
  const editionLink = (edition: IssueMeta | undefined, label: string, Icon: LucideIcon) => edition && (
    <a className="inline-flex items-center gap-1.5 hover:underline" href={marketHref(edition.id)}
      onClick={(event) => follow(event, () => onSelectEdition(edition.id))}>
      <Icon size={15} aria-hidden="true" /> {label} {edition.date}
    </a>
  );

  return (
    <main id="main" tabIndex={-1} className="wb-shell market-edition px-4 py-6 sm:px-9 lg:px-12">
      <header className="border-b-2 border-[var(--rule-ink)] pb-5">
        <time className="font-ui text-[13px] text-[var(--ink-muted)]" dateTime={issue.date}>{formatMastheadDate(issue.date)}</time>
        <h1 id="market-edition-heading" tabIndex={-1} className="font-serif-headline mt-1 text-[2.6rem] font-semibold leading-none sm:text-[3.5rem]">股市</h1>
        {(previousEdition || nextEdition) && (
          <nav aria-label="股市刊期" className="font-ui mt-4 flex flex-wrap gap-x-6 gap-y-3 text-[13px] text-[var(--accent-coral-deep)]">
            {editionLink(previousEdition, '上一期', ArrowLeft)}
            {editionLink(nextEdition, '下一期', ArrowRight)}
          </nav>
        )}
      </header>

      <section aria-labelledby="market-close-heading" className="mt-6">
        <h2 id="market-close-heading" className="press-feed-heading font-serif-headline">三地收盘行情</h2>
        {market ? <MarketCloseBoard data={market} /> : (
          <p role="status" className="font-ui mb-7 border-t border-[var(--rule-hairline)] py-4 text-[14px] text-[var(--ink-muted)]">
            {marketLoading ? '正在载入本期行情…' : '本期未留存三地收盘行情快照。'}
          </p>
        )}
        {market?.missingMarkets?.length ? (
          <p className="font-ui mb-5 text-[13px] text-[var(--ink-muted)]">
            {market.missingMarkets.map((key) => marketNames[key]).join('、')}缺少该期可核实的收盘快照。
          </p>
        ) : null}
      </section>

      <BrokerMorningPanel issueStories={issue.events} editionId={issue.id} date={issue.date} rows={rows}
        onOpenStory={onOpenStory} />

      <section aria-labelledby="market-research-heading" className="mt-8">
        <h2 id="market-research-heading" className="press-feed-heading font-serif-headline">投行研报与机构观点</h2>
        {research.length > 0 ? (
          <NewspaperColumns>
            {research.map((story) => (
              <li key={story.id}>
                <article className="press-cell">
                  <div className="wb-meta-line">
                    <span>{story.researchMeta?.institution ?? story.authority?.label}</span>
                    <time dateTime={story.published}>{formatStoryTime(story.published, story.exact_time)}</time>
                  </div>
                  <h3><a href={storyHref(issue.id, story)}
                    onClick={(event) => follow(event, () => onOpenStory(story, issue.id))}>{story.title}</a></h3>
                  <p className="press-abstract">{story.research?.judgment || story.summary}</p>
                </article>
              </li>
            ))}
          </NewspaperColumns>
        ) : <p className="font-ui mb-7 py-3 text-[14px] text-[var(--ink-muted)]">本期没有可核对的研报与机构观点。</p>}
      </section>
    </main>
  );
}
