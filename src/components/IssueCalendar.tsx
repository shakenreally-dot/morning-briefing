import { useEffect, useMemo, useState } from 'react';
import { Calendar, ChevronDown, ChevronLeft, ChevronRight } from 'lucide-react';
import type { IssueMeta } from '../types/news';
import { formatMastheadDate } from '../utils/edition';

interface IssueCalendarProps {
  issues: IssueMeta[];
  currentIssueId: string;
  currentDate: string;
  onSelectIssue: (id: string) => void;
}

interface MonthKey {
  year: number;
  month: number; // 1..12
}

function parseMonth(isoDate: string): MonthKey {
  const m = /^(\d{4})-(\d{2})/.exec(isoDate);
  if (m) return { year: Number(m[1]), month: Number(m[2]) };
  const now = new Date();
  return { year: now.getFullYear(), month: now.getMonth() + 1 };
}

function monthNum(m: MonthKey): number {
  return m.year * 12 + (m.month - 1);
}

function fromMonthNum(n: number): MonthKey {
  return { year: Math.floor(n / 12), month: (n % 12) + 1 };
}

function formatMonthValue(m: MonthKey): string {
  return `${m.year}-${String(m.month).padStart(2, '0')}`;
}

function formatMonthCN(m: MonthKey): string {
  return `${m.year}年${m.month}月`;
}

const WEEKDAYS = ['一', '二', '三', '四', '五', '六', '日'];

export function IssueCalendar({
  issues,
  currentIssueId,
  currentDate,
  onSelectIssue,
}: IssueCalendarProps) {
  const [viewMonth, setViewMonth] = useState<MonthKey>(() => parseMonth(currentDate));

  useEffect(() => {
    setViewMonth(parseMonth(currentDate));
  }, [currentDate]);

  const { byDate, availableMonths, minMonthN, maxMonthN } = useMemo(() => {
    const map = new Map<string, IssueMeta>();
    const monthSet = new Map<string, MonthKey>();

    for (const item of issues) {
      if (!/^\d{4}-\d{2}-\d{2}$/.test(item.date)) continue;
      const existing = map.get(item.date);
      // Prefer formal edition over preview edition when two exist on same date
      if (!existing || (existing.preview && !item.preview)) {
        map.set(item.date, item);
      }
      const mk = parseMonth(item.date);
      monthSet.set(formatMonthValue(mk), mk);
    }

    const months = [...monthSet.values()].sort((a, b) => monthNum(b) - monthNum(a));
    const currentMk = parseMonth(currentDate);
    if (!monthSet.has(formatMonthValue(currentMk))) {
      months.push(currentMk);
      months.sort((a, b) => monthNum(b) - monthNum(a));
    }

    const nums = months.map(monthNum);
    const minN = nums.length ? Math.min(...nums) : monthNum(currentMk);
    const maxN = nums.length ? Math.max(...nums) : monthNum(currentMk);

    return {
      byDate: map,
      availableMonths: months,
      minMonthN: minN,
      maxMonthN: maxN,
    };
  }, [currentDate, issues]);

  const currentN = monthNum(viewMonth);
  const canPrev = currentN > minMonthN;
  const canNext = currentN < maxMonthN;

  const daysInMonth = new Date(viewMonth.year, viewMonth.month, 0).getDate();
  // Convert JS Sunday=0..Saturday=6 into Monday=0..Sunday=6
  const firstDow = (new Date(viewMonth.year, viewMonth.month - 1, 1).getDay() + 6) % 7;

  const cells: Array<{ day: number | null; iso?: string }> = [];
  for (let i = 0; i < firstDow; i++) cells.push({ day: null });
  for (let day = 1; day <= daysInMonth; day++) {
    const iso = `${viewMonth.year}-${String(viewMonth.month).padStart(2, '0')}-${String(day).padStart(2, '0')}`;
    cells.push({ day, iso });
  }

  return (
    <div className="issue-cal" aria-label="往期日历">
      <div className="mb-1.5 flex items-center justify-between gap-1 border-b border-[var(--rule-hairline)] pb-1.5">
        <button
          type="button"
          disabled={!canPrev}
          onClick={() => canPrev && setViewMonth(fromMonthNum(currentN - 1))}
          aria-label="上一个月"
          className="inline-flex h-6 w-6 items-center justify-center text-[var(--ink-muted)] transition-colors hover:text-[var(--ink-primary)] disabled:cursor-default disabled:opacity-30"
        >
          <ChevronLeft className="h-3.5 w-3.5" />
        </button>

        {availableMonths.length > 1 ? (
          <label className="relative inline-flex items-center">
            <span className="sr-only">选择月份</span>
            <select
              value={formatMonthValue(viewMonth)}
              onChange={(e) => setViewMonth(parseMonth(e.target.value))}
              className="cursor-pointer bg-transparent text-[11.5px] font-semibold text-[var(--ink-primary)] focus:outline-none"
            >
              {availableMonths.map((mk) => (
                <option key={formatMonthValue(mk)} value={formatMonthValue(mk)}>
                  {formatMonthCN(mk)}
                </option>
              ))}
              {!availableMonths.some(
                (mk) => formatMonthValue(mk) === formatMonthValue(viewMonth),
              ) && (
                <option value={formatMonthValue(viewMonth)}>{formatMonthCN(viewMonth)}</option>
              )}
            </select>
          </label>
        ) : (
          <span className="text-[11.5px] font-semibold text-[var(--ink-primary)]">
            {formatMonthCN(viewMonth)}
          </span>
        )}

        <button
          type="button"
          disabled={!canNext}
          onClick={() => canNext && setViewMonth(fromMonthNum(currentN + 1))}
          aria-label="下一个月"
          className="inline-flex h-6 w-6 items-center justify-center text-[var(--ink-muted)] transition-colors hover:text-[var(--ink-primary)] disabled:cursor-default disabled:opacity-30"
        >
          <ChevronRight className="h-3.5 w-3.5" />
        </button>
      </div>

      <div className="issue-cal-grid mb-0.5 text-center text-[10px] text-[var(--ink-soft)]">
        {WEEKDAYS.map((w) => (
          <span key={w} className="leading-4">
            {w}
          </span>
        ))}
      </div>

      <div className="issue-cal-grid">
        {cells.map((cell, idx) => {
          if (cell.day === null || !cell.iso) {
            return <span key={`empty-${idx}`} className="issue-cal-cell" aria-hidden="true" />;
          }
          const matched = byDate.get(cell.iso);
          if (!matched) {
            return (
              <span
                key={cell.iso}
                className="issue-cal-cell text-[var(--ink-soft)]/45 select-none"
                aria-disabled="true"
              >
                {cell.day}
              </span>
            );
          }

          const isCurrent = matched.id === currentIssueId || matched.date === currentDate;
          return (
            <button
              key={cell.iso}
              type="button"
              onClick={() => onSelectIssue(matched.id)}
              aria-current={isCurrent ? 'date' : undefined}
              aria-label={`${cell.iso} · ${matched.issueNumber}`}
              title={`${cell.iso} · ${matched.issueNumber}`}
              className="issue-cal-cell issue-cal-btn"
            >
              {cell.day}
            </button>
          );
        })}
      </div>
    </div>
  );
}

