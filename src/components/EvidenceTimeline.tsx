import { ArrowUpRight } from 'lucide-react';
import type { EvidenceTimelineEntry } from '../types/news';
import { safeLink } from '../utils/reading';

export function EvidenceTimeline({ entries, id }: { entries?: EvidenceTimelineEntry[]; id: string }) {
  const verified = (entries ?? []).filter((entry) =>
    /^\d{4}-\d{2}-\d{2}$/.test(entry.date) && entry.text && entry.locator && safeLink(entry.url),
  );
  if (!verified.length) return null;

  return (
    <section className="reading-timeline" id={id} aria-labelledby={`${id}-heading`}>
      <h2 id={`${id}-heading`} tabIndex={-1}>有出处的事件时间线</h2>
      <ol>
        {verified.map((entry) => (
          <li key={`${entry.date}-${entry.url}-${entry.locator}`}>
            <span><time dateTime={entry.date}>{entry.date}</time> · {entry.kind === 'background' ? '背景' : '进展'}</span>
            <p>{entry.text}</p>
            <a href={entry.url} className="reading-para-source-link" target="_blank" rel="noreferrer">
              {entry.locator}<ArrowUpRight size={13} aria-hidden="true" />
            </a>
          </li>
        ))}
      </ol>
    </section>
  );
}
