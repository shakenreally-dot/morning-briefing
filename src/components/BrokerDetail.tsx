import type { MouseEvent } from 'react';
import { ArrowLeft, ArrowRight, ArrowUpRight, Link2 } from 'lucide-react';
import type { IssueData, ReadingParagraph, Story } from '../types/news';
import { formatMastheadDate, formatStoryTime } from '../utils/edition';
import { segmentNaturalParagraphs } from '../utils/prose';
import { dedupeWorkbenchSources, marketHref, safeLink, storyHref } from '../utils/reading';
import type { ResolvedBrokerRow } from './BrokerMorningPanel';

interface BrokerDetailProps {
  issue: IssueData;
  row: ResolvedBrokerRow;
  linkedStory?: Story;
  isPreEdition?: boolean;
  onBack: () => void;
  onGoMarket: (edition: string) => void;
  onOpenStory: (story: Story, edition: string) => void;
  onCopyLink: () => void;
}

function followLink(e: MouseEvent<HTMLAnchorElement>, action: () => void) {
  if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  action();
}

function normalizeGuide(guide?: string | string[]): string[] {
  if (!guide) return [];
  const raw = Array.isArray(guide) ? guide.join('\n') : guide;
  return segmentNaturalParagraphs(raw);
}

function normalizeBodyParagraphs(paragraphs?: Array<ReadingParagraph | string>) {
  if (!Array.isArray(paragraphs)) return [];
  const out: Array<{ text: string; sources: ReturnType<typeof dedupeWorkbenchSources> }> = [];
  for (const item of paragraphs) {
    if (typeof item === 'string' && item.trim()) {
      out.push({ text: item.trim(), sources: [] });
    } else if (item && typeof item === 'object' && typeof item.text === 'string' && item.text.trim()) {
      out.push({ text: item.text.trim(), sources: dedupeWorkbenchSources(item.sources) });
    }
  }
  return out;
}

function buildBrokerHeading(row: ResolvedBrokerRow): string {
  const title = row.meetingTitle?.trim();
  const section = row.sourceSection?.trim();
  if (row.theme) return row.name + ' · ' + row.theme;
  if (row.sourceType === '媒体转述' && section) return row.name + ' · ' + section;
  if (title && title.includes(row.name)) return title;
  if (title && title.length >= 12) return `${row.name} · ${title}`;
  if (title) return `${row.name}《${title}》`;
  if (section) return `${row.name} · ${section}`;
  return `${row.name} · 券商晨会纪要`;
}

