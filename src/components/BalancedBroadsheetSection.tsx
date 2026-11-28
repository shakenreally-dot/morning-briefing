import type { BalancedBroadsheet } from '../utils/layout';
import type { Story } from '../types/news';
import { StoryArticle } from './StoryArticle';

interface BalancedBroadsheetSectionProps {
  plan: BalancedBroadsheet;
  aboveFoldTop?: boolean;
  preferGraphicOverPhoto?: boolean;
  readIds: Set<string>;
  savedIds: Set<string>;
  skippedIds: Set<string>;
  focusedStoryId: string | null;
  forceTimelineMap: Record<string, boolean>;
  onToggleRead: (story: Story) => void;
  onToggleSave: (story: Story) => void;
  onToggleSkip: (story: Story) => void;
  onMarkRead: (story: Story) => void;
}

/**
 * Shared dynamic broadsheet stream used across A1, A2, A3, B1, and C1:
 * renders stacked horizontal pairs, optional horizontal visual leads, or
 * independent height-balanced dual newspaper columns.
 */
export function BalancedBroadsheetSection({
  plan,
  aboveFoldTop = true,
  preferGraphicOverPhoto = false,
  readIds,
  savedIds,
  skippedIds,
  focusedStoryId,
  forceTimelineMap,
  onToggleRead,
  onToggleSave,
  onToggleSkip,
  onMarkRead,
}: BalancedBroadsheetSectionProps) {
  const commonProps = (story: Story) => ({
    story,
    preferGraphicOverPhoto,
    isRead: readIds.has(story.id),
    isSaved: savedIds.has(story.id),
    isSkipped: skippedIds.has(story.id),
    isKeyboardFocused: focusedStoryId === story.id,
    forceTimelineOpen: forceTimelineMap[story.id],
    onToggleRead,
    onToggleSave,
    onToggleSkip,
    onMarkRead,
  });

  const hasColumns = plan.leftCol.length > 0 || plan.rightCol.length > 0;

  return (
    <>
      {plan.stackedPair && (
        <section className="space-y-7">
          <StoryArticle
            {...commonProps(plan.stackedPair[0])}
            variant="feature"
            aboveFold={aboveFoldTop}
            horizontalMedia
          />
          <div className="border-t border-[var(--rule-hairline)] pt-7">
            <StoryArticle
              {...commonProps(plan.stackedPair[1])}
              variant="standard"
              aboveFold={aboveFoldTop}
              defaultTimelineOpen={plan.stackedPair[1].timeline.length > 0}
            />
          </div>
        </section>
      )}

      {plan.bannerLead && (
        <section className={hasColumns ? 'border-b border-[var(--rule-ink)] pb-7' : ''}>
          <StoryArticle
            {...commonProps(plan.bannerLead)}
            variant="feature"
            aboveFold={aboveFoldTop}
            horizontalMedia
          />
        </section>
      )}

      {hasColumns && (
        <section className={plan.bannerLead ? 'mt-7' : ''}>
          <div className="grid grid-cols-1 gap-8 md:grid-cols-2 md:gap-0">
            <div className="divide-y divide-[var(--rule-hairline)] md:border-r md:border-[var(--rule-hairline)] md:pr-8">
              {plan.leftCol.map((story, idx) => (
                <div key={story.id} className={idx === 0 ? 'pb-7 last:pb-0' : 'py-7 last:pb-0'}>
                  <StoryArticle
                    {...commonProps(story)}
                    variant={idx === 0 && !plan.bannerLead ? 'feature' : 'standard'}
                    aboveFold={aboveFoldTop && idx === 0 && !plan.bannerLead}
                    revealDelay={idx * 70}
                    defaultTimelineOpen={plan.autoExpandTimelineIds.has(story.id)}
                  />
                </div>
              ))}
            </div>

            <div className="divide-y divide-[var(--rule-hairline)] md:pl-8">
              {plan.rightCol.map((story, idx) => (
                <div key={story.id} className={idx === 0 ? 'pb-7 last:pb-0' : 'py-7 last:pb-0'}>
                  <StoryArticle
                    {...commonProps(story)}
                    variant={idx === 0 && !plan.bannerLead ? 'feature' : 'standard'}
                    aboveFold={aboveFoldTop && idx === 0 && !plan.bannerLead}
                    revealDelay={idx * 70 + 45}
                    defaultTimelineOpen={plan.autoExpandTimelineIds.has(story.id)}
                  />
                </div>
              ))}
            </div>
          </div>
        </section>
      )}
    </>
  );
}
