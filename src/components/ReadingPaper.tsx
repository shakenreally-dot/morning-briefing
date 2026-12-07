import type { MouseEvent, ReactNode } from 'react';
import { Archive, ArrowLeft, ArrowRight, ArrowUpRight, Bookmark, Check, CircleDot, Link2, RefreshCw, Search } from 'lucide-react';
import type { EditionUpdates, IssueData, RelatedEvent, SectionCode, Story, StorySource } from '../types/news';
import { formatCoverageWindow, formatMastheadDate, formatStoryTime, getSectionMeta, getSectionStories, SECTIONS } from '../utils/edition';
import { countMedia, hasStoryMark, safeLink, sourcesForStory, storyHref, storySources } from '../utils/reading';
import { DataGraphicCard } from './DataGraphicCard';
import { ImportanceBadge } from './ImportanceBadge';

export type ReadingView = 'paper' | 'saved' | 'archive';
export type OpenStory = (story: Story, edition: string, update?: boolean) => void;

export interface StoryItem {
  story: Story;
  edition: string;
  update?: boolean;
}

interface MastheadProps {
  issue: IssueData;
  section: SectionCode;
  view: ReadingView;
  readCount: number;
  savedCount: number;
  onSection: (section: SectionCode) => void;
  onView: (view: ReadingView) => void;
  onSearch: () => void;
  onRefresh: () => void;
}

export function ReadingMasthead({ issue, section, view, readCount, savedCount, onSection, onView, onSearch, onRefresh }: MastheadProps) {
  return (
    <header className="reading-header">
      <div className="reading-utility">
        <time dateTime={issue.date}>{formatMastheadDate(issue.date)}</time>
        <div className="reading-utility-actions">
          <button type="button" onClick={onSearch} aria-label="搜索本期"><Search size={16} /><span>搜索</span></button>
          <button type="button" onClick={() => onView('saved')} aria-current={view === 'saved' ? 'page' : undefined} aria-label={`收藏（${savedCount}）`}>
            <Bookmark size={16} /><span>收藏{savedCount > 0 ? ` ${savedCount}` : ''}</span>
          </button>
          <button type="button" onClick={() => onView('archive')} aria-current={view === 'archive' ? 'page' : undefined} aria-label="往期报刊">
            <Archive size={16} /><span>往期</span>
          </button>
          <button type="button" onClick={onRefresh} aria-label="检查更新"><RefreshCw size={16} /><span>刷新</span></button>
        </div>
      </div>
      <div className="reading-nameplate">
        <button type="button" onClick={() => onSection('A1')} className="reading-wordmark" aria-label="晨间简报 · 当期头版">晨间简报</button>
        <div className="reading-edition-mark">
          <b>{issue.preview ? '试刊' : issue.issueNumber}</b>
          <span>已读 {readCount} / {issue.storyCount}</span>
        </div>
      </div>
      <nav className="reading-nav" aria-label="报纸版面">
        {SECTIONS.map((item) => (
          <button key={item.code} type="button" aria-current={view === 'paper' && section === item.code ? 'page' : undefined} onClick={() => onSection(item.code)}>
            {item.code === 'A1' ? '头版' : item.name}
          </button>
        ))}
      </nav>
    </header>
  );
}

function follow(event: MouseEvent<HTMLAnchorElement>, action: () => void) {
  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  action();
}

function StoryLink({ item, onOpen, className, children }: {
  item: StoryItem;
  onOpen: OpenStory;
  className?: string;
  children: ReactNode;
}) {
  return (
    <a href={storyHref(item.edition, item.story, item.update)} className={className} onClick={(event) => follow(event, () => onOpen(item.story, item.edition, item.update))}>
      {children}
    </a>
  );
}

function updateLabel(story: Story) {
  return story.updateKind === 'breaking' ? '突发' : '最新进展';
}