export function MobileIssueCalendar({
  issues,
  currentIssueId,
  currentDate,
  coverage,
  onSelectIssue,
}: IssueCalendarProps & { coverage: string }) {
  const [expanded, setExpanded] = useState(false);

  return (
    <div className="md:hidden">
      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        aria-expanded={expanded}
        aria-label={`选期日历，当前 ${formatMastheadDate(currentDate)}`}
        className="font-ui inline-flex min-h-10 items-center justify-center gap-2 text-[13px] text-[var(--ink-strong)]"
      >
        <span className="inline-flex items-center gap-1.5 font-medium">
          <Calendar className="h-3.5 w-3.5 text-[var(--accent-coral)]" />
          <span>{formatMastheadDate(currentDate)}</span>
        </span>
        <ChevronDown
          className={`h-3.5 w-3.5 text-[var(--ink-muted)] transition-transform duration-200 ${
            expanded ? 'rotate-180' : ''
          }`}
        />
      </button>

      {expanded && (
        <div className="mx-auto mb-2 max-w-sm border border-[var(--rule-hairline)] bg-[var(--paper-soft)]/70 p-3">
          <IssueCalendar
            issues={issues}
            currentIssueId={currentIssueId}
            currentDate={currentDate}
            onSelectIssue={(id) => {
              setExpanded(false);
              onSelectIssue(id);
            }}
          />
          <p className="font-ui mt-3 border-t border-[var(--rule-hairline)] pt-2 text-[12px] leading-relaxed text-[var(--ink-muted)]">
            每日北京时间 10:00 首轮采集<br />{coverage}
          </p>
        </div>
      )}
    </div>
  );
}
