import { Fragment, useEffect, useRef, useState, type MouseEvent, type ReactNode } from 'react';
import { ArrowUpRight, ChevronDown, ChevronRight, ChevronUp } from 'lucide-react';
import type {
  AihotBlock,
  AihotInlineNode,
  AihotPage,
  AihotPublicationPart,
  AihotRelatedReport,
  AihotSection,
  WorkbenchFeatureEvent,
} from '../types/news';
import { featureHref, findFeatureEvent, safeLink } from '../utils/reading';
import '../styles/aihot-reader.css';


type XWidgets = {
  widgets: { createTweet: (id: string, element: HTMLElement, options: { dnt: boolean }) => Promise<unknown> };
};

let xWidgets: Promise<XWidgets> | undefined;

function loadXWidgets(): Promise<XWidgets> {
  const target = window as Window & { twttr?: XWidgets };
  if (target.twttr?.widgets) return Promise.resolve(target.twttr);
  if (xWidgets) return xWidgets;
  xWidgets = new Promise<XWidgets>((resolve, reject) => {
    const script = document.createElement('script');
    script.src = 'https://platform.twitter.com/widgets.js';
    script.async = true;
    script.onload = () => {
      if (target.twttr?.widgets) resolve(target.twttr);
      else reject(new Error('X widgets unavailable'));
    };
    script.onerror = () => { script.remove(); reject(new Error('X widgets unavailable')); };
    document.head.append(script);
  }).catch((error: unknown) => {
    xWidgets = undefined;
    throw error;
  });
  return xWidgets;
}

function OfficialXPost({ url, text }: { url: string; text: string }) {
  const post = /^https:\/\/(?:x\.com|twitter\.com)\/[A-Za-z0-9_]+\/status\/(\d{8,25})$/.exec(url);
  const id = post?.[1];
  const container = useRef<HTMLDivElement>(null);
  const [enabled, setEnabled] = useState(false);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const element = container.current;
    if (!enabled || !id || !element) return;
    let active = true;
    loadXWidgets().then(async ({ widgets }) => {
      if (active && !await widgets.createTweet(id, element, { dnt: true })) setFailed(true);
    }).catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [enabled, id]);
  if (!id) return null;
  return (
    <section className="my-5" aria-label="来源方嵌入">
      {!enabled && (
        <button type="button" onClick={() => setEnabled(true)} className="mr-3 underline">
          加载 X 原帖与媒体
        </button>
      )}
      <a href={url} target="_blank" rel="noopener noreferrer" className="underline">{text}</a>
      {failed && <p role="status">播放器暂不可用，可通过原帖查看。</p>}
      <div ref={container} />
    </section>
  );
}

function followInternal(e: MouseEvent<HTMLAnchorElement>, action: () => void) {
  if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  action();
}

function resolveAihotInSiteFeature(
  url: string | undefined,
  allEvents: WorkbenchFeatureEvent[],
  explicitId?: string,
): WorkbenchFeatureEvent | undefined {
  if (explicitId) {
    const byExplicit =
      findFeatureEvent(allEvents, `aihot-item-${explicitId}`) ??
      findFeatureEvent(allEvents, `aihot-${explicitId}`) ??
      findFeatureEvent(allEvents, explicitId);
    if (byExplicit) return byExplicit;
  }
  const safe = safeLink(url);
  if (!safe) return undefined;
  try {
    const parsed = new URL(safe);
    if (parsed.hostname !== 'aihot.news' && parsed.hostname !== 'www.aihot.news') return undefined;
    const itemMatch = /^\/items\/([A-Za-z0-9_-]{1,100})\/?$/.exec(parsed.pathname);
    if (itemMatch) {
      return (
        findFeatureEvent(allEvents, `aihot-item-${itemMatch[1]}`) ??
        findFeatureEvent(allEvents, `company-item-${itemMatch[1]}`)
      );
    }
    const storyMatch = /^\/story\/([A-Za-z0-9_-]{1,100})\/?$/.exec(parsed.pathname);
    if (storyMatch) {
      return findFeatureEvent(allEvents, `aihot-${storyMatch[1]}`);
    }
  } catch {
    return undefined;
  }
  return undefined;
}

