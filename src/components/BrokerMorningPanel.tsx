import type { MouseEvent } from 'react';
import { ArrowRight, ArrowUpRight } from 'lucide-react';
import {
  FIXED_BROKER_NAMES,
  type BrokerBriefItem,
  type BrokerBriefsData,
  type BrokerTopicItem,
  type FixedBrokerName,
  type ReadingParagraph,
  type Story,
} from '../types/news';
import { extractBeijingDay, formatBeijingClock, formatStoryTime } from '../utils/edition';
import { buildConciseAbstract } from '../utils/prose';
import {
  brokerHref,
  brokerSlug,
  findStory,
  normalizeUrlKey,
  safeLink,
  storyHref,
} from '../utils/reading';

export interface ResolvedBrokerRow {
  fullTextVerified?: boolean;
  name: FixedBrokerName;
  slug: string;
  status: 'verified' | 'pending';
  guide?: string | string[];
  summary?: string;
  body?: string;
  paragraphs?: Array<ReadingParagraph | string>;
  judgment?: string;
  reasons: string[];
  publishedAt?: string;
  exactTime?: boolean;
  sourceName?: string;
  sourceUrl?: string;
  sourceType?: string;
  sourceSection?: string;
  theme?: string;
  meetingTitle?: string;
  crosscheckUrl?: string;
  reportReference?: BrokerBriefItem['reportReference'];
  wechatAccount?: string;
  accountEntryUrl?: string;
  locators: string[];
  storyId?: string;
  stance?: string;
  pendingReason?: string;
  supplementaryTopics: Array<{
    title?: string;
    summary?: string;
    locator?: string;
    publishedAt?: string;
    sourceUrl?: string;
    sourceName?: string;
  }>;
}

const BROKER_ALIASES: Record<FixedBrokerName, string[]> = {
  中信证券: ['中信证券', '中信证券研究', '中信研究'],
  中金公司: ['中金公司', '中金研究', '中金点睛', '中金'],
  中信建投: ['中信建投', '中信建投证券', '中信建投研究'],
  华泰证券: ['华泰证券', '华泰证券研究', '华泰睿思', '华泰研究'],
  国泰海通: ['国泰海通', '国泰海通证券', '国泰海通研究'],
};

function matchesFixedBroker(rawName: string | undefined, target: FixedBrokerName): boolean {
  return BROKER_ALIASES[target].includes(rawName?.trim() ?? '');
}

function signedReport(entry: BrokerBriefItem, day: string) {
  const ref = entry.reportReference;
  const validDay = (s: string) => /^\d{4}-\d\d-\d\d$/.test(s) &&
    Number.isFinite(Date.parse(s)) && new Date(s).toISOString().slice(0, 10) === s;
  if (!ref || entry.sourceType !== '媒体转述' || !ref.title?.trim() || !ref.column?.trim() ||
      !/^https:\/\/m\.gelonghui\.com\/p\/\d+$/.test(ref.url) ||
      !validDay(ref.columnDate) || ref.columnDate > day ||
      (ref.reportDate !== undefined && (!validDay(ref.reportDate) || ref.reportDate > ref.columnDate))) {
    return undefined;
  }
  return ref;
}

export function findBrokerRow(
  rows: ResolvedBrokerRow[],
  key: string | undefined,
): ResolvedBrokerRow | undefined {
  if (!key) return undefined;
  const normalized = key.trim().toLowerCase();
  return rows.find(
    (row) =>
      row.slug.toLowerCase() === normalized ||
      row.name.toLowerCase() === normalized ||
      BROKER_ALIASES[row.name].some((alias) => alias.toLowerCase() === normalized),
  );
}

function normalizeTopics(entry: BrokerBriefItem): ResolvedBrokerRow['supplementaryTopics'] {
  const out: ResolvedBrokerRow['supplementaryTopics'] = [];
  const arrays = [
    entry.topics,
    entry.extraTopics,
    entry.supplementaryTopics,
    entry.themes,
  ];
  for (const list of arrays) {
    if (!Array.isArray(list)) continue;
    for (const item of list) {
      if (typeof item === 'string' && item.trim() && item.trim() !== entry.theme?.trim()) {
        out.push({ title: item.trim() });
      } else if (item && typeof item === 'object') {
        const obj = item as BrokerTopicItem;
        const title = (obj.title || obj.topic)?.trim();
        const summary = (obj.judgment || obj.summary || obj.reason)?.trim();
        if (title || summary) {
          out.push({
            title,
            summary,
            locator: obj.locator?.trim(),
            publishedAt: obj.publishedAt,
            sourceUrl: safeLink(obj.sourceUrl),
            sourceName: obj.sourceName?.trim(),
          });
        }
      }
    }
  }
  return out;
}

