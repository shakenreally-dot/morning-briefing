import type { ImportanceTier, Story } from '../types/news';

export function getImportanceTier(story: Story): ImportanceTier {
  if (typeof story.importance === 'number') {
    if (story.importance >= 5) return 3;
    if (story.importance >= 4) {
      // Promote top Front Page leads (rank 1-2) to Tier 3 重磅 so headline hierarchy stays crisp
      if (!story.editionReview && typeof story.frontPageRank === 'number' && story.frontPageRank <= 2) return 3;
      return 2;
    }
    return 1;
  }
  // Deterministic fallback for older archived issues without explicit `importance`
  if (
    (typeof story.frontPageRank === 'number' && story.frontPageRank <= 2) ||
    story.score >= 10
  ) {
    return 3;
  }
  if (
    typeof story.frontPageRank === 'number' ||
    story.score >= 8 ||
    (!story.briefOnly && story.priority >= 2)
  ) {
    return 2;
  }
  return 1;
}

const TIER_META: Record<
  ImportanceTier,
  {
    label: string;
    title: string;
    fillColor: string;
    emptyColor: string;
    badgeClass: string;
  }
> = {
  3: {
    label: '重磅',
    title: '重磅级新闻（高影响核心进展）',
    fillColor: '#cc785c',
    emptyColor: '#e2cdc4',
    badgeClass:
      'border-[var(--accent-coral)]/55 bg-[var(--accent-coral-tint)] text-[var(--accent-coral-active)] font-semibold',
  },
  2: {
    label: '重要',
    title: '重要级新闻（核心宏观/政策/产业动向）',
    fillColor: '#181715',
    emptyColor: '#c4bbb0',
    badgeClass: 'border-[var(--rule-strong)] bg-[var(--paper-soft)] text-[var(--ink-primary)] font-medium',
  },
  1: {
    label: '关注',
    title: '常规关注动态（有明确信息增量）',
    fillColor: '#8a8277',
    emptyColor: '#d0c7bc',
    badgeClass: 'border-[var(--rule-hairline)] bg-transparent text-[var(--ink-muted)]',
  },
};

interface ImportanceBadgeProps {
  story: Story;
  size?: 'sm' | 'md';
  showLabel?: boolean;
}

/**
 * Broadsheet Diamond Importance Mark (报刊菱形印记 3 档):
 *   ◆◆◆ 重磅 | ◆◆◇ 重要 | ◆◇◇ 关注
 * Crisp inline SVG diamonds guarantee identical rendering across all OS fonts.
 */
export function ImportanceBadge({
  story,
  size = 'md',
  showLabel = true,
}: ImportanceBadgeProps) {
  const tier = getImportanceTier(story);
  const meta = TIER_META[tier];
  const isSm = size === 'sm';

  return (
    <span
      title={meta.title}
      aria-label={`重要度：${meta.label}`}
      className={`inline-flex shrink-0 items-center gap-1 border leading-none ${
        isSm ? 'px-1.5 py-[2px] text-[10.5px]' : 'px-1.5 py-[3px] text-[11px]'
      } ${meta.badgeClass}`}
    >
      <svg
        width={isSm ? 21 : 24}
        height={isSm ? 7 : 8}
        viewBox="0 0 24 8"
        aria-hidden="true"
        className="shrink-0"
      >
        {[0, 1, 2].map((idx) => {
          const cx = 4 + idx * 8;
          const filled = idx < tier;
          return (
            <polygon
              key={idx}
              points={`${cx},0.8 ${cx + 3.1},4 ${cx},7.2 ${cx - 3.1},4`}
              fill={filled ? meta.fillColor : 'none'}
              stroke={filled ? meta.fillColor : meta.emptyColor}
              strokeWidth={1.1}
            />
          );
        })}
      </svg>
      {showLabel && <span>{meta.label}</span>}
    </span>
  );
}