function StoryMetaLine({ story, read, sourceCount }: { story: Story; read?: boolean; sourceCount?: number }) {
  const label = story.researchMeta?.institution || story.authority?.label;
  const time = formatStoryTime(story.published, story.exact_time).replace('北京时间 ', '');
  return (
    <div className="reading-story-meta">
      {story.updateKind && <span className="reading-update-label">{updateLabel(story)}</span>}
      {label && <span>{label}</span>}
      {time && <time dateTime={story.published}>{time}</time>}
      {typeof sourceCount === 'number' && sourceCount > 1 && <span>{sourceCount} 个来源</span>}
      {read && <span className="reading-read-label"><Check size={13} />已读</span>}
    </div>
  );
}

export function ScanList({ items, readIds, skippedIds, getSources, onOpen }: {
  items: StoryItem[];
  readIds: Set<string>;
  skippedIds?: Set<string>;
  getSources?: (item: StoryItem) => StorySource[];
  onOpen: OpenStory;
}) {
  return (
    <ul className="reading-rows">
      {items.map((item) => {
        const { story } = item;
        const seen = hasStoryMark(readIds, story);
        const muted = skippedIds && hasStoryMark(skippedIds, story);
        return (
          <li key={storyHref(item.edition, story, item.update)} id={item.update ? 'update-' + story.id : 'story-' + story.id} className={muted ? 'reading-row is-muted' : 'reading-row'}>
            <StoryLink item={item} onOpen={onOpen} className="reading-row-link">
              <div className="reading-row-content">
                <span className={'reading-row-title' + (seen ? ' is-read' : '')}>{story.title}</span>
                <StoryMetaLine story={story} read={seen} sourceCount={countMedia(getSources?.(item) ?? storySources(story))} />
              </div>
              <ArrowUpRight className="reading-row-arrow" size={16} aria-hidden="true" />
            </StoryLink>
          </li>
        );
      })}
    </ul>
  );
}

function Photo({ story, priority = false }: { story: Story; priority?: boolean }) {
  if (!story.media) return null;
  return (
    <figure className="reading-photo">
      <img src={story.media.src} alt={story.media.caption || ''} loading={priority ? 'eager' : 'lazy'} decoding="async" />
      {(story.media.credit || story.media.caption) && (
        <figcaption>{[story.media.caption, story.media.credit].filter(Boolean).join(' · ')}</figcaption>
      )}
    </figure>
  );
}

export function MorningHero({ issue, updates, readIds, onOpen }: { issue: IssueData; updates: EditionUpdates | null; readIds: Set<string>; onOpen: OpenStory }) {
  const priorities = getSectionStories(issue.events, 'A1');
  const [lead, ...others] = priorities.length ? priorities : issue.events;
  if (!lead) return null;
  const companions = others.slice(0, 3);
  const highlighted = !lead.media ? companions.find((story) => story.media) : undefined;
  return (
    <section className="reading-hero" aria-label="本期要闻">
      <div className="reading-hero-main">
        <div className="reading-kicker"><span>本期头条</span><span>{getSectionMeta(lead.section).name}</span></div>
        <h1>
          <StoryLink item={{ story: lead, edition: issue.id }} onOpen={onOpen}>{lead.title}</StoryLink>
        </h1>
        <p className="reading-hero-excerpt">{lead.summary}</p>
        <StoryMetaLine story={lead} sourceCount={countMedia(sourcesForStory(updates, lead))} read={hasStoryMark(readIds, lead)} />
        <StoryLink item={{ story: lead, edition: issue.id }} onOpen={onOpen} className="reading-lead-action">
          阅读详情 <ArrowRight size={17} />
        </StoryLink>
        {lead.media && <Photo story={lead} priority />}
      </div>
      {companions.length > 0 && (
        <aside className="reading-hero-rail" aria-label="重点速览">
          <h2>重点速览</h2>
          {highlighted && (
            <StoryLink item={{ story: highlighted, edition: issue.id }} onOpen={onOpen} className="reading-rail-feature">
              <Photo story={highlighted} priority />
              <span>{highlighted.title}</span>
            </StoryLink>
          )}
          <ul className="reading-rail-rows">
            {companions.filter((story) => story !== highlighted).map((story) => (
              <li key={story.id}>
                <StoryLink item={{ story, edition: issue.id }} onOpen={onOpen}>
                  <span>{story.title}</span><ArrowUpRight size={14} aria-hidden="true" />
                </StoryLink>
              </li>
            ))}
          </ul>
        </aside>
      )}
    </section>
  );
}

