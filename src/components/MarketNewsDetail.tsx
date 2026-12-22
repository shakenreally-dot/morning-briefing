import type { MouseEvent } from 'react';
import { ArrowLeft, ArrowUpRight, Link2 } from 'lucide-react';
import type { MarketSessionNews, MarketTabData, ReadingArticle } from '../types/news';
import { formatMastheadDate } from '../utils/edition';
import { segmentNaturalParagraphs } from '../utils/prose';
import { dedupeWorkbenchSources, marketHref, safeLink } from '../utils/reading';

interface MarketNewsDetailProps {
  editionId: string;
  editionDate: string;
  marketTab: MarketTabData;
  item: MarketSessionNews;
  readingArticle?: ReadingArticle;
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
  readingArticle,
  onBack,
  onGoMarket,
  onCopyLink,
}: MarketNewsDetailProps) {
  const guideRaw = Array.isArray(readingArticle?.guide)
    ? readingArticle.guide.join('\n')
    : readingArticle?.guide ?? '';
  const guideParagraphs = guideRaw
    .split(/\n\s*\n|\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  const guideSources = dedupeWorkbenchSources(readingArticle?.guideSources);
  const paragraphs = segmentNaturalParagraphs(item.summary, { title: item.title });
  const sourceUrl = safeLink(item.sourceUrl || readingArticle?.sourceUrl || guideSources[0]?.url);
  const sourceLabel =
    item.sourceLabel?.trim() ||
    readingArticle?.sourceName?.trim() ||
    guideSources[0]?.name ||
    (sourceUrl ? new URL(sourceUrl).hostname.replace(/^www\./, '') : '');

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
            {guideParagraphs.length > 0 ? (
              <section className="reading-guide-card" aria-labelledby="market-news-guide-heading">
                <div className="font-ui mb-2 flex flex-wrap items-center justify-between gap-2">
                  <h2
                    id="market-news-guide-heading"
                    className="text-[12px] font-bold tracking-[0.1em] uppercase text-[var(--accent-coral-deep)]"
                  >
                    {readingArticle?.readingKind || '记者导读'}
                  </h2>
                  {readingArticle?.byline && (
                    <span className="text-[11.5px] text-[var(--ink-muted)]">
                      {readingArticle.byline}
                    </span>
                  )}
                </div>
                <div className="reading-prose reading-guide-prose">
                  {guideParagraphs.map((para, idx) => (
                    <p key={idx}>{para}</p>
                  ))}
                </div>
                {guideSources.length > 0 && (
                  <div className="mt-3 flex flex-wrap items-center gap-1.5 border-t border-[var(--rule-hairline)] pt-2.5">
                    <span className="font-ui text-[11px] text-[var(--ink-soft)]">导读依据：</span>
                    {guideSources.map((src) => (
                      <a
                        key={src.url}
                        href={src.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        title={src.locator ? `原文定位：${src.locator}` : src.name}
                        className="reading-para-source-link"
                      >
                        <span>{src.name}</span>
                        <ArrowUpRight size={11} aria-hidden="true" />
                      </a>
                    ))}
                  </div>
                )}
              </section>
            ) : (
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
            )}

            {sourceUrl && (
              <div className="reading-body-header mt-4">
                <span className="text-[var(--ink-muted)]">
                  {marketTab.tradingDate || editionDate} {marketTab.label}收盘要闻
                </span>
                <a
                  href={sourceUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 font-semibold text-[var(--accent-coral-deep)] hover:underline"
                >
                  <span>{sourceLabel ? `前往 ${sourceLabel} 阅读原文` : '前往独立出处'}</span>
                  <ArrowUpRight size={14} aria-hidden="true" />
                </a>
              </div>
            )}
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
                  {item.publishedAt && <time dateTime={item.publishedAt}>发布于 {item.publishedAt.slice(11, 16)}</time>}
                  {item.locator ? <p>原文定位 · {item.locator}</p> : marketTab.sourceNote && <p>{marketTab.sourceNote}</p>}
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
