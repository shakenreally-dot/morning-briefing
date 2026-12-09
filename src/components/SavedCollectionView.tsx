import type { MouseEvent } from 'react';
import { ArrowRight, ArrowUpRight, Bookmark } from 'lucide-react';
import type { StorySource, WorkbenchEventIndex, WorkbenchFeatureEvent } from '../types/news';
import { formatFlexibleTime } from '../utils/edition';
import {
  collectFeatureSources,
  countMedia,
  editionHref,
  eventHref,
  featureHref,
  homeHref,
  resolveExplicitTopicEventId,
} from '../utils/reading';
import { BrandMark } from './BrandMark';
import { ScanList, type OpenStory, type StoryItem } from './ReadingPaper';

interface SavedCollectionViewProps {
  savedFeatures: WorkbenchFeatureEvent[];
  archivedLinks: { id: string; label: string; href: string; eventId?: string }[];
  savedStories: StoryItem[];
  pendingStoryCount: number;
  readIds: Set<string>;
  skippedIds: Set<string>;
  eventIndex?: WorkbenchEventIndex | null;
  getSources: (item: StoryItem) => StorySource[];
  onOpenFeature: (event: WorkbenchFeatureEvent) => void;
  onOpenEvent?: (eventId: string) => void;
  onOpenStory: OpenStory;
  onGoHome: () => void;
  onGoBriefing: () => void;
}

function followLink(e: MouseEvent<HTMLAnchorElement>, action: () => void) {
  if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  action();
}