export function renderInlineNodes(
  nodes: AihotInlineNode[] | undefined,
  keyPrefix = 'in',
  options?: {
    allEvents?: WorkbenchFeatureEvent[];
    onOpenFeature?: (id: string) => void;
  },
): ReactNode {
  if (!Array.isArray(nodes) || nodes.length === 0) return null;
  return nodes.map((node, index) => {
    const key = `${keyPrefix}-${index}`;
    if (!node || typeof node !== 'object') return null;

    if (!node.tag) {
      return typeof node.text === 'string' ? <Fragment key={key}>{node.text}</Fragment> : null;
    }

    const tag = node.tag.toLowerCase();
    const children = node.children
      ? renderInlineNodes(node.children, key, options)
      : node.text ?? null;

    if (tag === 'br') {
      return <br key={key} />;
    }
    if (tag === 'img') {
      const src = safeLink(node.photo?.src || node.photo?.url);
      if (!src) return null;
      return (
        <img
          key={key}
          src={src}
          alt={node.photo?.alt ?? ''}
          loading="lazy"
          decoding="async"
          referrerPolicy="no-referrer"
        />
      );
    }
    if (tag === 'a') {
      const href = safeLink(node.url);
      if (!href) return <Fragment key={key}>{children}</Fragment>;
      const matched =
        options?.allEvents && options?.onOpenFeature
          ? resolveAihotInSiteFeature(href, options.allEvents)
          : undefined;
      if (matched && options?.onOpenFeature) {
        return (
          <a
            key={key}
            href={featureHref(matched.id)}
            onClick={(e) => followInternal(e, () => options.onOpenFeature!(matched.id))}
          >
            {children}
          </a>
        );
      }
      return (
        <a key={key} href={href} target="_blank" rel="noopener noreferrer">
          {children}
        </a>
      );
    }
    if (tag === 'strong' || tag === 'b') {
      return <strong key={key}>{children}</strong>;
    }
    if (tag === 'em' || tag === 'i') {
      return <em key={key}>{children}</em>;
    }
    if (tag === 'u') {
      return <u key={key}>{children}</u>;
    }
    if (tag === 'code') {
      return <code key={key}>{children}</code>;
    }
    if (tag === 'sup') {
      return <sup key={key}>{children}</sup>;
    }
    return <Fragment key={key}>{children}</Fragment>;
  });
}

function renderHeadingTag(
  level: number | undefined,
  id: string | undefined,
  content: ReactNode,
  key: string,
) {
  const clamped = Math.min(6, Math.max(2, Math.round(level ?? 2)));
  if (clamped === 2) return <h2 key={key} id={id}>{content}</h2>;
  if (clamped === 3) return <h3 key={key} id={id}>{content}</h3>;
  if (clamped === 4) return <h4 key={key} id={id}>{content}</h4>;
  if (clamped === 5) return <h5 key={key} id={id}>{content}</h5>;
  return <h6 key={key} id={id}>{content}</h6>;
}

function CodeBlock({ code }: { code: string }) {
  const [status, setStatus] = useState<'idle' | 'copied' | 'error'>('idle');
  const timerRef = useRef<number | undefined>(undefined);

  useEffect(() => {
    return () => {
      if (timerRef.current !== undefined) window.clearTimeout(timerRef.current);
    };
  }, []);

  const handleCopy = async () => {
    if (timerRef.current !== undefined) {
      window.clearTimeout(timerRef.current);
      timerRef.current = undefined;
    }
    let ok = true;
    try {
      if (!navigator.clipboard?.writeText) {
        throw new Error('Clipboard API unavailable');
      }
      await navigator.clipboard.writeText(code);
    } catch {
      ok = false;
    }
    setStatus(ok ? 'copied' : 'error');
    timerRef.current = window.setTimeout(() => {
      timerRef.current = undefined;
      setStatus('idle');
    }, ok ? 1500 : 2400);
  };

  return (
    <div className="code-block">
      <div className="code-block-head">
        <span>代码</span>
        <button
          type="button"
          className="code-block-copy"
          aria-label="复制代码"
          data-status={status === 'idle' ? undefined : status}
          onClick={() => void handleCopy()}
        >
          {status === 'copied' ? '已复制' : status === 'error' ? '请手动复制' : '复制'}
        </button>
      </div>
      <pre>
        <code>{code}</code>
      </pre>
    </div>
  );
}