export function DailyUpdates({ updates, readIds, onOpen }: { updates: EditionUpdates; readIds: Set<string>; onOpen: OpenStory }) {
  if (!updates.events.length) return null;
  return (
    <section className="reading-updates" aria-labelledby="daily-updates-title">
      <div className="reading-updates-heading">
        <h2 id="daily-updates-title"><CircleDot size={16} />出刊后新进展</h2>
        <time dateTime={updates.updatedAt}>{formatStoryTime(updates.updatedAt, true)}</time>
      </div>
      <ScanList items={updates.events.map((story) => ({ story, edition: updates.date, update: true }))} readIds={readIds} onOpen={onOpen} />
    </section>
  );
}

export function StoryDetail({ item, sources, read, saved, skipped, onBack, onSave, onRead, onSkip, onCopy, related, progress, onRelated, onOpen }: {
  item: StoryItem;
  sources: StorySource[];
  read: boolean;
  saved: boolean;
  skipped: boolean;
  related: RelatedEvent[];
  progress: StoryItem[];
  onBack: () => void;
  onSave: () => void;
  onRead: () => void;
  onSkip: () => void;
  onCopy: () => void;
  onRelated: (related: RelatedEvent) => void;
  onOpen: OpenStory;
}) {
  const { story } = item;
  const research = story.research;
  const researchMeta = story.researchMeta;
  const evidenceUrl = safeLink(research?.evidenceUrl);
  const hasResearchCopy = Boolean(research?.judgment || research?.reasons?.length);
  const evidenceLocators = [...new Set([research?.evidenceLocator, ...(research?.judgmentLocators ?? [])].filter(Boolean))];
  const update = item.update ? updateLabel(story) : null;
  return (
    <div className="reading-detail">
      <div className="reading-detail-tools">
        <button type="button" className="reading-return" onClick={onBack}><ArrowLeft size={17} />返回列表</button>
        <div className="reading-detail-actions">
          <button type="button" onClick={onRead} aria-pressed={read} title={read ? '标为未读' : '标为已读'}><Check size={17} />{read ? '已读' : '标为已读'}</button>
          <button type="button" onClick={onSave} aria-pressed={saved}><Bookmark size={16} />{saved ? '已收藏' : '收藏'}</button>
          <button type="button" onClick={onCopy}><Link2 size={17} />复制链接</button>
        </div>
      </div>
      <header className="reading-detail-heading">
        <div className="reading-kicker">
          <span>{getSectionMeta(story.section).name}</span>
          {update && <span>{update}</span>}
          <ImportanceBadge story={story} size="sm" />
        </div>
        <h1 id="reading-story-heading" tabIndex={-1}>{story.title}</h1>
        <StoryMetaLine story={story} sourceCount={countMedia(sources)} />
      </header>
      <div className="reading-detail-grid">
        <article className="reading-detail-prose" aria-labelledby="reading-story-heading">
          {story.media && <Photo story={story} priority />}
          {!hasResearchCopy && (
            <div className="reading-prose">
              {story.summary.split(/\n\s*\n|\n/).filter(Boolean).map((paragraph, index) => <p key={index}>{paragraph}</p>)}
            </div>
          )}
          {(research || researchMeta) && (
            <section className="reading-research" aria-labelledby="story-research-heading">
              <h2 id="story-research-heading">研报判断</h2>
              <div className="reading-story-meta">
                {[researchMeta?.institution, researchMeta?.targetEconomy, researchMeta?.stance].filter(Boolean).map((value) => <span key={value}>{value}</span>)}
              </div>
              {research?.judgment && <p className="reading-judgment">{research.judgment}</p>}
              {research?.reasons && research.reasons.length > 0 && (
                <div className="reading-reasons">
                  <h3>判断理由</h3>
                  <ul>{research.reasons.map((reason, index) => (
                    <li key={index}>
                      {reason}
                      {research.reasonLocators?.[index] && <small>原文定位 · {research.reasonLocators[index]}</small>}
                    </li>
                  ))}</ul>
                </div>
              )}
              {(research?.evidenceType || researchMeta?.sourceType || evidenceUrl) && (
                <div className="reading-research-evidence">
                  <h3>判断依据</h3>
                  <span>{research?.evidenceType || researchMeta?.sourceType}</span>
                  {evidenceUrl && <a href={evidenceUrl} target="_blank" rel="noreferrer">打开原文 <ArrowUpRight size={15} /></a>}
                  {evidenceLocators.length > 0 && <p>原文定位 · {evidenceLocators.join(' · ')}</p>}
                  {research?.corroboratingSources?.map((source) => {
                    const url = safeLink(source.url);
                    return url && <a key={url} href={url} target="_blank" rel="noreferrer">{source.label}<ArrowUpRight size={15} /></a>;
                  })}
                </div>
              )}
            </section>
          )}
          {story.graphic && <DataGraphicCard graphic={story.graphic} />}
          {story.timeline?.length > 0 && (
            <section className="reading-timeline" id="story-timeline" aria-labelledby="story-timeline-heading">
              <h2 id="story-timeline-heading">事件进展</h2>
              <ol>
                {story.timeline.map((entry, index) => (
                  <li key={`${entry.date}-${index}`}><span>{entry.date}</span><p>{entry.text}</p></li>
                ))}
              </ol>
            </section>
          )}
          {(related.length > 0 || progress.length > 0) && (
            <section className="reading-related" aria-labelledby="story-related-heading">
              <h2 id="story-related-heading">相关报道</h2>
              <ul>
                {related.map((entry) => {
                  const href = '#story/' + encodeURIComponent(entry.date) + '/' + encodeURIComponent(entry.id);
                  return (
                    <li key={href}><a href={href} onClick={(event) => follow(event, () => onRelated(entry))}><span><small>{entry.date}</small>{entry.title}</span><ArrowUpRight size={17} /></a></li>
                  );
                })}
                {progress.map((entry) => (
                  <li key={storyHref(entry.edition, entry.story, true)}><StoryLink item={entry} onOpen={onOpen}><span><small>{updateLabel(entry.story)}</small>{entry.story.title}</span><ArrowUpRight size={17} /></StoryLink></li>
                ))}
              </ul>
            </section>
          )}
          <button type="button" className="reading-less" aria-pressed={skipped} onClick={onSkip}>{skipped ? '撤销少看此类' : '少看此类'}</button>
        </article>
        <aside className="reading-sources" aria-labelledby="story-sources-heading">
          <div className="reading-sources-heading"><h2 id="story-sources-heading">来源</h2>{sources.length > 0 && <span>{sources.length} 个链接</span>}</div>
          {sources.length ? (
            <ul>
              {sources.map((source) => (
                <li key={source.url}>
                  <a href={source.url} target="_blank" rel="noreferrer">{source.label}<ArrowUpRight size={16} aria-hidden="true" /></a>
                  {source.publishedAt && <time dateTime={source.publishedAt}>{formatStoryTime(source.publishedAt, true)}</time>}
                  {source.angle && <p>{source.angle}</p>}
                  {source.url === safeLink(story.authority?.url) && story.authority?.keyword && <p>原文定位 · {story.authority.keyword}</p>}
                </li>
              ))}
            </ul>
          ) : <p>本条暂无可打开的来源链接。</p>}
        </aside>
      </div>
    </div>
  );
}

export function fallbackSources(item: StoryItem, updates: EditionUpdates | null) {
  return item.update ? storySources(item.story) : sourcesForStory(updates, item.story);
}

export function editionCoverage(issue: IssueData) {
  return formatCoverageWindow(issue.since, issue.cutoff);
}
