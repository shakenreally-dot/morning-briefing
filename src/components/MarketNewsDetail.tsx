import type { MouseEvent } from 'react';
import { ArrowLeft, ArrowUpRight, Link2 } from 'lucide-react';
import type { MarketSessionNews, MarketTabData } from '../types/news';
import { formatMastheadDate } from '../utils/edition';
import { segmentNaturalParagraphs } from '../utils/prose';
import { marketHref, safeLink } from '../utils/reading';

interface MarketNewsDetailProps {
  editionId: string;
  editionDate: string;
  marketTab: MarketTabData;
  item: MarketSessionNews;
  onBack: () => void;
  onGoMarket: (edition: string) => void;
  onCopyLink: () => void;
}

function followLink(e: MouseEvent<HTMLAnchorElement>, action: () => void) {
  if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  action();
}

export function MarketNewsDetail({
  editionId,
  editionDate,
  marketTab,
  item,
  onBack,
  onGoMarket,
  onCopyLink,
}: MarketNewsDetailProps) {
  const paragraphs = segmentNaturalParagraphs(item.summary, { title: item.title });
  const sourceUrl = safeLink(item.sourceUrl);
  const sourceLabel = item.sourceLabel?.trim() || (sourceUrl ? new URL(sourceUrl).hostname.replace(/^www\./, '') : '');

  return (
    <div className="wb-shell wb-feature-detail">
      <header className="wb-masthead wb-detail-topbar">
        <div className="wb-masthead-row wb-top-safe-left">
          <button
            type="button"
            onClick={onBack}
            className="font-ui inline-flex items-center gap-1.5 text-[12.5px] font-semibold text-[var(--accent-coral-deep)] hover:underline"
          >
            <ArrowLeft className="h-4 w-4" aria-hidden="true" />
            返回股市
          </button>
          <a
            href={marketHref(editionId)}
            onClick={(e) => followLink(e, () => onGoMarket(editionId))}
            className="font-serif-headline font-semibold text-[var(--ink-primary)] hover:underline"
          >
            股市 · {editionDate}
          </a>
          <div className="font-ui flex items-center gap-2 text-[12px]">
            <button
              type="button"
              onClick={onCopyLink}
              className="inline-flex items-center gap-1.5 border border-[var(--rule-hairline)] px-2.5 py-1.5 text-[var(--ink-strong)] hover:border-[var(--accent-coral)]"
            >
              <Link2 className="h-3.5 w-3.5" aria-hidden="true" />
              复制链接
            </button>
          </div>
        </div>
      </header>

      <main id="main" tabIndex={-1} className="reading-detail px-4 py-6 sm:px-8 sm:py-8 lg:px-11">
        <header className="reading-detail-heading">
          <div className="reading-kicker">
            <span>股市 · 昨日收盘要闻</span>
            <span>{marketTab.label}</span>
            {item.tag && <span>{item.tag}</span>}
          </div>
          <h1 id="market-news-detail-heading" tabIndex={-1}>
            {item.title}
          </h1>
          <div className="reading-story-meta">
            {marketTab.tradingDate && (
              <time dateTime={marketTab.tradingDate}>
                交易日 {formatMastheadDate(marketTab.tradingDate)}
              </time>
            )}
            {sourceLabel && <span>独立出处：{sourceLabel}</span>}
          </div>
        </header>

        <div className="reading-detail-grid">
          <article className="reading-detail-prose" aria-labelledby="market-news-detail-heading">
            <section className="reading-section-block" aria-labelledby="market-news-summary-heading">
              <div className="reading-body-header">
                <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
                  <h2
                    id="market-news-summary-heading"
                    className="font-serif-headline text-[1.15rem] font-semibold text-[var(--ink-primary)]"
                  >
                    行情要闻摘要
                  </h2>
                  <span className="border border-[var(--rule-hairline)] bg-[var(--paper-soft)] px-2 py-0.5 text-[11px] text-[var(--ink-strong)]">
                    收盘快照收录
                  </span>
                </div>
                {sourceUrl && (
                  <a
                    href={sourceUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1 font-semibold text-[var(--accent-coral-deep)] hover:underline"
                  >
                    <span>{sourceLabel ? `查看 ${sourceLabel} 原文` : '查看原报道'}</span>
                    <ArrowUpRight size={14} aria-hidden="true" />
                  </a>
                )}
              </div>

              <div className="reading-prose">
                {paragraphs.length > 0 ? (
                  paragraphs.map((para, idx) => (
                    <p key={idx} className="reading-para-block">
                      {para}
                    </p>
                  ))
                ) : (
                  <p className="reading-para-block">{item.summary}</p>
                )}
              </div>
            </section>

            <div className="reading-limited-banner" role="note">
              <p>
                本条为 {marketTab.tradingDate || editionDate} {marketTab.label}收盘行情快照收录的真实摘要，当期晨间简报未匹配到同题长稿；完整报道请前往独立出处查阅。
              </p>
              {sourceUrl && (
                <a
                  href={sourceUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="mt-2 inline-flex items-center gap-1 font-semibold text-[var(--accent-coral-deep)] hover:underline"
                >
                  <span>{sourceLabel ? `前往 ${sourceLabel}` : '前往独立出处'}</span>
                  <ArrowUpRight size={15} aria-hidden="true" />
                </a>
              )}
            </div>
          </article>

          <aside className="reading-sources" aria-labelledby="market-news-sources-heading">
            <div className="reading-sources-heading">
              <h2 id="market-news-sources-heading">独立出处</h2>
              {sourceUrl && <span>1 个链接</span>}
            </div>
            {sourceUrl ? (
              <ul>
                <li>
                  <a href={sourceUrl} target="_blank" rel="noopener noreferrer">
                    {sourceLabel}
                    <ArrowUpRight size={16} aria-hidden="true" />
                  </a>
                  {marketTab.tradingDate && (
                    <time dateTime={marketTab.tradingDate}>交易日：{marketTab.tradingDate}</time>
                  )}
                  {marketTab.sourceNote && <p>{marketTab.sourceNote}</p>}
                </li>
              </ul>
            ) : (
              <p>本条暂未登记可打开的独立出处链接。</p>
            )}
          </aside>
        </div>
      </main>

      <nav className="wb-mobile-reader-tools" aria-label="收盘要闻阅读工具">
        <button type="button" onClick={onBack}>
          <ArrowLeft size={17} aria-hidden="true" />
          返回股市
        </button>
        <button type="button" onClick={onCopyLink}>
          <Link2 size={17} aria-hidden="true" />
          分享链接
        </button>
        {sourceUrl && (
          <a href={sourceUrl} target="_blank" rel="noopener noreferrer">
            <ArrowUpRight size={17} aria-hidden="true" />
            独立出处
          </a>
        )}
      </nav>
    </div>
  );
}