export function resolveBrokerLedger(
  issueDate: string,
  issueEvents: Story[],
  brokerData: BrokerBriefsData | null | undefined,
) {
  const excludedStoryIds = new Set<string>();
  const archive = brokerData?.date === issueDate ? brokerData.brokers : undefined;
  const dayStart = Date.parse(`${issueDate}T00:00:00+08:00`);
  const morningStories = issueEvents.filter(
    (story) => story.section === 'A3' && story.researchMeta?.kind === 'cn_morning',
  );

  const rows: ResolvedBrokerRow[] = FIXED_BROKER_NAMES.map((fixedName) => {
    const brokerStories = morningStories.filter((story) =>
      matchesFixedBroker(story.researchMeta?.institution, fixedName),
    );
    if (archive) {
      const matched = archive.find((broker) => matchesFixedBroker(broker.name, fixedName));
      const slug = brokerSlug(fixedName, matched?.slug);
      if (!matched || matched.status !== 'verified') {
        return {
          name: fixedName,
          slug,
          status: 'pending',
          reasons: [],
          locators: [],
          wechatAccount: matched?.wechatAccount?.trim(),
          accountEntryUrl: safeLink(matched?.accountEntryUrl),
          pendingReason: matched?.pendingReason?.trim(),
          supplementaryTopics: [],
        };
      }

      const reasons: string[] = [];
      if (typeof matched.reason === 'string' && matched.reason.trim()) {
        reasons.push(matched.reason.trim());
      }
      if (Array.isArray(matched.reasons)) {
        for (const r of matched.reasons) {
          if (typeof r === 'string' && r.trim() && !reasons.includes(r.trim())) {
            reasons.push(r.trim());
          }
        }
      }

      const sourceUrl = safeLink(matched.sourceUrl);
      const sourceKey = sourceUrl ? normalizeUrlKey(sourceUrl) : '';
      const linkedStory = matched.storyId ? findStory(issueEvents, matched.storyId) : undefined;
      const sameSourceStories = sourceKey
        ? brokerStories.filter((story) =>
            [story.research?.evidenceUrl, story.authority?.url].some((url) => {
              const link = safeLink(url);
              return link && normalizeUrlKey(link) === sourceKey;
            }),
          )
        : [];
      for (const story of [linkedStory, ...sameSourceStories]) {
        if (story?.section === 'A3') excludedStoryIds.add(story.id);
      }

      const locators = [matched.judgmentLocator?.trim(), matched.reasonLocator?.trim()].filter(
        (v): v is string => Boolean(v),
      );

      return {
        name: fixedName,
        slug,
        status: 'verified',
        guide: matched.guide,
        summary: matched.summary?.trim(),
        body: matched.body?.trim(),
        paragraphs: matched.paragraphs,
        fullTextVerified: matched.fullTextVerified === true && Boolean(matched.paragraphs?.length),
        judgment: matched.judgment?.trim(),
        reasons,
        publishedAt: matched.publishedAt,
        sourceName: matched.sourceName?.trim(),
        sourceUrl,
        sourceType: matched.sourceType?.trim(),
        sourceSection: matched.sourceSection?.trim(),
        theme: matched.theme?.trim(),
        meetingTitle: matched.meetingTitle?.trim(),
        crosscheckUrl: safeLink(matched.crosscheckUrl),
        reportReference: signedReport(matched, issueDate),
        wechatAccount: matched.wechatAccount?.trim(),
        accountEntryUrl: safeLink(matched.accountEntryUrl),
        locators,
        storyId: linkedStory?.id ?? sameSourceStories[0]?.id,
        stance: matched.stance?.trim(),
        supplementaryTopics: normalizeTopics(matched),
      };
    }

    const fallbackStory = brokerStories.find((story) => {
      const published = Date.parse(story.published);
      const sameDay = /^\d{4}-\d{2}-\d{2}$/.test(story.published)
        ? story.published === issueDate
        : published >= dayStart && published < dayStart + 86_400_000;
      return (
        sameDay &&
        story.research?.judgment &&
        story.research?.reasons?.length &&
        safeLink(story.research.evidenceUrl)
      );
    });

    const slug = brokerSlug(fixedName);
    if (!fallbackStory) {
      return {
        name: fixedName,
        slug,
        status: 'pending',
        reasons: [],
        locators: [],
        supplementaryTopics: [],
      };
    }

    excludedStoryIds.add(fallbackStory.id);

    return {
      name: fixedName,
      slug,
      status: 'verified',
      judgment: fallbackStory.research?.judgment?.trim(),
      reasons: (fallbackStory.research?.reasons ?? []).filter(Boolean),
      publishedAt: fallbackStory.published,
      exactTime: fallbackStory.exact_time,
      sourceName: fallbackStory.authority?.label,
      sourceUrl: safeLink(fallbackStory.research?.evidenceUrl),
      sourceType:
        fallbackStory.research?.evidenceType || fallbackStory.researchMeta?.sourceType,
      locators: [fallbackStory.research?.evidenceLocator].filter((v): v is string => Boolean(v)),
      storyId: fallbackStory.id,
      stance: fallbackStory.researchMeta?.stance,
      supplementaryTopics: [],
    };
  });

  return { rows, excludedStoryIds };
}