export function SavedCollectionView({
  savedFeatures,
  archivedLinks,
  savedStories,
  pendingStoryCount,
  readIds,
  skippedIds,
  eventIndex,
  getSources,
  onOpenFeature,
  onOpenEvent,
  onOpenStory,
  onGoHome,
  onGoBriefing,
}: SavedCollectionViewProps) {
  const totalCount = savedFeatures.length + savedStories.length + archivedLinks.length;

  return (
    <div className="wb-shell">
      <header className="wb-masthead">
        <div className="wb-masthead-row wb-top-safe-left">
          <div className="flex min-w-0 items-center gap-3">
            <BrandMark size={22} className="shrink-0 text-[var(--ink-primary)]" />
            <div className="min-w-0">
              <div className="wb-english-wordmark truncate">SHAKEN WORKBENCH</div>
              <div className="font-ui mt-0.5 text-[11.5px] font-medium text-[var(--accent-coral-deep)]">
                个人收藏夹 · 跨精选与日报
              </div>
            </div>
          </div>

          <div className="font-ui flex items-center gap-3 text-[12.5px]">
            <a
              href={homeHref()}
              onClick={(e) => followLink(e, onGoHome)}
              className="text-[var(--ink-muted)] hover:text-[var(--ink-primary)]"
            >
              返回精选
            </a>
            <span className="text-[var(--rule-strong)]" aria-hidden="true">
              /
            </span>
            <a
              href={editionHref()}
              onClick={(e) => followLink(e, onGoBriefing)}
              className="text-[var(--ink-muted)] hover:text-[var(--ink-primary)]"
            >
              前往日报
            </a>
          </div>
        </div>
      </header>

      <main id="main" tabIndex={-1} className="px-4 py-7 sm:px-8 sm:py-9 lg:px-12">
        <div className="mb-7 flex flex-wrap items-baseline justify-between gap-3 border-b-2 border-[var(--rule-ink)] pb-3">
          <div className="flex items-center gap-2.5">
            <Bookmark className="h-5 w-5 text-[var(--accent-coral)]" />
            <h1 className="font-serif-headline text-[1.75rem] font-semibold text-[var(--ink-primary)] sm:text-[2rem]">
              我的收藏
            </h1>
          </div>
          <span className="font-ui text-[12px] text-[var(--ink-muted)]">
            共 {totalCount} 篇本地收藏
          </span>
        </div>

        {totalCount === 0 && pendingStoryCount === 0 ? (
          <section className="mx-auto max-w-xl border border-[var(--rule-hairline)] bg-[var(--paper-soft)]/70 px-6 py-10 text-center">
            <Bookmark className="mx-auto h-6 w-6 text-[var(--ink-soft)]" />
            <h2 className="font-serif-headline mt-3 text-[1.15rem] font-semibold text-[var(--ink-strong)]">
              暂无收藏篇目
            </h2>
            <p className="font-ui mt-1.5 text-[13px] leading-relaxed text-[var(--ink-muted)]">
              阅读「精选」专题或「日报」报道时点击「收藏」（或按键盘 S 键），即可保存在当前浏览器中随时回看。
            </p>
            <div className="font-ui mt-5 flex flex-wrap justify-center gap-3 text-[12.5px]">
              <a
                href={homeHref()}
                onClick={(e) => followLink(e, onGoHome)}
                className="inline-flex items-center gap-1.5 border border-[var(--rule-strong)] bg-[var(--paper-canvas)] px-3.5 py-1.5 font-medium text-[var(--ink-strong)] hover:border-[var(--accent-coral)]"
              >
                <span>浏览精选</span>
                <ArrowRight className="h-3.5 w-3.5" />
              </a>
              <a
                href={editionHref()}
                onClick={(e) => followLink(e, onGoBriefing)}
                className="inline-flex items-center gap-1.5 bg-[var(--ink-primary)] px-3.5 py-1.5 font-medium text-[var(--on-dark)] hover:bg-[var(--accent-coral-active)]"
              >
                <span>阅读今日日报</span>
                <ArrowRight className="h-3.5 w-3.5" />
              </a>
            </div>
          </section>
        ) : (
          <div className="space-y-9">
            {(savedFeatures.length > 0 || archivedLinks.length > 0) && (
              <section aria-labelledby="saved-features-heading">
                <div className="mb-2 flex items-baseline justify-between border-b border-[var(--rule-ink)] pb-2">
                  <h2
                    id="saved-features-heading"
                    className="font-serif-headline text-[1.2rem] font-semibold text-[var(--ink-primary)]"
                  >
                    精选收藏
                  </h2>
                  <span className="font-ui text-[11.5px] text-[var(--ink-muted)]">
                    {savedFeatures.length + archivedLinks.length} 项
                  </span>
                </div>
                <ul className="divide-y divide-[var(--rule-hairline)]">
                  {savedFeatures.map((ev) => {
                    const srcCount = countMedia(collectFeatureSources(ev));
                    const mappedEventId = resolveExplicitTopicEventId(eventIndex, ev);
                    const href = mappedEventId ? eventHref(mappedEventId) : featureHref(ev.id);
                    return (
                      <li key={ev.id} className="min-w-0 py-3.5">
                        <a
                          href={href}
                          onClick={(e) =>
                            followLink(e, () => {
                              if (mappedEventId && onOpenEvent) {
                                onOpenEvent(mappedEventId);
                              } else {
                                onOpenFeature(ev);
                              }
                            })
                          }
                          className="group flex items-start justify-between gap-4"
                        >
                          <div className="min-w-0">
                            <div className="font-serif-headline text-[1.08rem] font-semibold leading-snug text-[var(--ink-primary)] group-hover:text-[var(--accent-coral-deep)]">
                              {ev.title}
                            </div>
                            <div className="wb-meta-line mt-1">
                              {ev.category && <span>{ev.category}</span>}
                              {ev.updatedAt && (
                                <time dateTime={ev.updatedAt}>
                                  {formatFlexibleTime(ev.updatedAt)}
                                </time>
                              )}
                              {srcCount > 0 && <span>{srcCount} 个独立来源</span>}
                            </div>
                          </div>
                          <ArrowUpRight className="mt-1 h-4 w-4 shrink-0 text-[var(--accent-coral)]" />
                        </a>
                      </li>
                    );
                  })}
                  {archivedLinks.map(({ id, label, href, eventId }) => (
                    <li key={id} className="py-3">
                      <a href={href} className="font-ui text-[13px] text-[var(--accent-coral-deep)] hover:underline"
                        onClick={
                          href.startsWith('#')
                            ? (event) =>
                                followLink(event, () => {
                                  if (eventId && onOpenEvent) {
                                    onOpenEvent(eventId);
                                  } else {
                                    onOpenFeature({ id, title: label });
                                  }
                                })
                            : undefined
                        }>
                        {label}
                      </a>
                    </li>
                  ))}
                </ul>
              </section>
            )}

            {(savedStories.length > 0 || pendingStoryCount > 0) && (
              <section aria-labelledby="saved-stories-heading">
                <div className="mb-2 flex items-baseline justify-between border-b border-[var(--rule-ink)] pb-2">
                  <h2
                    id="saved-stories-heading"
                    className="font-serif-headline text-[1.2rem] font-semibold text-[var(--ink-primary)]"
                  >
                    日报剪报
                  </h2>
                  <span className="font-ui text-[11.5px] text-[var(--ink-muted)]">
                    {savedStories.length} 篇
                  </span>
                </div>
                {savedStories.length > 0 ? (
                  <ScanList
                    items={savedStories}
                    readIds={readIds}
                    skippedIds={skippedIds}
                    getSources={getSources}
                    onOpen={onOpenStory}
                  />
                ) : (
                  <p className="font-ui py-4 text-[13px] text-[var(--ink-muted)]">
                    正在检索历史刊期中的收藏稿件…
                  </p>
                )}
              </section>
            )}
          </div>
        )}
      </main>
    </div>
  );
}