export function BrokerDetail({
  issue,
  row,
  linkedStory,
  isPreEdition = false,
  onBack,
  onGoMarket,
  onOpenStory,
  onCopyLink,
}: BrokerDetailProps) {
  const heading = buildBrokerHeading(row);
  const guideParagraphs = normalizeGuide(row.guide);
  const compiledParagraphs = normalizeBodyParagraphs(row.paragraphs);
  const bodyParagraphs = segmentNaturalParagraphs(row.body || row.summary, { title: heading });
  const judgmentParagraphs = segmentNaturalParagraphs(row.judgment, { title: heading });
  const reasonParagraphs = row.reasons.flatMap((reason) =>
    segmentNaturalParagraphs(reason, { title: heading }),
  );

  const sources = dedupeWorkbenchSources([
    ...(row.sourceUrl
      ? [
          {
            name: row.sourceName || `${row.name} 晨会出处`,
            url: row.sourceUrl,
            publishedAt: row.publishedAt,
            angle: [row.sourceType, row.meetingTitle].filter(Boolean).join(' · '),
            locator: row.locators[0],
          },
        ]
      : []),
    ...(row.reportReference ? [{
      name: row.reportReference.column + ' · 格隆汇专栏',
      url: row.reportReference.url,
      publishedAt: row.reportReference.columnDate,
      angle: '专栏刊载日期',
      locator: '文末《' + row.reportReference.title + '》',
    }] : []),
    ...(row.crosscheckUrl
      ? [
          {
            name: '交叉核验报道',
            url: row.crosscheckUrl,
            angle: '独立信源核验',
          },
        ]
      : []),
    ...row.supplementaryTopics.flatMap((topic) =>
      topic.sourceUrl
        ? [{ name: topic.sourceName || topic.title || '补充主题出处', url: topic.sourceUrl,
             locator: topic.locator, publishedAt: topic.publishedAt }]
        : [],
    ),
  ]);

  const primaryUrl = safeLink(row.sourceUrl) || safeLink(row.crosscheckUrl);
  const publishedText = row.publishedAt
    ? formatStoryTime(row.publishedAt, row.exactTime ?? row.publishedAt.includes('T'))
    : '';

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
            href={marketHref(issue.id)}
            onClick={(e) => followLink(e, () => onGoMarket(issue.id))}
            className="font-serif-headline font-semibold text-[var(--ink-primary)] hover:underline"
          >
            股市 · {issue.date}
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
            <span>股市 · 券商晨会</span>
            {isPreEdition && <span>晨报出刊前</span>}
            {row.stance && <span>{row.stance}</span>}
          </div>
          <h1 id="broker-detail-heading" tabIndex={-1}>
            {heading}
          </h1>
          <div className="reading-story-meta">
            {publishedText ? (
              <time dateTime={row.publishedAt}>
                {row.sourceType === '媒体转述' && '晨会收录 '}{publishedText}
              </time>
            ) : <span>{formatMastheadDate(issue.date)}</span>}
            {row.sourceName && <span>{row.sourceName}</span>}
            {row.sourceType && <span>{row.sourceType}</span>}
            {row.sourceType === '微信公众号原文' && row.wechatAccount && <span>{row.wechatAccount}</span>}
            {linkedStory && (
              <a
                href={storyHref(issue.id, linkedStory)}
                onClick={(e) => followLink(e, () => onOpenStory(linkedStory, issue.id))}
                className="inline-flex items-center gap-1 font-semibold text-[var(--accent-coral-deep)] hover:underline"
              >
                {isPreEdition ? '打开关联机构观点' : '打开关联日报稿件'}{' '}
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </a>
            )}
          </div>
        </header>

        <div className="reading-detail-grid">
          <article className="reading-detail-prose" aria-labelledby="broker-detail-heading">
            {row.status !== 'verified' ? (
              <section className="reading-limited-banner" role="note">
                <p>{row.pendingReason || '本期档案暂未核实该机构当日晨会材料。'}</p>
              </section>
            ) : (
              <>
                {guideParagraphs.length > 0 && (
                  <section className="reading-guide-card" aria-labelledby="broker-guide-heading">
                    <h2
                      id="broker-guide-heading"
                      className="font-ui mb-2 text-[12px] font-bold tracking-[0.1em] uppercase text-[var(--accent-coral-deep)]"
                    >
                      晨会导读
                    </h2>
                    <div className="reading-prose">
                      {guideParagraphs.map((line, i) => (
                        <p key={i}>{line}</p>
                      ))}
                    </div>
                  </section>
                )}

                {row.sourceSection && row.sourceType !== '媒体转述' && !row.theme && row.sourceSection !== row.meetingTitle && (
                  <p className="font-ui mb-4 text-[13px] font-medium text-[var(--accent-coral-deep)]">
                    晨会主题：{row.sourceSection}
                  </p>
                )}

                {judgmentParagraphs.length > 0 && (
                  <section className="reading-section-block" aria-labelledby="broker-judgment-heading">
                    <h2 id="broker-judgment-heading" className="reading-section-title">
                      核心观点
                    </h2>
                    <div className="reading-prose">
                      {judgmentParagraphs.map((para, idx) => (
                        <p key={idx} className="reading-para-block font-medium text-[var(--ink-primary)]">
                          {para}
                        </p>
                      ))}
                    </div>
                  </section>
                )}

                {reasonParagraphs.length > 0 && (
                  <section className="reading-section-block" aria-labelledby="broker-reason-heading">
                    <h2 id="broker-reason-heading" className="reading-section-title">
                      判断依据
                    </h2>
                    <div className="reading-prose">
                      {reasonParagraphs.map((para, idx) => (
                        <p key={idx} className="reading-para-block">
                          {para}
                        </p>
                      ))}
                    </div>
                  </section>
                )}

                {row.reportReference && (
                  <section className="reading-section-block" aria-labelledby="broker-report-heading">
                    <h2 id="broker-report-heading" className="reading-section-title">观点出处</h2>
                    <a className="font-medium text-[var(--accent-coral-deep)] leading-relaxed hover:underline"
                      href={row.reportReference.url} target="_blank" rel="noopener noreferrer">
                      《{row.reportReference.title}》<ArrowUpRight size={15} className="inline" aria-hidden="true" />
                    </a>
                    <div className="reading-story-meta mt-2">
                      {row.reportReference.reportDate && (
                        <time dateTime={row.reportReference.reportDate}>研报发布 {row.reportReference.reportDate}</time>
                      )}
                      <time dateTime={row.reportReference.columnDate}>
                        {row.reportReference.column}专栏刊载 {row.reportReference.columnDate}
                      </time>
                    </div>
                  </section>
                )}

                {compiledParagraphs.length > 0 ? (
                  <section className="reading-section-block" aria-labelledby="broker-body-heading">
                    <h2 id="broker-body-heading" className="reading-section-title">
                      {row.fullTextVerified
                        ? row.sourceType === '媒体转述' ? '媒体转述 · 完整小节' : '晨会原稿 · 全文'
                        : '晨会纪要正文'}
                    </h2>
                    <div className="reading-prose">
                      {row.fullTextVerified && (
                        <p className="font-ui mb-4 text-[13px] text-[var(--ink-muted)]">
                          {row.sourceName}《{row.meetingTitle}》
                          {row.sourceType === '媒体转述' && (
                            <><br />{row.name} · {row.sourceSection}（媒体转述，非券商原稿）</>
                          )}
                        </p>
                      )}
                      {compiledParagraphs.map((para, idx) => (
                        <p key={idx} className="reading-para-block">
                          <span>{para.text}</span>
                          {para.sources.length > 0 && (
                            <span className="reading-para-sources">
                              {para.sources.map((src) => (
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
                            </span>
                          )}
                        </p>
                      ))}
                    </div>
                  </section>
                ) : bodyParagraphs.length > 0 ? (
                  <section className="reading-section-block" aria-labelledby="broker-archive-heading">
                    <h2 id="broker-archive-heading" className="reading-section-title">
                      入档纪要内容
                    </h2>
                    <div className="reading-prose">
                      {bodyParagraphs.map((para, idx) => (
                        <p key={idx} className="reading-para-block">
                          {para}
                        </p>
                      ))}
                    </div>
                  </section>
                ) : null}

                {row.supplementaryTopics.length > 0 && (
                  <section className="reading-section-block" aria-labelledby="broker-topics-heading">
                    <h2 id="broker-topics-heading" className="reading-section-title">
                      补充主题
                    </h2>
                    <ul className="space-y-3">
                      {row.supplementaryTopics.map((topic, idx) => (
                        <li
                          key={idx}
                          className="border-l-2 border-[var(--rule-strong)] bg-[var(--paper-soft)]/70 px-4 py-3"
                        >
                          {topic.title && (
                            <h3 className="font-serif-headline text-[16px] font-semibold text-[var(--ink-primary)]">
                              {topic.title}
                            </h3>
                          )}
                          {topic.summary && (
                            <p className="reading-prose mt-1">{topic.summary}</p>
                          )}
                          {topic.locator && (
                            <p className="font-ui mt-2 text-[12px] leading-relaxed text-[var(--ink-muted)]">
                              原文定位　{topic.locator}
                            </p>
                          )}
                          {topic.sourceUrl && (
                            <a
                              href={topic.sourceUrl}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="reading-para-source-link mt-2"
                            >
                              <span>{topic.sourceName || '原文链接'}</span>
                              <ArrowUpRight size={11} aria-hidden="true" />
                            </a>
                          )}
                        </li>
                      ))}
                    </ul>
                  </section>
                )}

                {row.locators.length > 0 && (
                  <section className="reading-research" aria-labelledby="broker-locator-heading">
                    <h2 id="broker-locator-heading">核验定位</h2>
                    <ul className="reading-reasons mt-2 space-y-1.5">
                      {row.locators.map((locator, idx) => (
                        <li key={idx} className="text-[15px] leading-[1.75] text-[var(--ink-body)]">
                          “{locator}”
                        </li>
                      ))}
                    </ul>
                  </section>
                )}
              </>
            )}
          </article>

          <aside className="reading-sources" aria-labelledby="broker-sources-heading">
            <div className="reading-sources-heading">
              <h2 id="broker-sources-heading">来源与核验</h2>
              {sources.length > 0 && <span>{sources.length} 个链接</span>}
            </div>
            {sources.length > 0 ? (
              <ul>
                {sources.map((src) => (
                  <li key={src.url}>
                    <a href={src.url} target="_blank" rel="noopener noreferrer">
                      {src.name}
                      <ArrowUpRight size={16} aria-hidden="true" />
                    </a>
                    {src.publishedAt && (
                      <time dateTime={src.publishedAt}>
                        {formatStoryTime(src.publishedAt, src.publishedAt.includes('T'))}
                      </time>
                    )}
                    {src.angle && <p>{src.angle}</p>}
                    {src.locator && <p>原文定位 · {src.locator}</p>}
                  </li>
                ))}
              </ul>
            ) : (
              <p>本条暂未登记可打开的外部核验链接。</p>
            )}
          </aside>
        </div>
      </main>

      <nav className="wb-mobile-reader-tools" aria-label="晨会阅读工具">
        <button type="button" onClick={onBack}>
          <ArrowLeft size={17} aria-hidden="true" />
          返回
        </button>
        <button type="button" onClick={onCopyLink}>
          <Link2 size={17} aria-hidden="true" />
          分享链接
        </button>
        {primaryUrl && (
          <a href={primaryUrl} target="_blank" rel="noreferrer">
            <ArrowUpRight size={17} aria-hidden="true" />
            原文
          </a>
        )}
      </nav>
    </div>
  );
}
