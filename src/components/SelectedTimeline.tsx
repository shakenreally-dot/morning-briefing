import { formatBeijingClock, extractBeijingDay } from '../utils/edition';

import type { WorkbenchFeatureEvent } from '../types/news';

interface SourceCard { id: string; timelineAt: string; title?: string; localVersion?: string; label?: string }
export interface SelectedIndex { checkedAt: string; items: SourceCard[] }

const validTime = (value: unknown): value is string =>
  typeof value === 'string' && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z$/.test(value)
    && Number.isFinite(Date.parse(value));

export function validIndex(value: unknown): value is SelectedIndex {
  const data = value as SelectedIndex;
  const seen = new Set<string>();
  return validTime(data?.checkedAt) && Object.keys(data).length === 2 && Array.isArray(data.items) && data.items.length > 0 &&
    data.items.some(row => row?.title || row?.label || row?.localVersion) &&
    data.items.every(row => {
      if (!row || typeof row.id !== 'string' || !/^[a-zA-Z0-9_-]{1,80}$/.test(row.id) ||
          seen.has(row.id) || !validTime(row.timelineAt) ||
          Object.keys(row).some(key => !['id','timelineAt','title','label','localVersion'].includes(key)) ||
          Object.keys(row).length > 3 ||
          (row.label !== undefined && (typeof row.label !== 'string' || !/^[\u3400-\u9fffA-Za-z0-9 ·]{1,50}$/.test(row.label))) ||
          (row.localVersion !== undefined && (typeof row.localVersion !== 'string' || !/^[0-9a-f]{64}$/.test(row.localVersion))) ||
          (row.title !== undefined && (typeof row.title !== 'string' ||
            !/^[\u3400-\u9fffA-Za-z0-9 .-]{1,80}$/.test(row.title)))) return false;
      seen.add(row.id);
      return true;
    });
}

export function SelectedTimeline({ index, query, events }: {
  index: SelectedIndex; query: string; events: WorkbenchFeatureEvent[];
}) {
  const local = new Map(events.map(card => [card.id,card]));
  const rows = index.items.flatMap(row => {
    const card = local.get('aihot-item-' + row.id);
    if (card?.readerWithdrawn) return [];
    const localTitle = row.localVersion && card?.readerSourceVersion === row.localVersion &&
      card.hasReaderFile && card.fullTextStatus === 'complete' && card.format === 'article' &&
      card.origin === 'aihot' && card.sourceUrl === 'https://aihot.news/items/' + row.id
        ? card.title : undefined;
    return [{...row,localTitle}];
  }).filter(row =>
    query.split(/\s+/).every(term => ('aihot ' + (row.title ?? row.localTitle ?? row.label ?? '')).toLocaleLowerCase().includes(term)));
  if (!rows.some(row => row.title || row.label || row.localTitle)) return null;
  return (
    <section className="wb-news-flow" aria-label="AIHOT 精选时间轴">
      <h2 className="wb-feed-day">AIHOT 精选
        <small>列表核对时间（北京） <time dateTime={index.checkedAt}>
          {extractBeijingDay(index.checkedAt)} {formatBeijingClock(index.checkedAt)}
        </time></small>
      </h2>
      <ol className="wb-timeline-stream wb-selected-stream">
        {rows.map(({id, title, timelineAt, localTitle, label}) => {
          const stamp = (
            <time className="wb-tl-stamp" dateTime={timelineAt}>
              <span className="wb-tl-time">{formatBeijingClock(timelineAt)}</span>
              <span className="wb-tl-basis">{extractBeijingDay(timelineAt).slice(5)}</span>
            </time>
          );
          if (!localTitle && !title) {
            return (
              <li key={id} className="wb-selected-meta" data-selected-id={id}>
                {stamp}
                {label ? <h3>{label} <small>AIHOT 主题</small></h3> : <span>仅显示收录时间</span>}
              </li>
            );
          }
          return (
            <li key={id} className="wb-tl-slot" data-selected-id={id}>
              <div className="wb-tl-axis">{stamp}</div>
              <div className="wb-tl-cards is-single">
                <article className="wb-folio-card wb-stretched-card">
                  <h3>{localTitle ? (
                    <a href={'#feature/aihot-item-' + id}>{localTitle} <small>本站全文</small></a>
                  ) : (
                    <a className="wb-stretched-link" href={'https://aihot.news/items/' + id}
                      target="_blank" rel="noopener noreferrer">
                      {title} <small>AIHOT 原站 ↗</small>
                    </a>
                  )}</h3>
                </article>
              </div>
            </li>
          );
        })}
      </ol>
    </section>
  );
}