export function OrderedBodyBlocks({
  blocks,
  keyPrefix = 'blk',
  allEvents,
  onOpenFeature,
  showImageCredit = false,
}: {
  blocks: AihotBlock[] | undefined;
  keyPrefix?: string;
  allEvents?: WorkbenchFeatureEvent[];
  onOpenFeature?: (id: string) => void;
  showImageCredit?: boolean;
}) {
  if (!Array.isArray(blocks) || blocks.length === 0) return null;
  const inlineOpts = { allEvents, onOpenFeature };

  return (
    <>
      {blocks.map((block, index) => {
        const key = `${keyPrefix}-${index}`;
        if (!block || typeof block !== 'object') return null;
        const kind = block.kind;

        if (kind === 'paragraph') {
          const content = block.inline?.length
            ? renderInlineNodes(block.inline, key, inlineOpts)
            : block.text;
          if (!content) return null;
          return <p key={key}>{content}</p>;
        }

        if (kind === 'heading') {
          const content = block.inline?.length
            ? renderInlineNodes(block.inline, key, inlineOpts)
            : block.text;
          if (!content) return null;
          return renderHeadingTag(block.level, block.id, content, key);
        }

        if (kind === 'quote') {
          if (block.blocks?.length) {
            return (
              <blockquote key={key}>
                <OrderedBodyBlocks
                  blocks={block.blocks}
                  keyPrefix={`${key}-q`}
                  allEvents={allEvents}
                  onOpenFeature={onOpenFeature}
                  showImageCredit={showImageCredit}
                />
              </blockquote>
            );
          }
          if (block.text?.trim()) {
            return (
              <blockquote key={key}>
                <p>{block.text}</p>
              </blockquote>
            );
          }
          return null;
        }

        if (kind === 'list') {
          const ListTag = block.ordered ? 'ol' : 'ul';
          if (block.entries?.length) {
            return (
              <ListTag key={key}>
                {block.entries.map((entry, idx) => (
                  <li key={`${key}-li-${idx}`}>
                    {entry.blocks?.length ? (
                      <OrderedBodyBlocks
                        blocks={entry.blocks}
                        keyPrefix={`${key}-li-${idx}`}
                        allEvents={allEvents}
                        onOpenFeature={onOpenFeature}
                        showImageCredit={showImageCredit}
                      />
                    ) : entry.inline?.length ? (
                      renderInlineNodes(entry.inline, `${key}-li-${idx}`, inlineOpts)
                    ) : (
                      entry.text
                    )}
                  </li>
                ))}
              </ListTag>
            );
          }
          if (block.items?.length) {
            return (
              <ListTag key={key}>
                {block.items.map((item, idx) => (
                  <li key={`${key}-item-${idx}`}>{item}</li>
                ))}
              </ListTag>
            );
          }
          return null;
        }

        if (kind === 'image') {
          const rawSrc = block.photo?.src || block.photo?.url;
          const src = rawSrc?.startsWith('./media/') ? rawSrc : safeLink(rawSrc);
          if (!src) return null;
          const alt = block.photo?.alt ?? '';
          const hasCaptionBlocks = Array.isArray(block.captionBlocks) && block.captionBlocks.length > 0;
          const captionText = block.photo?.caption?.trim();
          const credit = showImageCredit ? block.photo?.credit?.trim() : '';
          const photoSourceUrl = showImageCredit ? safeLink(block.photo?.sourceUrl) : undefined;
          const hasCaption = Boolean(hasCaptionBlocks || captionText || credit);
          const imgEl = (
            <img
              src={src}
              alt={alt}
              loading="lazy"
              decoding="async"
              referrerPolicy="no-referrer"
            />
          );
          if (block.container === 'p' && !hasCaption) {
            return (
              <div key={key} className="aihot-img-wrap">
                {imgEl}
              </div>
            );
          }
          return (
            <figure key={key}>
              {imgEl}
              {hasCaption && (
                <figcaption>
                  {hasCaptionBlocks ? (
                    <OrderedBodyBlocks
                      blocks={block.captionBlocks}
                      keyPrefix={`${key}-cap`}
                      allEvents={allEvents}
                      onOpenFeature={onOpenFeature}
                    />
                  ) : (
                    captionText && <span>{captionText}</span>
                  )}
                  {credit && (
                    <span>
                      {captionText || hasCaptionBlocks ? ' · ' : ''}
                      {photoSourceUrl ? (
                        <a href={photoSourceUrl} target="_blank" rel="noopener noreferrer">
                          {credit}
                        </a>
                      ) : (
                        credit
                      )}
                    </span>
                  )}
                </figcaption>
              )}
            </figure>
          );
        }

        if (kind === 'table') {
          if (block.tableRows?.length) {
            const theadRows = block.tableRows.filter((r) => r.group === 'thead');
            const tbodyRows = block.tableRows.filter((r) => r.group !== 'thead' && r.group !== 'tfoot');
            const tfootRows = block.tableRows.filter((r) => r.group === 'tfoot');
            const renderRow = (row: (typeof block.tableRows)[number], rIdx: number, prefix: string) => (
              <tr key={`${prefix}-${rIdx}`}>
                {row.cells.map((cell, cIdx) => {
                  const CellTag = cell.tag === 'th' ? 'th' : 'td';
                  const cellContent = cell.inline?.length
                    ? renderInlineNodes(cell.inline, `${prefix}-${rIdx}-${cIdx}`, inlineOpts)
                    : cell.text ?? '';
                  return <CellTag key={`${prefix}-${rIdx}-${cIdx}`}>{cellContent}</CellTag>;
                })}
              </tr>
            );
            return (
              <div key={key} className="aihot-table-wrap">
                <table>
                  {theadRows.length > 0 && (
                    <thead>{theadRows.map((r, i) => renderRow(r, i, `${key}-th`))}</thead>
                  )}
                  {tbodyRows.length > 0 && (
                    <tbody>{tbodyRows.map((r, i) => renderRow(r, i, `${key}-tb`))}</tbody>
                  )}
                  {tfootRows.length > 0 && (
                    <tfoot>{tfootRows.map((r, i) => renderRow(r, i, `${key}-tf`))}</tfoot>
                  )}
                </table>
              </div>
            );
          }

          if (block.headers?.length || block.rows?.length) {
            return (
              <div key={key} className="aihot-table-wrap">
                <table>
                  {block.headers && block.headers.length > 0 && (
                    <thead>
                      <tr>
                        {block.headers.map((header, hIdx) => (
                          <th key={`${key}-h-${hIdx}`}>{header}</th>
                        ))}
                      </tr>
                    </thead>
                  )}
                  {block.rows && block.rows.length > 0 && (
                    <tbody>
                      {block.rows.map((row, rIdx) => (
                        <tr key={`${key}-r-${rIdx}`}>
                          {row.map((cell, cIdx) => (
                            <td key={`${key}-r-${rIdx}-c-${cIdx}`}>{cell}</td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  )}
                </table>
              </div>
            );
          }
          return null;
        }

        if (kind === 'code') {
          if (!block.text) return null;
          return <CodeBlock key={key} code={block.text} />;
        }

        if (kind === 'separator') {
          return <hr key={key} />;
        }

        return null;
      })}
    </>
  );
}

function partPlainText(part: AihotPublicationPart): string {
  if (part.text) return part.text.trim();
  return (part.inline ?? [])
    .map((n) => n.text ?? '')
    .join('')
    .trim();
}

function isExactDateTime(value: string | undefined): value is string {
  if (!value) return false;
  const trimmed = value.trim();
  if (!trimmed || /^\d{4}-\d{2}-\d{2}$/.test(trimmed)) return false;
  return (trimmed.includes('T') || /\d{2}:\d{2}/.test(trimmed)) && Number.isFinite(Date.parse(trimmed));
}

function formatTimeAgoZh(iso: string): string | null {
  const ts = Date.parse(iso);
  if (!Number.isFinite(ts)) return null;
  const diffMs = Date.now() - ts;
  if (diffMs < 0) return null;
  const diffSec = Math.floor(diffMs / 1000);
  if (diffSec < 60) return '刚刚';
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin} 分钟前`;
  const diffHour = Math.floor(diffMin / 60);
  if (diffHour < 24) return `${diffHour} 小时前`;
  const diffDay = Math.floor(diffHour / 24);
  if (diffDay < 30) return `${diffDay} 天前`;
  const diffMonth = Math.floor(diffDay / 30);
  if (diffMonth < 12) return `${diffMonth} 个月前`;
  const diffYear = Math.floor(diffDay / 365);
  return `${diffYear} 年前`;
}

function isVerdictPart(part: AihotPublicationPart): { selected?: boolean; score?: string } | null {
  const txt = partPlainText(part);
  if (txt === '精选') return { selected: true };
  const scoreMatch = /^AI\s*评分\s*(\d+(?:\.\d+)?)$/.exec(txt);
  if (scoreMatch) return { score: scoreMatch[1] };
  return null;
}

function RelatedReportsSection({
  section,
  allEvents,
  onOpenFeature,
}: {
  section: AihotSection;
  allEvents: WorkbenchFeatureEvent[];
  onOpenFeature: (id: string) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const heading = section.heading?.trim();
  const reports = Array.isArray(section.reports) ? section.reports : [];
  const fallbackHref = safeLink(section.fallbackUrl);

  // Case 1: Section has explicit blocks (e.g. "事件后续 · 1")
  if (section.blocks && section.blocks.length > 0 && reports.length === 0) {
    const viewAllLink = section.links?.[0];
    const viewAllHref = safeLink(viewAllLink?.url);
    const viewAllMatched = resolveAihotInSiteFeature(viewAllHref, allEvents);
    return (
      <section className="aihot-related-story">
        <div className="aihot-related-story-head">
          {heading && <h2>{heading}</h2>}
          {viewAllLink && viewAllHref && (
            viewAllMatched ? (
              <a
                href={featureHref(viewAllMatched.id)}
                onClick={(e) => followInternal(e, () => onOpenFeature(viewAllMatched.id))}
                className="aihot-related-story-all"
              >
                {viewAllLink.text}
                <ChevronRight size={14} aria-hidden="true" />
              </a>
            ) : (
              <a
                href={viewAllHref}
                target="_blank"
                rel="noopener noreferrer"
                className="aihot-related-story-all"
              >
                {viewAllLink.text}
                <ChevronRight size={14} aria-hidden="true" />
              </a>
            )
          )}
        </div>
        <div className="aihot-prose">
          <OrderedBodyBlocks
            blocks={section.blocks}
            keyPrefix="rr-blk"
            allEvents={allEvents}
            onOpenFeature={onOpenFeature}
          />
        </div>
      </section>
    );
  }

  // Case 2: Section has real reports[] -> collapsible disclosure in API order
  if (reports.length > 0) {
    return (
      <section className="aihot-related-reports" aria-label={heading || '相关报道'}>
        <button
          type="button"
          className="aihot-reports-toggle"
          aria-expanded={expanded}
          onClick={() => setExpanded((prev) => !prev)}
        >
          <span>{heading || `${reports.length} 篇报道`}</span>
          {expanded ? <ChevronUp size={14} aria-hidden="true" /> : <ChevronDown size={14} aria-hidden="true" />}
        </button>
        {expanded && (
          <ul className="aihot-reports-list">
            {reports.map((report: AihotRelatedReport, idx: number) => {
              const matched = resolveAihotInSiteFeature(report.url, allEvents, report.id);
              const reportHref = matched ? featureHref(matched.id) : safeLink(report.url);
              const origHref = safeLink(report.originalUrl);
              return (
                <li key={report.id || `${idx}-${report.title}`} className="aihot-report-row">
                  <div className="aihot-report-main">
                    {report.sourceName && (
                      <span className="aihot-report-source">{report.sourceName}</span>
                    )}
                    {reportHref ? (
                      matched ? (
                        <a
                          href={reportHref}
                          onClick={(e) => followInternal(e, () => onOpenFeature(matched.id))}
                          className="aihot-report-title"
                        >
                          {report.title}
                        </a>
                      ) : (
                        <a
                          href={reportHref}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="aihot-report-title"
                        >
                          {report.title}
                        </a>
                      )
                    ) : (
                      <span className="aihot-report-title">{report.title}</span>
                    )}
                  </div>
                  {origHref && (
                    <a
                      href={origHref}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="aihot-report-orig"
                      aria-label={`打开原文：${report.title}`}
                      title="打开原文"
                    >
                      <span>原文</span>
                      <ArrowUpRight size={13} aria-hidden="true" />
                    </a>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </section>
    );
  }

  // Case 3: No reports & no blocks -> real fallbackUrl link (never a dead button)
  if (heading && fallbackHref) {
    return (
      <section className="aihot-related-reports" aria-label={heading}>
        <a
          href={fallbackHref}
          target="_blank"
          rel="noopener noreferrer"
          className="aihot-reports-fallback"
        >
          <span>{heading}</span>
          <ArrowUpRight size={13} aria-hidden="true" />
        </a>
      </section>
    );
  }

  return null;
}

interface AihotPageReaderProps {
  page: AihotPage;
  headingId?: string;
  allEvents: WorkbenchFeatureEvent[];
  onOpenFeature: (id: string) => void;
  originalUrl?: string;
}

export function AihotPageReader({
  page,
  headingId = 'feature-detail-heading',
  allEvents,
  onOpenFeature,
  originalUrl,
}: AihotPageReaderProps) {
  const parts = Array.isArray(page.publicationParts) ? page.publicationParts : [];
  let hasSelectedBadge = false;
  let scoreValue: string | undefined;
  const metaParts: AihotPublicationPart[] = [];
  for (const part of parts) {
    const verdict = isVerdictPart(part);
    if (verdict?.selected) {
      hasSelectedBadge = true;
    } else if (verdict?.score) {
      scoreValue = verdict.score;
    } else {
      metaParts.push(part);
    }
  }

  const hasRelativePart = metaParts.some((part) =>
    /(?:刚刚|(?:秒|分钟|小时|天|周|个月|年)前)/.test(partPlainText(part)),
  );
  const relativeTime =
    !hasRelativePart && isExactDateTime(page.publishedAt)
      ? formatTimeAgoZh(page.publishedAt)
      : null;
  const firstTimeIdx = metaParts.findIndex((part) => part.kind === 'time');

  const sections = Array.isArray(page.sections) ? page.sections : [];
  const reasonSection = sections.find((s) => s.kind === 'reason');
  const topicsSection = sections.find((s) => s.kind === 'topics');
  const safeOriginal = safeLink(originalUrl || page.source?.url);
  const hasRightRail = Boolean(
    safeOriginal ||
      reasonSection ||
      (topicsSection && topicsSection.links && topicsSection.links.length > 0) ||
      hasSelectedBadge ||
      scoreValue,
  );

  const verdictBadges = (hasSelectedBadge || scoreValue) && (
    <>
      {hasSelectedBadge && <span className="aihot-badge-selected">精选</span>}
      {scoreValue && (
        <span className="aihot-badge-score">
          AI 评分 <b>{scoreValue}</b>
        </span>
      )}
    </>
  );

  return (
    <div className="aihot-reader-root">
      <div className={`aihot-item-layout${hasRightRail ? '' : ' is-single-col'}`}>
        <article className="aihot-item-main" aria-labelledby={headingId}>
          {(metaParts.length > 0 || hasSelectedBadge || scoreValue) && (
            <div className="aihot-pub-meta">
              {metaParts.map((part, idx) => {
                const content = part.inline?.length
                  ? renderInlineNodes(part.inline, `pub-${idx}`, { allEvents, onOpenFeature })
                  : part.text;
                if (!content) return null;
                if (part.kind === 'time') {
                  return (
                    <Fragment key={idx}>
                      <time dateTime={page.publishedAt} className="aihot-pub-time">
                        {content}
                      </time>
                      {idx === firstTimeIdx && relativeTime && <span>· {relativeTime}</span>}
                    </Fragment>
                  );
                }
                return (
                  <span key={idx} className={idx === 0 ? 'aihot-pub-source' : undefined}>
                    {content}
                  </span>
                );
              })}
              {verdictBadges && (
                <span className="aihot-inline-flex-only items-center gap-1.5 ml-1">
                  {verdictBadges}
                </span>
              )}
            </div>
          )}

          <h1 id={headingId} tabIndex={-1} className="aihot-title">
            {page.titleInline?.length
              ? renderInlineNodes(page.titleInline, 'title', { allEvents, onOpenFeature })
              : page.title}
          </h1>

          {sections.map((section, sIdx) => {
            const skey = `sec-${sIdx}-${section.kind}`;

            if (section.kind === 'subtitle') {
              const firstBlock = section.blocks?.[0];
              if (!firstBlock) return null;
              return (
                <p key={skey} className="aihot-subtitle">
                  {firstBlock.inline?.length
                    ? renderInlineNodes(firstBlock.inline, skey, { allEvents, onOpenFeature })
                    : firstBlock.text}
                </p>
              );
            }

            if (section.kind === 'guide') {
              return (
                <section key={skey} className="aihot-guide-section">
                  {section.heading && <div className="aihot-guide-heading">{section.heading}</div>}
                  <div className="aihot-guide-body">
                    <OrderedBodyBlocks
                      blocks={section.blocks}
                      keyPrefix={skey}
                      allEvents={allEvents}
                      onOpenFeature={onOpenFeature}
                    />
                  </div>
                </section>
              );
            }

            if (section.kind === 'reason') {
              return (
                <section key={skey} className="aihot-reason-section aihot-inline-only">
                  {section.heading && <div className="aihot-reason-heading">{section.heading}</div>}
                  <div className="aihot-reason-body">
                    <OrderedBodyBlocks
                      blocks={section.blocks}
                      keyPrefix={skey}
                      allEvents={allEvents}
                      onOpenFeature={onOpenFeature}
                    />
                  </div>
                </section>
              );
            }

            if (section.kind === 'related-reports') {
              return (
                <RelatedReportsSection
                  key={skey}
                  section={section}
                  allEvents={allEvents}
                  onOpenFeature={onOpenFeature}
                />
              );
            }

            if (section.kind === 'body') {
              const variants = Array.isArray(section.variants) ? section.variants : [];
              const notices = Array.isArray(section.notices) ? section.notices : [];
              return (
                <section key={skey} className="aihot-body-section">
                  {(section.heading || variants.length > 0) && (
                    <div className="aihot-body-bar">
                      {section.heading && <span className="aihot-body-label">{section.heading}</span>}
                      {variants.length > 0 && (
                        <div className="aihot-variant-tabs" aria-label="正文语言">
                          {variants.map((variant, vIdx) => {
                            const href = safeLink(variant.url);
                            if (variant.current || !href) {
                              return (
                                <span
                                  key={vIdx}
                                  aria-current={variant.current ? 'page' : undefined}
                                  className={`aihot-variant-tab${variant.current ? ' is-current' : ''}`}
                                >
                                  {variant.text}
                                </span>
                              );
                            }
                            return (
                              <a
                                key={vIdx}
                                href={href}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="aihot-variant-tab"
                              >
                                {variant.text}
                              </a>
                            );
                          })}
                        </div>
                      )}
                    </div>
                  )}
                  {notices.length > 0 && (
                    <div className="aihot-body-notice">
                      <OrderedBodyBlocks
                        blocks={notices}
                        keyPrefix={`${skey}-notice`}
                        allEvents={allEvents}
                        onOpenFeature={onOpenFeature}
                      />
                    </div>
                  )}
                  <div className="aihot-prose">
                    <OrderedBodyBlocks
                      blocks={section.blocks}
                      keyPrefix={`${skey}-body`}
                      allEvents={allEvents}
                      onOpenFeature={onOpenFeature}
                    />
                  </div>
                </section>
              );
            }

            if (section.kind === 'gallery') {
              return (
                <section key={skey} className="aihot-gallery aihot-prose">
                  <OrderedBodyBlocks
                    blocks={section.blocks}
                    keyPrefix={skey}
                    allEvents={allEvents}
                    onOpenFeature={onOpenFeature}
                  />
                </section>
              );
            }

            if (section.kind === 'quoted-post') {
              return (
                <section key={skey} className="aihot-quoted-post">
                  {section.headingInline?.length && (
                    <div className="aihot-quoted-head">
                      {renderInlineNodes(section.headingInline, `${skey}-qh`, {
                        allEvents,
                        onOpenFeature,
                      })}
                    </div>
                  )}
                  <div className="aihot-prose">
                    <OrderedBodyBlocks
                      blocks={section.blocks}
                      keyPrefix={skey}
                      allEvents={allEvents}
                      onOpenFeature={onOpenFeature}
                    />
                  </div>
                </section>
              );
            }

            if (section.kind === 'x-embed') {
              const link = section.links?.[0];
              return link ? <OfficialXPost key={skey} url={link.url} text={link.text} /> : null;
            }

            if (section.kind === 'source') {
              return (
                <div key={skey} className="aihot-source-section">
                  <OrderedBodyBlocks
                    blocks={section.blocks}
                    keyPrefix={skey}
                    allEvents={allEvents}
                    onOpenFeature={onOpenFeature}
                  />
                </div>
              );
            }

            if (section.kind === 'topics') {
              const links = (section.links ?? []).filter((l) => Boolean(safeLink(l.url)));
              if (links.length === 0) return null;
              return (
                <div key={skey} className="aihot-topics-list aihot-topics-inline aihot-inline-flex-only">
                  {links.map((link, lIdx) => (
                    <a
                      key={lIdx}
                      href={safeLink(link.url)}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="aihot-chip"
                    >
                      {link.text}
                    </a>
                  ))}
                </div>
              );
            }

            if (section.kind === 'related-story') {
              const links = (section.links ?? []).filter((l) => Boolean(safeLink(l.url)));
              if (links.length === 0) return null;
              const viewAll = links.find((l) => l.text.includes('查看完整事件'));
              const storyItems = links.filter((l) => l !== viewAll);
              const renderStoryLink = (
                link: { text: string; url: string },
                className: string,
                withChevron = false,
                k?: string | number,
              ) => {
                const safeHref = safeLink(link.url);
                if (!safeHref) return null;
                const matched = resolveAihotInSiteFeature(safeHref, allEvents);
                if (matched) {
                  return (
                    <a
                      key={k}
                      href={featureHref(matched.id)}
                      onClick={(e) => followInternal(e, () => onOpenFeature(matched.id))}
                      className={className}
                    >
                      {link.text}
                      {withChevron && <ChevronRight size={14} aria-hidden="true" />}
                    </a>
                  );
                }
                return (
                  <a
                    key={k}
                    href={safeHref}
                    target="_blank"
                    rel="noopener noreferrer"
                    className={className}
                  >
                    {link.text}
                    {withChevron && <ChevronRight size={14} aria-hidden="true" />}
                  </a>
                );
              };

              return (
                <section key={skey} className="aihot-related-story">
                  <div className="aihot-related-story-head">
                    <h2>{section.heading || '所属事件'}</h2>
                    {viewAll && renderStoryLink(viewAll, 'aihot-related-story-all', true)}
                  </div>
                  {storyItems.map((item, idx) =>
                    renderStoryLink(item, 'aihot-related-story-link', false, idx),
                  )}
                </section>
              );
            }

            return null;
          })}
        </article>

        {hasRightRail && (
          <aside className="aihot-item-rail" aria-label="文章侧栏">
            {safeOriginal && (
              <div className="aihot-rail-actions">
                <a
                  href={safeOriginal}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="aihot-original-btn"
                >
                  <span>打开原文</span>
                  <ArrowUpRight size={14} aria-hidden="true" />
                </a>
              </div>
            )}

            {(reasonSection || hasSelectedBadge || scoreValue) && (
              <section className="aihot-rail-section">
                <h2 className="aihot-rail-title">
                  {reasonSection?.heading || (scoreValue ? 'AI 评分' : '推荐理由')}
                </h2>
                {verdictBadges && <div className="aihot-rail-verdict">{verdictBadges}</div>}
                {reasonSection && (
                  <div className="aihot-rail-reason">
                    <OrderedBodyBlocks
                      blocks={reasonSection.blocks}
                      keyPrefix="rail-reason"
                      allEvents={allEvents}
                      onOpenFeature={onOpenFeature}
                    />
                  </div>
                )}
              </section>
            )}

            {topicsSection && topicsSection.links && topicsSection.links.length > 0 && (
              <section className="aihot-rail-section">
                <h2 className="aihot-rail-title">主题</h2>
                <div className="aihot-topics-list">
                  {topicsSection.links
                    .filter((l) => Boolean(safeLink(l.url)))
                    .map((link, idx) => (
                      <a
                        key={idx}
                        href={safeLink(link.url)}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="aihot-chip"
                      >
                        {link.text}
                      </a>
                    ))}
                </div>
              </section>
            )}
          </aside>
        )}
      </div>
    </div>
  );
}