interface BrokerMorningPanelProps {
  editionId: string;
  date: string;
  updatedAt?: string;
  loading?: boolean;
  unavailable?: boolean;
  rows: ResolvedBrokerRow[];
  issueStories: Story[];
  onOpenStory: (story: Story, edition: string) => void;
  onOpenBroker?: (row: ResolvedBrokerRow, edition: string) => void;
}

function followLink(e: MouseEvent<HTMLAnchorElement>, action: () => void) {
  if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  action();
}

export function BrokerMorningPanel({
  editionId,
  date,
  updatedAt,
  loading,
  unavailable,
  rows,
  issueStories,
  onOpenStory,
  onOpenBroker,
}: BrokerMorningPanelProps) {
  const verifiedCount = rows.filter((r) => r.status === 'verified').length;
  const stamp = updatedAt && extractBeijingDay(updatedAt) === date ? formatBeijingClock(updatedAt) : '';

  const findLinkedStory = (storyId?: string) => {
    if (!storyId) return undefined;
    return issueStories.find(
      (s) => s.id === storyId || s.eventId === storyId || s.aliases?.includes(storyId),
    );
  };

  return (
    <section
      aria-labelledby="broker-morning-heading"
      className="mt-10 border border-[var(--rule-ink)] bg-[var(--paper-soft)]/55"
    >
      {/* Full-Width Header Bar */}
      <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-[var(--rule-ink)] bg-[var(--paper-canvas)] px-4 py-3 sm:px-5">
        <div className="min-w-0">
          <div className="font-ui text-[11px] font-semibold tracking-[0.12em] uppercase text-[var(--accent-coral-deep)]">
            BROKER MORNING BRIEFINGS · 头部券商定点核验
          </div>
          <h3
            id="broker-morning-heading"
            className="font-serif-headline mt-0.5 text-[1.25rem] font-semibold text-[var(--ink-primary)]"
          >
            券商晨会
          </h3>
        </div>
        <div className="font-ui flex flex-wrap items-center gap-x-3 gap-y-1 text-[11.5px] text-[var(--ink-muted)]">
          {!loading && !unavailable && <span>
            已核实 <strong className="font-semibold text-[var(--ink-primary)]">{verifiedCount}</strong>/{rows.length} 家
          </span>}
          <time dateTime={date}>{date}</time>
          {stamp && <time dateTime={updatedAt}>{stamp} 更新</time>}
        </div>
      </div>

      {/* Fixed 5 Rows — One Brokerage Per Full-Width Row */}
      <div className="divide-y divide-[var(--rule-hairline)] bg-[var(--paper-canvas)]">
        {loading || unavailable ? (
          <p role="status" className="font-ui px-5 py-5 text-[14px] text-[var(--ink-muted)]">
            {loading ? '正在读取当天的券商晨会…' : '暂未读到当天的晨会档案。可稍后刷新或切换日期。'}
          </p>
        ) : rows.map((row) => {
          const isVerified = row.status === 'verified';
          // Keep the card on the morning record. Its reader links to the related daily story.
          const linkedStory = onOpenBroker ? undefined : findLinkedStory(row.storyId);
          const detailHref = isVerified && onOpenBroker
            ? brokerHref(editionId, row.slug)
            : isVerified && linkedStory
              ? storyHref(editionId, linkedStory)
              : undefined;
          const openDetail = isVerified && onOpenBroker
            ? () => onOpenBroker(row, editionId)
            : isVerified && linkedStory
              ? () => onOpenStory(linkedStory, editionId)
              : undefined;
          const conciseReason =
            row.reasons.length === 1
              ? buildConciseAbstract(row.reasons[0], { maxChars: 150, maxSentences: 3 })
              : undefined;

          return (
            <div
              key={row.name}
              className={`grid grid-cols-1 gap-3 px-4 py-4 sm:px-5 md:grid-cols-[148px_minmax(0,1fr)] md:gap-6${isVerified && detailHref ? ' wb-stretched-card transition-colors hover:bg-[var(--paper-soft)]/60' : ''}`}
            >
              {/* Left Column: Fixed Brokerage Name */}
              <div className="flex items-baseline justify-between gap-2 md:block">
                <div className="font-serif-headline text-[16px] font-semibold text-[var(--ink-primary)]">
                  {row.name}
                </div>
                <div className="font-ui mt-0.5 flex flex-wrap items-center gap-1.5 text-[11px]">
                  <span
                    className={
                      isVerified
                        ? 'font-medium text-[var(--accent-coral-deep)]'
                        : 'text-[var(--ink-soft)]'
                    }
                  >
                    {isVerified ? '已核实' : '暂未核实'}
                  </span>
                  {isVerified && row.stance && (
                    <span className="border border-[var(--rule-hairline)] bg-[var(--paper-soft)] px-1.5 py-0.2 text-[10.5px] text-[var(--ink-muted)]">
                      {row.stance}
                    </span>
                  )}
                </div>
              </div>

              {/* Right Column: Verified Content OR Honest Pending Notice */}
              {!isVerified ? (
                <div className="font-ui flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[13.5px] text-[var(--ink-soft)]">
                  <span>{row.pendingReason || '本期档案暂无可核实的晨会材料'}</span>
                </div>
              ) : (
                <div className="min-w-0 space-y-2">
                  {(row.theme || row.sourceSection) && (
                    <div className="font-ui text-[11.5px] font-medium text-[var(--accent-coral-deep)]">
                      {row.theme || row.sourceSection}
                    </div>
                  )}

                  {row.judgment ? (
                    <p className="text-[15.5px] font-semibold leading-snug text-[var(--ink-primary)]">
                      {detailHref && openDetail ? (
                        <a
                          href={detailHref}
                          onClick={(e) => followLink(e, openDetail)}
                          className="wb-stretched-link transition-colors hover:text-[var(--accent-coral-deep)] hover:underline"
                        >
                          {row.judgment}
                        </a>
                      ) : (
                        row.judgment
                      )}
                    </p>
                  ) : detailHref && openDetail ? (
                    <p className="text-[15.5px] font-semibold leading-snug text-[var(--ink-primary)]">
                      <a
                        href={detailHref}
                        onClick={(e) => followLink(e, openDetail)}
                        className="wb-stretched-link transition-colors hover:text-[var(--accent-coral-deep)] hover:underline"
                      >
                        {row.meetingTitle || row.summary || `${row.name}晨会纪要`}
                      </a>
                    </p>
                  ) : null}

                  {row.reasons.length > 0 && (
                    <div className="space-y-1 text-[13.5px] leading-relaxed text-[var(--ink-body)]">
                      {row.reasons.length === 1 ? (
                        <p className="line-clamp-4">
                          <span className="font-ui mr-1.5 text-[11px] font-semibold text-[var(--ink-muted)]">
                            依据
                          </span>
                          {conciseReason || row.reasons[0]}
                        </p>
                      ) : (
                        <ul className="list-disc space-y-0.5 pl-4">
                          {row.reasons.map((r, i) => (
                            <li key={i}>{r}</li>
                          ))}
                        </ul>
                      )}
                    </div>
                  )}

                  {row.supplementaryTopics.length > 0 && (
                    <div className="border-l-2 border-[var(--rule-strong)] bg-[var(--paper-soft)]/75 px-3 py-2 text-[13px] leading-relaxed text-[var(--ink-strong)]">
                      <div className="font-ui mb-1 text-[10.5px] font-semibold tracking-[0.06em] text-[var(--ink-muted)]">
                        补充主题
                      </div>
                      <ul className="space-y-1">
                        {row.supplementaryTopics.map((topic, idx) => (
                          <li key={idx} className="break-words">
                            {topic.title && (
                              <strong className="font-semibold text-[var(--ink-primary)]">
                                {topic.title}
                              </strong>
                            )}
                            {topic.title && topic.summary ? '：' : ''}
                            {topic.summary}
                            {topic.sourceUrl && (
                              <a
                                href={topic.sourceUrl}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="wb-card-control font-ui ml-1.5 inline-flex items-center gap-0.5 text-[11.5px] text-[var(--accent-coral-deep)] hover:underline"
                              >
                                <span>{topic.sourceName || '原文'}</span>
                                <ArrowUpRight className="h-3 w-3" />
                              </a>
                            )}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}

                  {row.locators.length > 0 && (
                    <p className="font-ui text-[11.5px] leading-snug text-[var(--ink-soft)]">
                      原文定位：{row.locators.join(' · ')}
                    </p>
                  )}

                  {/* Row Meta & Direct Links */}
                  <div className="font-ui flex flex-wrap items-center justify-between gap-x-4 gap-y-1.5 pt-1 text-[11.5px] text-[var(--ink-muted)]">
                    <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
                      {row.reportReference?.reportDate && (
                        <time dateTime={row.reportReference.reportDate}>
                          研报 {row.reportReference.reportDate.slice(5).replace('-', '/')}
                        </time>
                      )}
                      {row.publishedAt && (
                        <time dateTime={row.publishedAt}>
                          {row.sourceType === '媒体转述' && '晨会 '}
                          {formatStoryTime(
                            row.publishedAt,
                            row.exactTime ?? row.publishedAt.includes('T'),
                          ).replace('北京时间 ', '')}
                        </time>
                      )}
                      {row.sourceType && (
                        <span className="border border-[var(--rule-hairline)] bg-[var(--paper-soft)] px-1.5 py-0.2 text-[11px] text-[var(--ink-strong)]">
                          {row.sourceType}
                        </span>
                      )}
                      {row.sourceName && <span>来源：{row.sourceName}</span>}
                    </div>

                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                      {detailHref && openDetail && (
                        <span
                          className="inline-flex items-center gap-1 font-medium text-[var(--ink-strong)]"
                          aria-hidden="true"
                        >
                          <span>{row.fullTextVerified
                            ? row.sourceType === '媒体转述' ? '阅读完整转述' : '阅读晨会全文'
                            : '站内详读'}</span>
                          <ArrowRight className="h-3.5 w-3.5" />
                        </span>
                      )}
                      {row.reportReference && (
                        <a href={row.reportReference.url} target="_blank" rel="noopener noreferrer"
                          className="wb-card-control inline-flex items-center gap-0.5 text-[var(--ink-muted)] hover:text-[var(--accent-coral-deep)] hover:underline">
                          署名稿 <ArrowUpRight className="h-3.5 w-3.5" />
                        </a>
                      )}
                      {row.crosscheckUrl && (
                        <a
                          href={row.crosscheckUrl}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="wb-card-control inline-flex items-center gap-0.5 text-[var(--ink-muted)] hover:text-[var(--accent-coral-deep)] hover:underline"
                        >
                          <span>交叉核验</span>
                          <ArrowUpRight className="h-3.5 w-3.5" />
                        </a>
                      )}
                      {row.sourceUrl && (
                        <a
                          href={row.sourceUrl}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="wb-card-control inline-flex items-center gap-0.5 font-semibold text-[var(--accent-coral-deep)] hover:underline"
                        >
                          <span>{row.sourceType === '媒体转述' ? '晨会报道' : '原文链接'}</span>
                          <ArrowUpRight className="h-3.5 w-3.5" />
                        </a>
                      )}
                    </div>
                  </div>
                </div>
              )}
            </div>
          );
        })}
      </div>
    </section>
  );
}
