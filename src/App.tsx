import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { ArrowLeft, ArrowUpRight, RotateCw } from 'lucide-react';
import type {
  BrokerBriefsData,
  EditionUpdates,
  IssueMeta,
  MarketKey,
  MarketSnapshot,
  ReadingEditionData,
  RelatedEvent,
  ResearchSnapshotData,
  Story,
  WorkbenchEventDetail,
  WorkbenchEventIndex,
  WorkbenchFeatureEvent,
  WorkbenchFeaturesData,
} from './types/news';
import { readModelCompanies } from './utils/aihotModels';
import { editionLineup } from './utils/edition';
import {
  cancelActiveBookFlip,
  captureSheetSnapshot,
  runCenterCreaseBookFlip,
  type BookFlipSnapshot,
} from './utils/motion';
import {
  aihotFeaturedOriginal,
  archiveHref,
  brokerHref,
  buildMarketEditionEntries,
  canUsePreEditionSnapshot,
  collectAllWorkbenchFeatures,
  createResearchOnlyIssue,
  editionHref,
  editionReaderState,
  eventHref,
  extractIssueCalendarDate,
  featuredReadingHref,
  featureHref,
  findFeatureEvent,
  findMorningRedirect,
  findReadingArticle,
  findStory,
  hasFeatureMark,
  hasReadableMarketNews,
  hasStoryMark,
  historicalFeaturedStoryId,
  homeHref,
  individualReaderId,
  isCompanyLinkedFeatureId,
  isValidFeatureId,
  latestFormalEdition,
  loadMarks,
  mapFeatureMark,
  mapStoryMark,
  marketHref,
  marketNewsHref,
  modelsHref,
  pickRicherStory,
  readBoard,
  readBrokerBriefs,
  readEdition,
  readEditionIndex,
  readEditionMarket,
  readEditionReading,
  readStoryReading,
  readEventDetail,
  readEventIndex,
  readFeatureDetail,
  readHistoricalFeature,
  readPublishedRevision,
  readReaderFingerprint,
  readResearchIndexSnapshot,
  readResearchSnapshot,
  readRoute,
  safeLink,
  readUpdates,
  readJson,
  sameRecentRelease,
  resolveExplicitTopicEventId,
  resolveFeatureEventId,
  resolveHistoricalTopicEventId,
  resolveStoryEventId,
  savedHref,
  saveMarks,
  shanghaiDate,
  storyHref,
  type EditionBundle,
  type ReadingRoute,
} from './utils/reading';
import { ArchiveView } from './components/ArchiveDrawer';
import { BriefingMasthead } from './components/BriefingMasthead';
import { BrokerDetail } from './components/BrokerDetail';
import {
  findBrokerRow,
  resolveBrokerLedger,
  type ResolvedBrokerRow,
} from './components/BrokerMorningPanel';
import { DailyBriefingPaper } from './components/DailyBriefingPaper';
import {
  EventDetail,
  type EventOrderValue,
  type PrimaryArticleStatus,
} from './components/EventDetail';
import { FeatureDetail } from './components/FeatureDetail';
import { FloatingRailNav, type WorkbenchNavKey } from './components/FloatingRailNav';
import {
  ArticleTitle,
  editionCoverage,
  fallbackSources,
  StoryDetail,
  type StoryItem,
} from './components/ReadingPaper';
import { MarketEdition } from './components/MarketEdition';
import { MarketNewsDetail } from './components/MarketNewsDetail';
import { ModelsPage } from './components/ModelsPage';
import { SavedCollectionView } from './components/SavedCollectionView';
import { SearchModal } from './components/SearchModal';
import { readSelection, selectedArticle, selectedStory, selectedHref } from './utils/selected';
import { validIndex, type SelectedIndex } from './components/SelectedTimeline';
import { WorkbenchHome, type FeaturedFilters } from './components/WorkbenchHome';

const READ_STORAGE = 'morning-broadsheet-read-v1';
const READ_FEATURES_STORAGE = 'workbench-read-features-v1';
const SAVED_STORAGE = 'morning-broadsheet-saved-v1';
const SAVED_FEATURES_STORAGE = 'workbench-saved-features-v1';
const SKIPPED_STORAGE = 'morning-broadsheet-skipped-v1';
const CHECK_INTERVAL = 120_000;

interface ListPosition {
  routeKind: ReadingRoute['kind'];
  edition?: string;
  fromContents?: boolean;
  top: number;
  href: string;
}

interface EventAnchorHint {
  viewportTop: number;
  regionId?: string;
  matchIndex?: number;
}

interface EventViewPosition {
  eventId: string;
  top: number;
  href: string;
  order: EventOrderValue;
  developmentsExpanded: boolean;
  anchor?: EventAnchorHint;
}

function isVisibleMatchingAnchor(el: Element | null, href: string): el is HTMLAnchorElement {
  return (
    el instanceof HTMLAnchorElement &&
    el.getAttribute('href') === href &&
    el.tabIndex >= 0 &&
    el.getClientRects().length > 0
  );
}

function getMatchingAnchors(root: ParentNode, href: string): HTMLAnchorElement[] {
  return [...root.querySelectorAll<HTMLAnchorElement>('a[href]')].filter((item) =>
    isVisibleMatchingAnchor(item, href),
  );
}

function getAnchorRegion(el: HTMLAnchorElement): { regionId?: string; root: ParentNode } {
  const main = document.getElementById('main');
  const region = el.closest('section[id], aside[id], aside');
  if (region && (!main || main.contains(region))) {
    if (region.id) return { regionId: region.id, root: region };
    if (region.tagName === 'ASIDE') return { regionId: 'aside', root: region };
  }
  return { root: main ?? document };
}

function resolveRegionRoot(regionId?: string): ParentNode | null {
  if (!regionId) return null;
  const main = document.getElementById('main');
  if (regionId === 'aside') {
    return (main ?? document).querySelector('aside');
  }
  const el = document.getElementById(regionId);
  if (el && (!main || main.contains(el))) return el;
  return null;
}

function findEventRestoreLink(eventPos: EventViewPosition): HTMLAnchorElement | null {
  const anchor = eventPos.anchor;
  if (anchor?.regionId) {
    const regionRoot = resolveRegionRoot(anchor.regionId);
    if (regionRoot) {
      const regionLinks = getMatchingAnchors(regionRoot, eventPos.href);
      if (regionLinks.length > 0) {
        return regionLinks[anchor.matchIndex ?? 0] ?? regionLinks[0];
      }
    }
  }
  const main = document.getElementById('main') ?? document;
  const mainLinks = getMatchingAnchors(main, eventPos.href);
  if (mainLinks.length === 0) return null;
  if (anchor && typeof anchor.matchIndex === 'number' && !anchor.regionId) {
    return mainLinks[anchor.matchIndex] ?? mainLinks[0];
  }
  const inViewport = mainLinks.find((item) => {
    const rect = item.getBoundingClientRect();
    return rect.bottom > 0 && rect.top < window.innerHeight;
  });
  return inViewport ?? mainLinks[0];
}

function resolveEventPrimaryArticleId(event: WorkbenchEventDetail | undefined): string | undefined {
  if (!event) return undefined;
  if (isValidFeatureId(event.primaryArticleId)) {
    return event.primaryArticleId;
  }
  const hasMultipleDevs = (event.storyDetail?.developments?.length ?? 0) > 1;
  if (event.storyDetail && hasMultipleDevs) {
    return undefined;
  }
  for (const report of event.reports ?? []) {
    if (isValidFeatureId(report.articleId)) {
      return report.articleId;
    }
  }
  return undefined;
}

interface PendingFlip {
  snapshot: BookFlipSnapshot;
  direction: 'next' | 'prev';
  targetEdition: string;
}

interface DetailCacheEntry<T> {
  status: 'loading' | 'ready' | 'error';
  data?: T;
  stale?: boolean;
}

function invalidateDetailCache<T>(
  prev: Record<string, DetailCacheEntry<T>>,
): Record<string, DetailCacheEntry<T>> {
  let changed = false;
  const next: Record<string, DetailCacheEntry<T>> = {};
  for (const [id, entry] of Object.entries(prev)) {
    if (entry.data !== undefined) {
      if (entry.status !== 'ready' || !entry.stale) {
        next[id] = { status: 'ready', data: entry.data, stale: true };
        changed = true;
      } else {
        next[id] = entry;
      }
    } else {
      changed = true;
    }
  }
  return changed ? next : prev;
}

function currentUrl(hash: string) {
  const url = new URL(window.location.href);
  url.searchParams.delete('story');
  url.searchParams.delete('issue');
  url.hash = hash === '#' ? '' : hash;
  return url;
}

function setStoryMark(key: string, values: Set<string>, story: Story, value: boolean) {
  if (hasStoryMark(values, story) === value) return values;
  const next = mapStoryMark(values, story, value);
  saveMarks(key, next);
  return next;
}

function setFeatureMark(
  key: string,
  values: Set<string>,
  event: WorkbenchFeatureEvent,
  value: boolean,
) {
  if (hasFeatureMark(values, event) === value) return values;
  const next = mapFeatureMark(values, event, value);
  saveMarks(key, next);
  return next;
}

function sameEvent(first: Story, second: Story) {
  return Boolean((first.eventId && first.eventId === second.eventId) || first.id === second.id);
}

export function App() {
  const [route, setRoute] = useState<ReadingRoute>(readRoute);
  const [featuredFilters, setFeaturedFilters] = useState<FeaturedFilters>({ category: '', query: '', collapsedDays: [] });

  // Workbench Featured & Event state
  const [featuresData, setFeaturesData] = useState<WorkbenchFeaturesData | null>(null);
  const [selectedIndex, setSelectedIndex] = useState<SelectedIndex | null>(null);
  const refreshIndex = useCallback(async (signal?: AbortSignal) => {
    const next = await readJson<unknown>('workbench/selected-index.json', signal);
    if (!signal?.aborted && validIndex(next)) {
      setSelectedIndex(old => old && Date.parse(old.checkedAt) > Date.parse(next.checkedAt) ? old : next);
    }
  }, []);
  useEffect(() => {
    if (route.kind !== 'home') return;
    const controller = new AbortController();
    void refreshIndex(controller.signal).catch(() => {});
    return () => controller.abort();
  }, [route.kind, refreshIndex]);
  const [featuresLoading, setFeaturesLoading] = useState(true);
  const acceptedFeaturesAt = useRef(0);
  const applyFeatures = useCallback((snapshot: WorkbenchFeaturesData | null) => {
    if (!snapshot?.sync) return false;
    const time = Date.parse(snapshot.sync.checkedAt);
    if (!Number.isFinite(time) || time < acceptedFeaturesAt.current) return false;
    if (snapshot.timelineComplete !== undefined && time > acceptedFeaturesAt.current) {
      // This feed can change independently of the archive's reader fingerprint.
      setEventDetails(invalidateDetailCache);
      setFeatureDetails(invalidateDetailCache);
    }
    acceptedFeaturesAt.current = time;
    setFeaturesData(snapshot);
    return true;
  }, []);
  const [eventIndex, setEventIndex] = useState<WorkbenchEventIndex | null>(null);
  const [eventDetails, setEventDetails] = useState<
    Record<string, DetailCacheEntry<WorkbenchEventDetail>>
  >({});
  const [eventViewState, setEventViewState] = useState<
    Record<string, { order: EventOrderValue; developmentsExpanded: boolean }>
  >({});
  const [archivedFeatures, setArchivedFeatures] = useState<Record<string, WorkbenchFeatureEvent | null>>({});
  const [featureDetails, setFeatureDetails] = useState<
    Record<string, DetailCacheEntry<WorkbenchFeatureEvent>>
  >({});
  const [readerVersion, setReaderVersion] = useState(0);
  const [companyLinkedArticles, setCompanyLinkedArticles] = useState<WorkbenchFeatureEvent[] | null>(null);

  // Daily Briefing & 09:30 Research Snapshot state
  const [index, setIndex] = useState<IssueMeta[]>([]);
  const [indexLoaded, setIndexLoaded] = useState(false);
  const [researchIndex, setResearchIndex] = useState<string[]>([]);
  const [researchIndexLoaded, setResearchIndexLoaded] = useState(false);
  const [homeId, setHomeId] = useState<string>();
  const [bundles, setBundles] = useState<Record<string, EditionBundle>>({});
  const [missingEditions, setMissingEditions] = useState<Set<string>>(new Set());
  const [updates, setUpdates] = useState<Record<string, EditionUpdates>>({});
  const [checkedUpdates, setCheckedUpdates] = useState<Set<string>>(new Set());
  const [brokersByDate, setBrokersByDate] = useState<Record<string, BrokerBriefsData | null>>({});
  const [researchByDate, setResearchByDate] = useState<Record<string, ResearchSnapshotData | null>>({});
  const [readingByDate, setReadingByDate] = useState<Record<string, ReadingEditionData | null>>({});
  const [error, setError] = useState<{ edition?: string; text: string }>();
  const [newIssue, setNewIssue] = useState<IssueMeta>();
  const [legacyMissing, setLegacyMissing] = useState('');
  const [market, setMarket] = useState<MarketSnapshot | null>(null);
  const [marketsByDate, setMarketsByDate] = useState<Record<string, MarketSnapshot | null>>({});

  // Shared UI & marks state
  const [searchOpen, setSearchOpen] = useState(false);
  const [contentsEdition, setContentsEdition] = useState<string>();
  const [shortcutOpen, setShortcutOpen] = useState(false);
  const [toast, setToast] = useState<string>();
  const [readIds, setReadIds] = useState(() => loadMarks(READ_STORAGE));
  const [readFeatureIds, setReadFeatureIds] = useState(() => loadMarks(READ_FEATURES_STORAGE));
  const [savedIds, setSavedIds] = useState(() => loadMarks(SAVED_STORAGE));
  const [savedFeatureIds, setSavedFeatureIds] = useState(() => loadMarks(SAVED_FEATURES_STORAGE));
  const [skippedIds, setSkippedIds] = useState(() => loadMarks(SKIPPED_STORAGE));
  const [savedHistory, setSavedHistory] = useState<StoryItem[]>([]);

  // Refs for scroll restoration, center-crease lower-sheet flip, and timers
  const restoreRef = useRef<ListPosition | null>(null);
  const eventRestoreRef = useRef<EventViewPosition | null>(null);
  const lastEventClickRef = useRef<{ element: HTMLAnchorElement; href: string; ts: number } | null>(null);
  const cancelEventAnchorRestoreRef = useRef<(() => void) | null>(null);
  const previousPageRef = useRef('');
  const sheetRef = useRef<HTMLDivElement | null>(null);
  const pendingFlipRef = useRef<PendingFlip | null>(null);
  const toastTimeout = useRef<number | null>(null);
  const latestKnown = useRef<IssueMeta | null>(null);
  const latestRequest = useRef<AbortController | null>(null);
  const refreshing = useRef(false);
  const lastCheck = useRef(Date.now());
  const lastRelease = useRef<{ version: string; time: number } | undefined>(undefined);
  const lastViewedEditionRef = useRef<string | undefined>(undefined);
  const readerFingerprintRef = useRef<string | null>(null);
  const readerVersionRef = useRef(0);

  const applyReaderFingerprint = useCallback((nextFingerprint: string | null) => {
    const normalized = typeof nextFingerprint === 'string' ? nextFingerprint.trim() : '';
    if (!normalized) return;
    const prev = readerFingerprintRef.current;
    if (prev === null) {
      readerFingerprintRef.current = normalized;
      return;
    }
    if (prev === normalized) return;
    readerFingerprintRef.current = normalized;
    readerVersionRef.current += 1;
    setReaderVersion(readerVersionRef.current);
    setEventDetails(invalidateDetailCache);
    setFeatureDetails(invalidateDetailCache);
    setReadingByDate({});
  }, []);

  const verifiedResearchIndex = useMemo(
    () =>
      researchIndex.filter((d) => {
        const r = researchByDate[d];
        const b = brokersByDate[d];
        const bothCheckedAndEmpty =
          r !== undefined &&
          b !== undefined &&
          !(r && r.events.length > 0) &&
          !(b && b.brokers.length > 0);
        if (bothCheckedAndEmpty && route.kind === 'market') {
          // Keep the candidate while its dated close is loading. A failed read
          // resolves to null, so an empty date cannot pin the latest route.
          const close = marketsByDate[d];
          return close === undefined || Boolean(close?.markets.length || close?.missingMarkets?.length);
        }
        return !bothCheckedAndEmpty;
      }),
    [brokersByDate, marketsByDate, researchByDate, researchIndex, route.kind],
  );

  const preliminaryMarketEntries = useMemo(
    () => buildMarketEditionEntries(index, verifiedResearchIndex),
    [index, verifiedResearchIndex],
  );
  const latestMarketId = preliminaryMarketEntries[0]?.id ?? homeId;

  const waitingForMarketDate = route.kind === 'market' && !route.edition && !researchIndexLoaded;
  const editionId = waitingForMarketDate ? undefined :
    route.edition ??
    (route.kind === 'market'
      ? latestMarketId
      : route.kind === 'archive'
        ? lastViewedEditionRef.current
        : undefined) ??
    homeId;
  useEffect(() => {
    const viewed = route.kind === 'edition' ? editionId : route.edition;
    if (viewed && index.some((item) => item.id === viewed)) {
      lastViewedEditionRef.current = viewed;
    }
  }, [index, route.kind, route.edition, editionId]);

  const bundle = editionId ? bundles[editionId] : undefined;
  const matchedIndexMeta = useMemo(
    () => (editionId ? index.find((item) => item.id === editionId) : undefined),
    [editionId, index],
  );
  const resolvedCalendarDate = useMemo(() => {
    if (bundle?.issue.date) return bundle.issue.date;
    if (matchedIndexMeta?.date) return matchedIndexMeta.date;
    if (!editionId) return undefined;
    const extracted = extractIssueCalendarDate(editionId);
    return extracted || undefined;
  }, [bundle?.issue.date, editionId, matchedIndexMeta?.date]);

  const rawResearchEntry = resolvedCalendarDate ? researchByDate[resolvedCalendarDate] : undefined;
  const rawBrokerEntry = resolvedCalendarDate ? brokersByDate[resolvedCalendarDate] : undefined;
  const activeResearchSnap = rawResearchEntry ?? null;
  const activeBrokerSnap = rawBrokerEntry ?? null;
  const isKnownEdition = Boolean(matchedIndexMeta);
  const isResearchOnlyRoute =
    route.kind === 'market' || route.kind === 'broker' || route.kind === 'story';
  // A dated close can be published before either morning desk or the paper.
  // Never use the rolling board or grant access to a broker/story from a close.
  const datedClose = (route.kind === 'market' || route.kind === 'market-news') && editionId ? marketsByDate[editionId] : null;
  const hasStandaloneClose = Boolean(
    indexLoaded && !bundle && !isKnownEdition && datedClose &&
    datedClose.editionDate === editionId && (datedClose.markets.length > 0 || Boolean(datedClose.missingMarkets?.length)),
  );
  const isPreEdition = hasStandaloneClose || canUsePreEditionSnapshot({
    editionId,
    hasBundle: Boolean(bundle),
    isKnownEdition,
    researchIndex: verifiedResearchIndex,
    researchSnapshot: rawResearchEntry,
    brokerSnapshot: rawBrokerEntry,
  });
  const issueUpdates = editionId ? updates[editionId] ?? null : null;
  // A confirmed intraday article remains readable on a day with no newspaper.
  const standaloneUpdate = route.kind === 'update' && !isKnownEdition && editionId &&
    issueUpdates?.date === editionId && issueUpdates.events.some(item => item.id === route.id);
  const issue =
    bundle?.issue ??
    (standaloneUpdate && editionId
      ? { ...createResearchOnlyIssue(editionId), issueNumber: '财经精选' }
      : undefined) ??
    (isPreEdition && isResearchOnlyRoute && editionId
      ? createResearchOnlyIssue(editionId)
      : undefined);

  const isCalendarEditionId = Boolean(editionId && /^\d{4}-\d{2}-\d{2}$/.test(editionId));
  const sidecarsChecked = Boolean(
    !isCalendarEditionId ||
      (researchIndexLoaded &&
        editionId &&
        editionId in researchByDate &&
        editionId in brokersByDate &&
        ((route.kind !== 'market' && route.kind !== 'market-news') || editionId in marketsByDate)),
  );
  const isMissingEditionArchive = Boolean(
    editionId &&
      indexLoaded &&
      !bundle &&
      missingEditions.has(editionId) &&
      !isPreEdition &&
      (!isResearchOnlyRoute || sidecarsChecked),
  );

  const marketEntries = useMemo(
    () => buildMarketEditionEntries(index, verifiedResearchIndex, issue),
    [ index, issue, verifiedResearchIndex],
  );
  const editionIndex = index.findIndex((item) => item.id === editionId);
  const previousEdition = editionIndex >= 0 ? index[editionIndex + 1] : undefined;
  const nextEdition = editionIndex > 0 ? index[editionIndex - 1] : undefined;
  const marketEntryIndex = useMemo(() => {
    if (!editionId) return -1;
    const byId = marketEntries.findIndex((item) => item.id === editionId);
    if (byId >= 0) return byId;
    if (issue?.date) {
      return marketEntries.findIndex((item) => item.date === issue.date);
    }
    return -1;
  }, [editionId, issue?.date, marketEntries]);
  const previousMarketEdition =
    marketEntryIndex >= 0 ? marketEntries[marketEntryIndex + 1] : undefined;
  const nextMarketEdition =
    marketEntryIndex > 0 ? marketEntries[marketEntryIndex - 1] : undefined;
  const today = shanghaiDate();
  const latestId = latestFormalEdition(index)?.id;
  const isTodayLatest = Boolean(issue && !isPreEdition && issue.date === today && issue.id === latestId);

  const isBriefingDetail = route.kind === 'story' || route.kind === 'update';
  const isBriefingArea =
    route.kind === 'edition' ||
    route.kind === 'archive' ||
    route.kind === 'story' ||
    route.kind === 'update';

  const activeReadingSnap = resolvedCalendarDate ? readingByDate[resolvedCalendarDate] ?? null : null;
  const morningStory =
    route.kind === 'story' && route.id
      ? pickRicherStory(
          [
            findStory(issue?.events ?? [], route.id),
            findStory(bundle?.raw.events ?? [], route.id),
            findStory(activeResearchSnap?.events ?? [], route.id),
          ],
          activeReadingSnap,
        )
      : undefined;
  const redirect =
    route.kind === 'update' && route.id
      ? findMorningRedirect(issueUpdates, route.id)
      : undefined;
  const hourlyStory =
    !morningStory && !redirect && route.id && isBriefingDetail
      ? findStory(issueUpdates?.events ?? [], route.id)
      : undefined;
  const activeStory = morningStory ?? hourlyStory;
  const singleId = individualReaderId(activeStory);
  const singleUrl = singleId ? activeStory?.authority?.url : undefined;
  const readingKey = resolvedCalendarDate && singleId
    ? resolvedCalendarDate + '/' + singleId : resolvedCalendarDate;
  const selectedReading = readingKey ? readingByDate[readingKey] : undefined;
  const editionBody = editionReaderState(activeStory, selectedReading);
  const feedsReady = editionId ? checkedUpdates.has(editionId) : false;
  const researchReady = resolvedCalendarDate ? resolvedCalendarDate in researchByDate : true;
  const legacyPending =
    route.kind === 'story' &&
    !route.edition &&
    route.id &&
    !activeStory &&
    legacyMissing !== route.id;
  const readyDetail = activeStory
    ? editionBody === 'ready'
    : ((!!bundle || isPreEdition || isMissingEditionArchive) &&
      researchReady &&
      !redirect &&
      !legacyPending &&
      feedsReady);

  const allWorkbenchFeatures = useMemo(
    () => collectAllWorkbenchFeatures(featuresData),
    [featuresData],
  );
  const featureId = route.kind === 'feature' ? route.id : undefined;
  const recentFeature = featureId ? findFeatureEvent(allWorkbenchFeatures, featureId) : undefined;
  const companyLinkedFeature =
    featureId && companyLinkedArticles
      ? findFeatureEvent(companyLinkedArticles, featureId)
      : undefined;
  const cardFeature = featureId
    ? recentFeature ?? companyLinkedFeature ?? archivedFeatures[featureId] ?? undefined
    : undefined;
  const companyLinkedPending = Boolean(
    featureId &&
      !recentFeature &&
      isCompanyLinkedFeatureId(featureId) &&
      companyLinkedArticles === null,
  );
  const historicalFeaturePending = Boolean(
    featureId &&
      !recentFeature &&
      historicalFeaturedStoryId(featureId) &&
      !(featureId in archivedFeatures) &&
      (!error || index.length),
  );
  const needsReaderFile = Boolean(
    featureId &&
      isValidFeatureId(featureId) &&
      (cardFeature?.hasReaderFile === true ||
        featureId.startsWith('source-') ||
        (!cardFeature && !featuresLoading && !historicalFeaturePending && !companyLinkedPending)),
  );
  const detailEntry = featureId ? featureDetails[featureId] : undefined;
  const featureDetailPending = Boolean(
    needsReaderFile && (!detailEntry || detailEntry.status === 'loading'),
  );
  const featureDetailFailed = Boolean(needsReaderFile && detailEntry?.status === 'error');
  const activeFeature = featureId
    ? detailEntry?.status === 'ready' && detailEntry.data
      ? detailEntry.data
      : needsReaderFile
        ? undefined
        : cardFeature
    : undefined;

  const mappedFeatureEventId = useMemo(() => {
    if (route.kind !== 'feature' || !eventIndex) return undefined;
    if (activeFeature) {
      return resolveExplicitTopicEventId(eventIndex, activeFeature);
    }
    return resolveHistoricalTopicEventId(eventIndex, featureId);
  }, [route.kind, eventIndex, activeFeature, featureId]);

  const activeEventId = route.kind === 'event' ? route.id : undefined;
  const selectedEvent = featuresData?.hotEvents?.find(card => card.selectedPage && card.id === activeEventId);
  const rankedPrimaryId = activeEventId ? featuresData?.sync?.primary?.[activeEventId] : undefined;
  const eventDetailEntry = activeEventId ? eventDetails[activeEventId] : undefined;
  const eventDetailPending = Boolean(
    activeEventId && isValidFeatureId(activeEventId) && (!eventDetailEntry || eventDetailEntry.status === 'loading'),
  );
  const eventDetailFailed = Boolean(activeEventId && eventDetailEntry?.status === 'error');
  const activeEvent =
    activeEventId && eventDetailEntry?.status === 'ready' ? eventDetailEntry.data : undefined;

  const activePrimaryArticleId = useMemo(
    () => (route.kind === 'event' ? resolveEventPrimaryArticleId(activeEvent) : undefined),
    [activeEvent, route.kind],
  );
  const primaryArticleEntry = activePrimaryArticleId
    ? featureDetails[activePrimaryArticleId]
    : undefined;
  const activePrimaryArticle =
    activePrimaryArticleId && primaryArticleEntry?.status === 'ready'
      ? primaryArticleEntry.data
      : undefined;
  const primaryArticlePending = Boolean(
    activePrimaryArticleId && (!primaryArticleEntry || primaryArticleEntry.status === 'loading'),
  );
  const primaryArticleStatus: PrimaryArticleStatus = !activePrimaryArticleId
    ? 'none'
    : activePrimaryArticle
      ? 'ready'
      : primaryArticleEntry?.status === 'error'
        ? 'error'
        : 'loading';

  const primaryArticleNeedFetch = Boolean(
    route.kind === 'event' &&
      activePrimaryArticleId &&
      (!primaryArticleEntry ||
        primaryArticleEntry.status === 'loading' ||
        (primaryArticleEntry.status === 'ready' && primaryArticleEntry.stale)),
  );

  useEffect(() => {
    if (!primaryArticleNeedFetch || !activePrimaryArticleId) return;
    const controller = new AbortController();
    const fetchVersion = readerVersionRef.current;
    setFeatureDetails((prev) =>
      prev[activePrimaryArticleId]?.data !== undefined ||
      prev[activePrimaryArticleId]?.status === 'loading'
        ? prev
        : { ...prev, [activePrimaryArticleId]: { status: 'loading' } },
    );
    const report = activeEvent?.reports?.find(row => row.articleId === activePrimaryArticleId);
    void readFeatureDetail(activePrimaryArticleId, controller.signal, report)
      .then((detail) => {
        if (controller.signal.aborted || readerVersionRef.current !== fetchVersion) return;
        setFeatureDetails((prev) => {
          const existing = prev[activePrimaryArticleId];
          if (detail) {
            return {
              ...prev,
              [activePrimaryArticleId]: { status: 'ready', data: detail, stale: false },
            };
          }
          if (existing?.data !== undefined) {
            return {
              ...prev,
              [activePrimaryArticleId]: { status: 'ready', data: existing.data, stale: false },
            };
          }
          return { ...prev, [activePrimaryArticleId]: { status: 'error' } };
        });
      })
      .catch(() => {
        if (controller.signal.aborted || readerVersionRef.current !== fetchVersion) return;
        setFeatureDetails((prev) => {
          const existing = prev[activePrimaryArticleId];
          if (existing?.data !== undefined) {
            return {
              ...prev,
              [activePrimaryArticleId]: { status: 'ready', data: existing.data, stale: false },
            };
          }
          return { ...prev, [activePrimaryArticleId]: { status: 'error' } };
        });
      });
    return () => controller.abort();
  }, [activeEvent, activePrimaryArticleId, primaryArticleNeedFetch, readerVersion]);

  const eventDetailNeedFetch = Boolean(
    route.kind === 'event' &&
      activeEventId && (!featuresLoading || !activeEventId.startsWith('aihot-')) &&
      isValidFeatureId(activeEventId) &&
      (!eventDetailEntry ||
        eventDetailEntry.status === 'loading' ||
        (eventDetailEntry.status === 'ready' && eventDetailEntry.stale)),
  );

  useEffect(() => {
    if (!eventDetailNeedFetch || !activeEventId) return;
    const controller = new AbortController();
    const fetchVersion = readerVersionRef.current;
    setEventDetails((prev) =>
      prev[activeEventId]?.data !== undefined || prev[activeEventId]?.status === 'loading'
        ? prev
        : { ...prev, [activeEventId]: { status: 'loading' } },
    );
    void (selectedEvent ? selectedStory(selectedEvent, controller.signal)
      : readEventDetail(activeEventId, controller.signal, rankedPrimaryId))
      .then((detail) => {
        if (controller.signal.aborted || readerVersionRef.current !== fetchVersion) return;
        setEventDetails((prev) => {
          const existing = prev[activeEventId];
          if (detail) {
            return { ...prev, [activeEventId]: { status: 'ready', data: detail, stale: false } };
          }
          if (existing?.data !== undefined) {
            return { ...prev, [activeEventId]: { status: 'ready', data: existing.data, stale: false } };
          }
          return { ...prev, [activeEventId]: { status: 'error' } };
        });
      })
      .catch(() => {
        if (controller.signal.aborted || readerVersionRef.current !== fetchVersion) return;
        setEventDetails((prev) => {
          const existing = prev[activeEventId];
          if (existing?.data !== undefined) {
            return { ...prev, [activeEventId]: { status: 'ready', data: existing.data, stale: false } };
          }
          return { ...prev, [activeEventId]: { status: 'error' } };
        });
      });
    return () => controller.abort();
  }, [activeEventId, eventDetailNeedFetch, readerVersion, rankedPrimaryId, selectedEvent]);

  const featureDetailNeedFetch = Boolean(
    route.kind === 'feature' &&
      featureId &&
      needsReaderFile &&
      (!detailEntry ||
        detailEntry.status === 'loading' ||
        (detailEntry.status === 'ready' && detailEntry.stale)),
  );

  useEffect(() => {
    if (!featureDetailNeedFetch || !featureId) return;
    const controller = new AbortController();
    const fetchVersion = readerVersionRef.current;
    setFeatureDetails((prev) =>
      prev[featureId]?.data !== undefined || prev[featureId]?.status === 'loading'
        ? prev
        : { ...prev, [featureId]: { status: 'loading' } },
    );
    void (cardFeature?.selectedPage ? selectedArticle(cardFeature, controller.signal)
      : readFeatureDetail(featureId, controller.signal, cardFeature))
      .then((detail) => {
        if (controller.signal.aborted || readerVersionRef.current !== fetchVersion) return;
        setFeatureDetails((prev) => {
          const existing = prev[featureId];
          if (detail) {
            return { ...prev, [featureId]: { status: 'ready', data: detail, stale: false } };
          }
          if (existing?.data !== undefined) {
            return { ...prev, [featureId]: { status: 'ready', data: existing.data, stale: false } };
          }
          return { ...prev, [featureId]: { status: 'error' } };
        });
      })
      .catch(() => {
        if (controller.signal.aborted || readerVersionRef.current !== fetchVersion) return;
        setFeatureDetails((prev) => {
          const existing = prev[featureId];
          if (existing?.data !== undefined) {
            return { ...prev, [featureId]: { status: 'ready', data: existing.data, stale: false } };
          }
          return { ...prev, [featureId]: { status: 'error' } };
        });
      });
    return () => controller.abort();
  }, [featureDetailNeedFetch, featureId, readerVersion, cardFeature]);

  useEffect(() => {
    const needsForSaved =
      route.kind === 'saved' &&
      companyLinkedArticles === null &&
      [...savedFeatureIds].some((id) => isCompanyLinkedFeatureId(id));
    if (!companyLinkedPending && !needsForSaved) return;
    const controller = new AbortController();
    void readModelCompanies(controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) {
          setCompanyLinkedArticles(data?.linkedArticles ?? []);
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setCompanyLinkedArticles([]);
        }
      });
    return () => controller.abort();
  }, [companyLinkedArticles, companyLinkedPending, route.kind, savedFeatureIds]);

  useEffect(() => {
    if (!featureId || featuresLoading || !historicalFeaturePending || !index.length) return;
    const controller = new AbortController();
    void readHistoricalFeature(featureId, index, controller.signal)
      .then((feature) => {
        if (!controller.signal.aborted) setArchivedFeatures((prior) => ({ ...prior, [featureId]: feature ?? null }));
      })
      .catch(() => {
        if (!controller.signal.aborted) setArchivedFeatures((prior) => ({ ...prior, [featureId]: null }));
      });
    return () => controller.abort();
  }, [featureId, featuresLoading, historicalFeaturePending, index]);

  const activeNavKey: WorkbenchNavKey =
    route.kind === 'models' || route.kind === 'saved' || route.kind === 'market'
      ? route.kind
      : route.kind === 'broker' || route.kind === 'market-news'
        ? 'market'
        : activeStory?.section === 'A3'
          ? 'market'
          : isBriefingArea
            ? 'briefing'
            : 'featured';

  const showToast = useCallback((message: string) => {
    setToast(message);
    if (toastTimeout.current !== null) window.clearTimeout(toastTimeout.current);
    toastTimeout.current = window.setTimeout(() => setToast(undefined), 2300);
  }, []);

  useEffect(
    () => () => {
      cancelActiveBookFlip();
      if (toastTimeout.current !== null) window.clearTimeout(toastTimeout.current);
    },
    [],
  );

  // Dynamic document title reflecting current workbench surface
  useEffect(() => {
    if (route.kind === 'home') {
      document.title = 'Shaken Workbench · 精选';
    } else if (route.kind === 'event') {
      document.title = activeEvent
        ? `${activeEvent.title} · Shaken Workbench`
        : '事件专题 · Shaken Workbench';
    } else if (route.kind === 'feature') {
      document.title = activeFeature
        ? `${activeFeature.title} · Shaken Workbench`
        : '精选详情 · Shaken Workbench';
    } else if (route.kind === 'market') {
      document.title = issue ? `股市 · ${issue.date} · Shaken Workbench` : '股市 · Shaken Workbench';
    } else if (route.kind === 'market-news') {
      document.title = resolvedCalendarDate
        ? `收盘要闻 · ${resolvedCalendarDate} · Shaken Workbench`
        : '收盘要闻 · Shaken Workbench';
    } else if (route.kind === 'broker') {
      document.title = issue ? `券商晨会 · ${issue.date} · Shaken Workbench` : '券商晨会 · Shaken Workbench';
    } else if (route.kind === 'models') {
      document.title = '模型榜 · Shaken Workbench';
    } else if (route.kind === 'saved') {
      document.title = '我的收藏 · Shaken Workbench';
    } else if (isBriefingDetail && activeStory) {
      document.title = `${activeStory.title} · 晨间简报`;
    } else if (route.kind === 'archive') {
      document.title = '往期报刊 · 晨间简报';
    } else if (issue) {
      document.title = `晨间简报 · ${issue.date} ${issue.issueNumber}`;
    } else {
      document.title = '晨间简报 · Shaken Workbench';
    }
  }, [activeEvent, activeFeature, activeStory, isBriefingDetail, issue, resolvedCalendarDate, route.kind]);

  const navigate = useCallback(
    (href: string, method: 'push' | 'replace', state: object | null = null) => {
      latestRequest.current?.abort();
      cancelActiveBookFlip();
      cancelEventAnchorRestoreRef.current?.();
      pendingFlipRef.current = null;
      const url = currentUrl(href);
      if (method === 'replace') window.history.replaceState(state, '', url);
      else window.history.pushState(state, '', url);
      setRoute(readRoute());
    },
    [],
  );

  useEffect(() => {
    if (route.kind !== 'feature' || !mappedFeatureEventId) return;
    const currentState =
      window.history.state && typeof window.history.state === 'object'
        ? (window.history.state as Record<string, unknown>)
        : {};
    const hasReturnTarget = Boolean(
      currentState.workbenchDetail ||
        currentState.workbenchFeature ||
        currentState.workbenchFromEvent ||
        currentState.workbenchEventEntry,
    );
    navigate(eventHref(mappedFeatureEventId), 'replace', {
      ...currentState,
      ...(hasReturnTarget ? { workbenchEventEntry: true } : {}),
    });
  }, [route.kind, mappedFeatureEventId, navigate]);

  // History & hash synchronization with exact list-position restoration
  useEffect(() => {
    const oldMode = window.history.scrollRestoration;
    window.history.scrollRestoration = 'manual';
    const onNavigation = () => {
      latestRequest.current?.abort();
      cancelActiveBookFlip();
      cancelEventAnchorRestoreRef.current?.();
      pendingFlipRef.current = null;
      const next = readRoute();
      const isListRoute =
        next.kind === 'home' || next.kind === 'edition' || next.kind === 'saved' || next.kind === 'market';
      const position = isListRoute
        ? (window.history.state?.workbenchList as ListPosition | undefined)
        : undefined;
      restoreRef.current = position ?? null;

      if (next.kind === 'event' && next.id) {
        const evPos = window.history.state?.workbenchEventPosition as EventViewPosition | undefined;
        if (evPos && evPos.eventId === next.id) {
          eventRestoreRef.current = evPos;
          setEventViewState((prev) => ({
            ...prev,
            [evPos.eventId]: {
              order: evPos.order ?? 'desc',
              developmentsExpanded: Boolean(evPos.developmentsExpanded),
            },
          }));
        } else {
          eventRestoreRef.current = null;
        }
      } else {
        eventRestoreRef.current = null;
      }

      setRoute(next);
    };
    window.addEventListener('popstate', onNavigation);
    window.addEventListener('hashchange', onNavigation);
    return () => {
      window.history.scrollRestoration = oldMode;
      window.removeEventListener('popstate', onNavigation);
      window.removeEventListener('hashchange', onNavigation);
      latestRequest.current?.abort();
      cancelEventAnchorRestoreRef.current?.();
    };
  }, []);

  const startEventAnchorRestore = useCallback((eventPos: EventViewPosition) => {
    cancelEventAnchorRestoreRef.current?.();
    cancelEventAnchorRestoreRef.current = null;

    const anchor = eventPos.anchor;
    if (!anchor || !Number.isFinite(anchor.viewportTop)) {
      window.scrollTo(0, eventPos.top);
      const links = getMatchingAnchors(document.getElementById('main') ?? document, eventPos.href);
      (links[0] ?? document.getElementById('main'))?.focus({ preventScroll: true });
      return;
    }

    let cancelled = false;
    let focused = false;
    let rafId1 = 0;
    let rafId2 = 0;
    let timeoutId = 0;
    let observer: ResizeObserver | null = null;
    let lastProgrammaticScrollTs = 0;
    let lastProgrammaticScrollY = window.scrollY;

    const cleanup = () => {
      if (cancelled) return;
      cancelled = true;
      if (rafId1) window.cancelAnimationFrame(rafId1);
      if (rafId2) window.cancelAnimationFrame(rafId2);
      if (timeoutId) window.clearTimeout(timeoutId);
      observer?.disconnect();
      window.removeEventListener('wheel', onUserIntent);
      window.removeEventListener('touchstart', onUserIntent);
      window.removeEventListener('keydown', onUserKeyDown);
      window.removeEventListener('scroll', onScroll);
      if (cancelEventAnchorRestoreRef.current === cleanup) {
        cancelEventAnchorRestoreRef.current = null;
      }
    };

    const onUserIntent = () => {
      cleanup();
    };

    const onUserKeyDown = (e: KeyboardEvent) => {
      if (
        e.key === 'ArrowUp' ||
        e.key === 'ArrowDown' ||
        e.key === 'PageUp' ||
        e.key === 'PageDown' ||
        e.key === 'Home' ||
        e.key === 'End' ||
        e.key === ' '
      ) {
        cleanup();
      }
    };

    const onScroll = () => {
      if (
        performance.now() - lastProgrammaticScrollTs > 120 &&
        Math.abs(window.scrollY - lastProgrammaticScrollY) > 2
      ) {
        cleanup();
      }
    };

    const align = () => {
      if (cancelled) return false;
      const link = findEventRestoreLink(eventPos);
      if (!link) return false;
      const rect = link.getBoundingClientRect();
      const delta = rect.top - anchor.viewportTop;
      if (Math.abs(delta) > 1) {
        const targetTop = Math.max(0, window.scrollY + delta);
        lastProgrammaticScrollTs = performance.now();
        window.scrollTo(0, targetTop);
        lastProgrammaticScrollY = window.scrollY;
      }
      if (!focused) {
        link.focus({ preventScroll: true });
        focused = true;
      }
      return true;
    };

    if (!align()) {
      window.scrollTo(0, eventPos.top);
      document.getElementById('main')?.focus({ preventScroll: true });
    }

    cancelEventAnchorRestoreRef.current = cleanup;
    window.addEventListener('wheel', onUserIntent, { passive: true });
    window.addEventListener('touchstart', onUserIntent, { passive: true });
    window.addEventListener('keydown', onUserKeyDown, { passive: true });
    window.addEventListener('scroll', onScroll, { passive: true });

    rafId1 = window.requestAnimationFrame(() => {
      align();
      rafId2 = window.requestAnimationFrame(() => {
        align();
      });
    });

    const mainEl = document.getElementById('main');
    if (mainEl && typeof ResizeObserver !== 'undefined') {
      observer = new ResizeObserver(() => {
        align();
      });
      observer.observe(mainEl);
    }

    timeoutId = window.setTimeout(cleanup, 3000);
  }, []);

  useLayoutEffect(() => {
    if (route.kind === 'edition' && !bundle && !isMissingEditionArchive) return;
    if ((route.kind === 'market' || route.kind === 'broker') && !issue && !isMissingEditionArchive) return;
    if (route.kind === 'broker' && issue?.date && !(issue.date in brokersByDate)) return;
    if (isBriefingDetail && !readyDetail) return;
    if (route.kind === 'home' && featuresLoading) return;
    if (
      route.kind === 'event' &&
      ((eventDetailPending && !activeEvent) || (primaryArticlePending && !activePrimaryArticle))
    ) {
      return;
    }
    if (
      route.kind === 'feature' &&
      (featuresLoading || historicalFeaturePending || companyLinkedPending || featureDetailPending) &&
      !activeFeature
    ) {
      return;
    }
    if (
      route.kind === 'market-news' &&
      resolvedCalendarDate &&
      (!(resolvedCalendarDate in marketsByDate) || !(resolvedCalendarDate in readingByDate))
    ) {
      return;
    }

    const pageKey = route.kind === 'home' || route.kind === 'saved' || route.kind === 'models'
      ? route.kind : [route.kind, route.kind === 'feature' || route.kind === 'event' ? '' : editionId ?? '', route.id ?? ''].join('/');
    if (previousPageRef.current === pageKey) return;
    previousPageRef.current = pageKey;

    if (route.kind === 'event') {
      const eventPos = eventRestoreRef.current;
      eventRestoreRef.current = null;
      if (eventPos && eventPos.eventId === route.id) {
        startEventAnchorRestore(eventPos);
        return;
      }
      window.scrollTo(0, 0);
      document.getElementById('event-detail-heading')?.focus({ preventScroll: true });
      return;
    }

    const position = restoreRef.current;
    restoreRef.current = null;
    if (position && position.routeKind === route.kind) {
      window.scrollTo(0, position.top);
      const links = [...document.querySelectorAll<HTMLAnchorElement>(
        position.fromContents ? '#edition-contents a[href], main a[href]' : 'main a[href]',
      )];
      const link = links.find((item) => item.getAttribute('href') === position.href &&
        item.tabIndex >= 0 && item.getClientRects().length > 0);
      (link ?? document.getElementById('main'))?.focus({ preventScroll: true });
      return;
    }

    window.scrollTo(0, 0);
    const headingId = isBriefingDetail ? 'reading-story-heading'
      : route.kind === 'feature' ? 'feature-detail-heading'
        : route.kind === 'broker' ? 'broker-detail-heading'
          : route.kind === 'market-news' ? 'market-news-detail-heading'
            : route.kind === 'models' ? 'models-heading'
              : route.kind === 'market' ? 'market-edition-heading' : '';
    if (headingId) document.getElementById(headingId)?.focus({ preventScroll: true });

    const pending = pendingFlipRef.current;
    if (pending && route.kind === 'edition' && pending.targetEdition === editionId) {
      pendingFlipRef.current = null;
      if (sheetRef.current) void runCenterCreaseBookFlip(pending.snapshot, sheetRef.current, pending.direction);
    }
  }, [activeEvent, activeFeature, activePrimaryArticle, activeStory, brokersByDate, bundle, companyLinkedPending, editionId, eventDetailPending, featureDetailPending, featuresLoading, historicalFeaturePending, isBriefingDetail, isMissingEditionArchive, issue?.date, marketsByDate, primaryArticlePending, readingByDate, readyDetail, resolvedCalendarDate, route.id, route.kind]);

  // Keep the feature archive off the critical path for the morning paper and market.
  const linksToFeatures = useMemo(() => {
    const content = singleId && selectedReading?.articles?.[singleId];
    return content && (content.aihotPage || JSON.stringify(content.bodyBlocks ?? []).includes('aihot.news/'));
  }, [selectedReading, singleId]);
  const needFeatures = searchOpen || ['home', 'feature', 'event', 'models', 'saved'].includes(route.kind)
    || Boolean(isBriefingDetail && activeStory && (!singleId || linksToFeatures));
  useEffect(() => {
    if (!needFeatures || !featuresLoading) return;
    const controller = new AbortController();

    void readSelection(controller.signal, acceptedFeaturesAt.current)
      .then((data) => {
        if (controller.signal.aborted) return;
        applyFeatures(data);
        setFeaturesLoading(false);
      })
      .catch(() => {
        if (!controller.signal.aborted) setFeaturesLoading(false);
      });

    return () => controller.abort();
  }, [needFeatures, featuresLoading, applyFeatures]);

  useEffect(() => {
    const controller = new AbortController();
    void readEventIndex(controller.signal)
      .then((idx) => {
        if (!controller.signal.aborted && idx) setEventIndex(idx);
      })
      .catch(() => {});

    void readReaderFingerprint(controller.signal)
      .then((fp) => {
        if (!controller.signal.aborted && fp && readerFingerprintRef.current === null) {
          applyReaderFingerprint(fp);
        }
      })
      .catch(() => {});

    void readEditionIndex(controller.signal)
      .then(({ list, latest }) => {
        if (controller.signal.aborted || latestKnown.current) return;
        latestKnown.current = latest;
        setIndex(list);
        setHomeId(latest.id);
        setIndexLoaded(true);
      })
      .catch((err: Error) => {
        if (controller.signal.aborted || latestKnown.current) return;
        setIndexLoaded(true);
        setError({ text: err.message });
      });

    void readResearchIndexSnapshot(controller.signal)
      .then((dates) => {
        if (controller.signal.aborted) return;
        if (dates !== null) setResearchIndex(dates);
        setResearchIndexLoaded(true);
      })
      .catch(() => {
        if (!controller.signal.aborted) setResearchIndexLoaded(true);
      });

    void readBoard<MarketSnapshot>('market').then((data) => {
      if (!controller.signal.aborted) setMarket(data);
    });

    return () => controller.abort();
  }, []);

  // The morning market desk has no paper yet. Do not request known missing files.
  const onlyMorningDesk = (route.kind === 'market' || route.kind === 'market-news' || route.kind === 'broker') &&
    (!indexLoaded || !researchIndexLoaded || isPreEdition ||
      ((route.kind === 'market' || route.kind === 'market-news') && !isKnownEdition && !sidecarsChecked));
  // Changes to the update feed must not cancel a direct request for the morning issue.
  const waitForUpdate = route.kind === 'update' && (!indexLoaded || !isKnownEdition);
  const absentUpdate = waitForUpdate && indexLoaded && feedsReady && !standaloneUpdate;
  useEffect(() => {
    if (!editionId || bundle || onlyMorningDesk || missingEditions.has(editionId)) return;
    if (waitForUpdate) {
      if (absentUpdate) {
        setMissingEditions(previous => new Set(previous).add(editionId));
      }
      return;
    }
    const controller = new AbortController();
    void readEdition(editionId, controller.signal)
      .then((selected) => {
        if (controller.signal.aborted) return;
        setBundles((previous) => ({ ...previous, [editionId]: selected }));
        setMissingEditions((previous) => {
          if (!previous.has(editionId)) return previous;
          const next = new Set(previous);
          next.delete(editionId);
          return next;
        });
      })
      .catch(() => {
        if (controller.signal.aborted) return;
        setMissingEditions((previous) => new Set(previous).add(editionId));
      });
    return () => controller.abort();
  }, [editionId, bundle, missingEditions, onlyMorningDesk, waitForUpdate, absentUpdate]);

  // Load intraday updates for current edition
  useEffect(() => {
    if (!editionId || onlyMorningDesk) return;
    const controller = new AbortController();
    void readUpdates(editionId, controller.signal).then((data) => {
      if (controller.signal.aborted) return;
      if (data) setUpdates((previous) => ({ ...previous, [editionId]: data }));
      setCheckedUpdates((previous) => new Set(previous).add(editionId));
    });
    return () => controller.abort();
  }, [editionId, onlyMorningDesk]);

  // Load Broker Morning Briefings, 09:30 Research Snapshots & Reading Full-Text data per date
  const issueDate = issue?.date ?? resolvedCalendarDate;
  useEffect(() => {
    if ((route.kind !== 'market' && route.kind !== 'market-news') || !issueDate || issueDate in marketsByDate) return;
    const controller = new AbortController();
    void readEditionMarket(issueDate, controller.signal)
      .then((snapshot) => {
        if (!controller.signal.aborted) setMarketsByDate((previous) => ({ ...previous, [issueDate]: snapshot }));
      })
      .catch(() => {
        if (!controller.signal.aborted) setMarketsByDate((previous) => ({ ...previous, [issueDate]: null }));
      });
    return () => controller.abort();
  }, [issueDate, marketsByDate, route.kind]);

  const needsBrokers = Boolean(issueDate && !(issueDate in brokersByDate));
  const needsResearch = Boolean(issueDate && !(issueDate in researchByDate));
  useEffect(() => {
    if (!issueDate || !needsBrokers) return;
    const controller = new AbortController();
    void readBrokerBriefs(issueDate, controller.signal)
      .then((data) => {
        if (controller.signal.aborted) return;
        setBrokersByDate((prev) => ({ ...prev, [issueDate]: data }));
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setBrokersByDate((prev) => ({ ...prev, [issueDate]: null }));
        }
      });
    return () => controller.abort();
  }, [issueDate, needsBrokers]);

  useEffect(() => {
    if (!issueDate || !needsResearch) return;
    const controller = new AbortController();
    void readResearchSnapshot(issueDate, controller.signal)
      .then((data) => {
        if (controller.signal.aborted) return;
        setResearchByDate((prev) => ({ ...prev, [issueDate]: data }));
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setResearchByDate((prev) => ({ ...prev, [issueDate]: null }));
        }
      });
    return () => controller.abort();
  }, [issueDate, needsResearch]);

  // Finishing a small broker or research request must not cancel the longer article download.
  const needsEditionReading = selectedReading === undefined && (
    Boolean(isBriefingDetail && activeStory) || route.kind === 'market-news' ||
    (route.kind === 'market' && !isPreEdition && Boolean(issue?.events.some(story => story.section === 'A3')))
  );
  useEffect(() => {
    if (!issueDate || !readingKey || !needsEditionReading) return;
    const controller = new AbortController();
    const reading = singleId && singleUrl
      ? readStoryReading(issueDate, singleId, singleUrl, controller.signal)
      : readEditionReading(issueDate, controller.signal);
    void reading
      .then((data) => {
        if (controller.signal.aborted) return;
        setReadingByDate((prev) => ({ ...prev, [readingKey]: data }));
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setReadingByDate((prev) => ({ ...prev, [readingKey]: null }));
        }
      });
    return () => controller.abort();
  }, [issueDate, needsEditionReading, readingKey, singleId, singleUrl, readerVersion]);

  // Redirect promoted intraday updates or hourly stories to canonical URL
  useEffect(() => {
    if (redirect) {
      navigate(storyHref(redirect.date, redirect), 'replace', window.history.state);
    } else if (route.kind === 'story' && hourlyStory && editionId) {
      navigate(storyHref(editionId, hourlyStory, true), 'replace', window.history.state);
    }
  }, [editionId, hourlyStory, navigate, redirect, route.kind]);

  // Legacy edition-less #story/<id> resolution across back issues
  useEffect(() => {
    if (!legacyPending || !feedsReady || !route.id || !bundle || !index.length) return;
    const controller = new AbortController();
    const storyId = route.id;
    void (async () => {
      for (const candidate of index) {
        if (candidate.id === editionId) continue;
        const [found, hourly] = await Promise.all([
          readEdition(candidate.id, controller.signal).catch(() => null),
          readUpdates(candidate.id, controller.signal),
        ]);
        if (controller.signal.aborted) return;
        if (!found) continue;
        const morning =
          findStory(found.issue.events, storyId) ?? findStory(found.raw.events, storyId);
        const story = morning ?? findStory(hourly?.events ?? [], storyId);
        if (story) {
          setBundles((previous) => ({ ...previous, [candidate.id]: found }));
          if (hourly) setUpdates((previous) => ({ ...previous, [candidate.id]: hourly }));
          navigate(storyHref(candidate.id, story, !morning), 'replace', window.history.state);
          return;
        }
      }
      setLegacyMissing(storyId);
    })();
    return () => controller.abort();
  }, [bundle, editionId, feedsReady, index, legacyPending, navigate, route.id]);

  const activeContext = {
    routeKind: route.kind, editionId, calendarDate: resolvedCalendarDate, researchIndex,
    readingKey, singleId, singleUrl, selectedReading, needFeatures,
    failed: Boolean(error || (needFeatures && !featuresLoading && !featuresData) ||
      (activeStory && editionBody === 'missing') ||
      (route.kind === 'market' && !activeBrokerSnap && !activeResearchSnap)),
  };
  const activeContextRef = useRef(activeContext);
  activeContextRef.current = activeContext;

  // Only an explicit request should move the reader. A background check can
  // publish a notice while leaving the open paper and its return path intact.
  const syncLatestEdition = useCallback(async (
    { list, latest }: Awaited<ReturnType<typeof readEditionIndex>>,
    openRequest?: AbortSignal,
  ) => {
    const [next, hourly] = await Promise.all([
      readEdition(latest.id, openRequest),
      readUpdates(latest.id, openRequest),
    ]);
    if (openRequest?.aborted) return;
    const known = latestKnown.current;
    if (known && (latest.date < known.date ||
        (latest.date === known.date && latest.cutoff < known.cutoff))) {
      throw new Error('公开目录仍在更新');
    }
    if (next.raw.preview || next.issue.preview || next.raw.cutoff !== latest.cutoff ||
        next.raw.storyCount !== latest.storyCount || next.raw.date !== latest.date) {
      throw new Error('报刊目录与正文尚未同步');
    }
    if (hourly) setUpdates(previous => ({ ...previous, [latest.id]: hourly }));
    setCheckedUpdates(previous => new Set(previous).add(latest.id));
    setBundles(previous => ({ ...previous, [latest.id]: next }));
    setMissingEditions(previous => {
      if (!previous.has(latest.id)) return previous;
      const copy = new Set(previous);
      copy.delete(latest.id);
      return copy;
    });
    latestKnown.current = latest;
    setIndex(list);
    setIndexLoaded(true);
    setError(undefined);
    if (!known || openRequest) {
      setHomeId(latest.id);
      setNewIssue(undefined);
    } else if (latest.id !== known.id) {
      setNewIssue(latest);
    }
  }, []);

  const openLatestEdition = () => {
    restoreRef.current = null;
    const known = latestKnown.current;
    if (known) setHomeId(known.id);
    setNewIssue(undefined);
    navigate(editionHref(), route.kind === 'edition' && !route.edition ? 'replace' : 'push');
    // Recheck just the paper, even if the periodic refresh is busy with other desks.
    const controller = new AbortController();
    latestRequest.current = controller;
    const { signal } = controller;
    void readEditionIndex(signal)
      .then(async snapshot => {
        await syncLatestEdition(snapshot, signal);
        if (!signal.aborted && route.kind === 'edition') {
          showToast(`最新正刊 · ${snapshot.latest.date} ${snapshot.latest.issueNumber}`);
        }
      })
      .catch(() => {
        if (!signal.aborted) showToast('暂时无法核对最新正刊，请稍后重试');
      })
      .finally(() => {
        if (latestRequest.current === controller) latestRequest.current = null;
      });
  };

  // Manual & periodic refresh across Workbench Features, Daily Briefing Index and market.
  const refresh = useCallback(
    async (manual = false) => {
      if (refreshing.current) return;
      refreshing.current = true;
      lastCheck.current = Date.now();
      try {
        const release = manual ? null : await readPublishedRevision();
        if (!activeContextRef.current.failed && sameRecentRelease(lastRelease.current, release, Date.now())) return;
        const {
          routeKind,
          editionId: currentEditionId,
          calendarDate: currentCalendarDate,
          researchIndex: currentResearchIndex,
          readingKey: currentReadingKey, singleId: storyId, singleUrl: storyUrl,
          selectedReading: openReading,
        } = activeContextRef.current;

        let complete = true;
        let featuresAccepted = false;
        const featuresPromise = Promise.all([
          readSelection(undefined, acceptedFeaturesAt.current)
            .then((f) => {
              featuresAccepted = applyFeatures(f);
              if (!featuresAccepted) complete = false;
            })
            .catch(() => { complete = false; })
            .finally(() => setFeaturesLoading(false)),
          readEventIndex()
            .then((idx) => {
              if (idx) setEventIndex(idx);
              else complete = false;
            })
            .catch(() => { complete = false; }),
          readReaderFingerprint()
            .then((fp) => {
              if (fp) applyReaderFingerprint(fp);
              else complete = false;
            })
            .catch(() => { complete = false; }),
        ]);

        const [nextResearchSnap, nextIndexResult] = await Promise.all([
          readResearchIndexSnapshot().catch(() => null),
          readEditionIndex().then(
            (snapshot) => ({ ok: true as const, ...snapshot }),
            (err: Error) => ({ ok: false as const, err }),
          ),
        ]);

        const effectiveResearchDates = nextResearchSnap ?? currentResearchIndex;
        if (nextResearchSnap !== null) {
          setResearchIndex(nextResearchSnap);
        }
        setResearchIndexLoaded(true);

        const latestFromIndex = nextIndexResult.ok ? nextIndexResult.latest : latestKnown.current;
        const targetDates = new Set<string>();
        const addTargetDate = (d?: string) => {
          if (d && /^\d{4}-\d{2}-\d{2}$/.test(d)) targetDates.add(d);
        };
        addTargetDate(latestFromIndex?.date);
        addTargetDate(effectiveResearchDates[0]);
        if (latestFromIndex?.date) {
          for (const d of effectiveResearchDates) {
            if (d >= latestFromIndex.date) addTargetDate(d);
          }
        }
        addTargetDate(currentCalendarDate);

        const refreshDateSidecars = async (date: string) => {
          const [researchSnap, brokerSnap, marketSnap] = await Promise.all([
            readResearchSnapshot(date),
            readBrokerBriefs(date),
            routeKind === 'market' || routeKind === 'market-news'
              ? readEditionMarket(date)
              : Promise.resolve(undefined),
          ]);
          setResearchByDate((previous) => ({ ...previous, [date]: researchSnap ?? previous[date] ?? null }));
          setBrokersByDate((previous) => ({ ...previous, [date]: brokerSnap ?? previous[date] ?? null }));
          if (marketSnap !== undefined) {
            setMarketsByDate((previous) => ({ ...previous, [date]: marketSnap ?? previous[date] ?? null }));
          }
          if (date === currentCalendarDate && currentReadingKey && openReading !== undefined &&
              (manual || openReading === null || !storyId)) {
            const packet = storyId && storyUrl ? await readStoryReading(date,storyId,storyUrl)
              : await readEditionReading(date);
            if (packet) setReadingByDate(prev => ({ ...prev, [currentReadingKey]: packet }));
            else complete = false;
          }
        };

        const sidecarsPromise = Promise.all([...targetDates].map((d) => refreshDateSidecars(d)));
        const marketBoardPromise = readBoard<MarketSnapshot>('market').then((snap) => {
          if (snap) setMarket(snap);
        });

        if (!nextIndexResult.ok) {
          await Promise.all([sidecarsPromise, featuresPromise, marketBoardPromise]);
          throw nextIndexResult.err;
        }

        const { list: nextIndex, latest } = nextIndexResult;
        const known = latestKnown.current;
        await Promise.all([syncLatestEdition(nextIndexResult), sidecarsPromise, featuresPromise, marketBoardPromise]);

        if (currentEditionId && currentEditionId !== latest.id &&
            (nextIndex.some(entry => entry.id === currentEditionId) || !effectiveResearchDates.includes(currentEditionId))) {
          const [currentEd, currentHourly] = await Promise.all([
            readEdition(currentEditionId).catch(() => null),
            readUpdates(currentEditionId),
          ]);
          if (currentHourly) {
            setUpdates((previous) => ({ ...previous, [currentEditionId]: currentHourly }));
          }
          setCheckedUpdates((previous) => new Set(previous).add(currentEditionId));
          if (currentEd) {
            setBundles((previous) => ({ ...previous, [currentEditionId]: currentEd }));
            setMissingEditions((previous) => {
              if (!previous.has(currentEditionId)) return previous;
              const copy = new Set(previous);
              copy.delete(currentEditionId);
              return copy;
            });
          } else {
            setMissingEditions((previous) => new Set(previous).add(currentEditionId));
          }
        }

        lastRelease.current = complete && release && nextResearchSnap !== null
          ? { version: release, time: Date.now() } : undefined;
        if (manual) {
          if (!featuresAccepted) {
            showToast(acceptedFeaturesAt.current
              ? '精选暂未更新，已保留上次内容'
              : '精选暂时无法载入，请重试');
          } else if (!complete || nextResearchSnap === null) {
            showToast('部分内容暂未更新，请稍后重试');
          } else {
            showToast(known && latest.id !== known.id ? '新一期已发布' : '已检查最新精选、日报与出刊后进展');
          }
        }
      } catch {
        if (manual) showToast('检查更新失败，请稍后重试');
      } finally {
        refreshing.current = false;
      }
    },
    [applyFeatures, applyReaderFingerprint, showToast, syncLatestEdition],
  );

  useEffect(() => {
    const checkWhenVisible = () => {
      if (
        document.visibilityState === 'visible' &&
        navigator.onLine &&
        Date.now() - lastCheck.current >= CHECK_INTERVAL
      ) {
        void refresh();
      }
    };
    const timer = window.setInterval(checkWhenVisible, CHECK_INTERVAL);
    document.addEventListener('visibilitychange', checkWhenVisible);
    window.addEventListener('online', checkWhenVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', checkWhenVisible);
      window.removeEventListener('online', checkWhenVisible);
    };
  }, [refresh]);

  // Mark Daily Briefing story read on view
  useEffect(() => {
    if (!activeStory || editionBody !== 'ready') return;
    setReadIds((current) => setStoryMark(READ_STORAGE, current, activeStory, true));
  }, [activeStory?.id, editionBody]);

  // Mark Workbench Feature read on view
  useEffect(() => {
    if (!activeFeature) return;
    setReadFeatureIds((current) => setFeatureMark(READ_FEATURES_STORAGE, current, activeFeature, true));
  }, [activeFeature?.id]);

  const toggleRead = (story: Story) => {
    setReadIds((current) => setStoryMark(READ_STORAGE, current, story, !hasStoryMark(current, story)));
  };

  const toggleSaveStory = (story: Story) => {
    const on = !hasStoryMark(savedIds, story);
    setSavedIds((current) => setStoryMark(SAVED_STORAGE, current, story, on));
    showToast(on ? '已加入收藏' : '已移出收藏');
  };

  const toggleSaveFeature = (event: WorkbenchFeatureEvent) => {
    const on = !hasFeatureMark(savedFeatureIds, event);
    setSavedFeatureIds((current) => setFeatureMark(SAVED_FEATURES_STORAGE, current, event, on));
    showToast(on ? '已加入收藏' : '已移出收藏');
  };

  const toggleSkip = (story: Story) => {
    const on = !hasStoryMark(skippedIds, story);
    setSkippedIds((current) => setStoryMark(SKIPPED_STORAGE, current, story, on));
    showToast(on ? '已标记少看此类' : '已取消少看此类');
  };

  function turnEdition(target: IssueMeta, direction: 'next' | 'prev') {
    const snapshot = sheetRef.current && captureSheetSnapshot(sheetRef.current);
    navigate(editionHref(target.id), 'push');
    if (snapshot) pendingFlipRef.current = { snapshot, direction, targetEdition: target.id };
  }

  const rememberListPosition = (href: string) => {
    const position: ListPosition = {
      routeKind: route.kind, edition: editionId, top: window.scrollY, href,
      fromContents: Boolean(document.activeElement?.closest('#edition-contents')),
    };
    window.history.replaceState({ ...window.history.state, workbenchList: position }, '');
  };

  const pushDetailWithReturn = (href: string) => {
    const fromDetail =
      isBriefingDetail ||
      route.kind === 'feature' ||
      route.kind === 'broker' ||
      route.kind === 'market-news';
    if (!fromDetail && route.kind !== 'event') rememberListPosition(href);
    navigate(href, fromDetail ? 'replace' : 'push', {
      workbenchDetail: fromDetail
        ? Boolean(window.history.state?.workbenchDetail || window.history.state?.workbenchFeature || window.history.state?.morningDetail)
        : true,
    });
    setSearchOpen(false);
  };

  const captureEventAnchor = (href: string): EventAnchorHint | undefined => {
    const clicked = lastEventClickRef.current;
    lastEventClickRef.current = null;
    const main = document.getElementById('main') ?? document;

    let anchorEl: HTMLAnchorElement | null = null;
    if (
      clicked &&
      performance.now() - clicked.ts < 1000 &&
      clicked.element.isConnected &&
      isVisibleMatchingAnchor(clicked.element, href)
    ) {
      anchorEl = clicked.element;
    } else if (
      isVisibleMatchingAnchor(document.activeElement, href) &&
      main.contains(document.activeElement)
    ) {
      anchorEl = document.activeElement;
    } else {
      const candidates = getMatchingAnchors(main, href);
      anchorEl =
        candidates.find((item) => {
          const rect = item.getBoundingClientRect();
          return rect.bottom > 0 && rect.top < window.innerHeight;
        }) ?? candidates[0] ?? null;
    }

    if (!anchorEl) return undefined;
    const rect = anchorEl.getBoundingClientRect();
    if (!Number.isFinite(rect.top)) return undefined;
    const { regionId, root } = getAnchorRegion(anchorEl);
    const regionLinks = getMatchingAnchors(root, href);
    const matchIndex = regionLinks.indexOf(anchorEl);
    return {
      viewportTop: rect.top,
      ...(regionId ? { regionId } : {}),
      ...(matchIndex >= 0 ? { matchIndex } : {}),
    };
  };

  const captureEventViewPosition = (href: string): EventViewPosition | null => {
    if (route.kind !== 'event' || !activeEventId) return null;
    const curState = eventViewState[activeEventId] ?? {
      order: 'desc' as EventOrderValue,
      developmentsExpanded: false,
    };
    const anchor = captureEventAnchor(href);
    return {
      eventId: activeEventId,
      top: window.scrollY,
      href,
      order: curState.order,
      developmentsExpanded: curState.developmentsExpanded,
      ...(anchor ? { anchor } : {}),
    };
  };

  const openEventDetail = (targetEventId: string) => {
    const href = eventHref(targetEventId);
    const eventPos = captureEventViewPosition(href);
    if (eventPos && activeEventId) {
      window.history.replaceState({ ...window.history.state, workbenchEventPosition: eventPos }, '');
      navigate(href, 'push', { workbenchEventEntry: true, fromEventId: activeEventId });
      setSearchOpen(false);
      return;
    }

    const fromDetail =
      isBriefingDetail ||
      route.kind === 'feature' ||
      route.kind === 'broker' ||
      route.kind === 'market-news';
    if (!fromDetail) rememberListPosition(href);
    navigate(href, 'push', {
      workbenchEventEntry: true,
      fromRouteKind: route.kind,
      fromEdition: editionId,
    });
    setSearchOpen(false);
  };

  const openArticleFromEvent = (articleId: string) => {
    const href = featureHref(articleId);
    const eventPos = captureEventViewPosition(href);
    if (eventPos && activeEventId) {
      window.history.replaceState({ ...window.history.state, workbenchEventPosition: eventPos }, '');
      navigate(href, 'push', {
        workbenchFromEvent: { eventId: activeEventId },
        workbenchDetail: true,
      });
      setSearchOpen(false);
      return;
    }
    pushDetailWithReturn(href);
  };

  const openFeaturedEntry = (ev: WorkbenchFeatureEvent) => {
    if (ev.selectedPage) {
      if (ev.hasReaderFile && ev.format === 'event') openEventDetail(ev.id);
      else if (ev.hasReaderFile) pushDetailWithReturn(selectedHref(ev));
      else window.open(selectedHref(ev), '_blank', 'noopener,noreferrer');
      return;
    }
    if (ev.format === 'article' && ev.fullTextStatus === 'complete' && ev.hasReaderFile) {
      pushDetailWithReturn(featuredReadingHref(ev));
      return;
    }
    const mappedEventId = resolveFeatureEventId(eventIndex, ev);
    if (mappedEventId) {
      openEventDetail(mappedEventId);
      return;
    }
    pushDetailWithReturn(featuredReadingHref(ev));
  };

  const openBriefingStoryEntry = (story: Story, id: string, update = false) => {
    const isLatestFormal = Boolean(latestId && id === latestId && !id.startsWith('preview-'));
    if (isLatestFormal && !update && !story.useEditionReader) {
      const mappedEventId = resolveStoryEventId(eventIndex, issue?.date, story, id);
      if (mappedEventId) {
        openEventDetail(mappedEventId);
        return;
      }
    }
    pushDetailWithReturn(storyHref(id, story, update));
  };

  const openFeatureDetail = (featureId: string) => {
    pushDetailWithReturn(featureHref(featureId));
  };

  const openStoryDetail = (story: Story, id: string, update = false) => {
    pushDetailWithReturn(storyHref(id, story, update));
  };

  const openBrokerDetail = (row: ResolvedBrokerRow, edition: string) => {
    pushDetailWithReturn(brokerHref(edition, row.slug));
  };

  const openMarketNews = (edition: string, marketKey: MarketKey, index: number) => {
    pushDetailWithReturn(marketNewsHref(edition, marketKey, index));
  };

  const handleCompanyLinkedArticlesLoaded = useCallback((articles: WorkbenchFeatureEvent[]) => {
    setCompanyLinkedArticles(articles);
  }, []);

  const openCanonicalStory = (date: string, id: string, isUpdate = false) => {
    pushDetailWithReturn(
      (isUpdate ? '#update/' : '#story/') +
        encodeURIComponent(date) +
        '/' +
        encodeURIComponent(id),
    );
  };

  const openRelated = (item: RelatedEvent) => {
    openCanonicalStory(item.date, item.id);
  };

  const backFromEvent = () => {
    if (window.history.state?.workbenchEventEntry) {
      window.history.back();
      return;
    }
    if (activeEventId?.startsWith('briefing-')) {
      navigate(editionHref(lastViewedEditionRef.current), 'replace');
      return;
    }
    navigate(homeHref(), 'replace');
  };

  const backFromFeature = () => {
    if (
      window.history.state?.workbenchFromEvent ||
      window.history.state?.workbenchDetail ||
      window.history.state?.workbenchFeature
    ) {
      window.history.back();
      return;
    }
    navigate(isCompanyLinkedFeatureId(featureId) ? modelsHref() : homeHref(), 'replace');
  };

  const backFromStory = () => {
    if (window.history.state?.workbenchDetail || window.history.state?.morningDetail) {
      window.history.back();
      return;
    }
    if (standaloneUpdate || hourlyStory?.financeSourceDigest) {
      navigate(homeHref(), 'replace');
      return;
    }
    navigate(
      activeStory?.section === 'A3' || isPreEdition
        ? marketHref(editionId)
        : editionHref(editionId),
      'replace',
    );
  };

  const backFromBroker = () => {
    if (window.history.state?.workbenchDetail) {
      window.history.back();
      return;
    }
    navigate(marketHref(editionId), 'replace');
  };

  const backFromMarketNews = () => {
    if (window.history.state?.workbenchDetail) {
      window.history.back();
      return;
    }
    navigate(marketHref(editionId), 'replace');
  };

  const backFromModels = () => {
    if (window.history.state?.workbenchModels) {
      window.history.back();
    } else {
      navigate(homeHref(), 'replace');
    }
  };

  const handleRailSelect = (target: WorkbenchNavKey) => {
    restoreRef.current = null;
    if (target === 'featured') {
      navigate(homeHref(), 'push');
    } else if (target === 'briefing') {
      openLatestEdition();
    } else if (target === 'market') {
      if (route.kind !== 'market' || isMissingEditionArchive) navigate(marketHref(), 'push');
    } else if (target === 'models') {
      if (route.kind !== 'models') {
        navigate(modelsHref(), 'push', { workbenchModels: true });
      }
    } else {
      navigate(savedHref(), 'push');
    }
  };

  const selectEdition = (id: string) => {
    restoreRef.current = null;
    if (id === newIssue?.id) {
      setHomeId(id);
      setNewIssue(undefined);
    }
    navigate(editionHref(id), 'push');
  };

  // Resolve saved stories across editions (for unified Saved view)
  const knownSavedStories = useMemo(() => {
    const found: StoryItem[] = [];
    const seen = new Set<string>();
    const add = (item: StoryItem) => {
      if (!hasStoryMark(savedIds, item.story)) return;
      const key = item.update ? 'update:' + item.story.id : item.story.id;
      if (seen.has(key)) return;
      seen.add(key);
      found.push(item);
    };
    for (const row of index) {
      for (const story of bundles[row.id]?.issue.events ?? []) add({ story, edition: row.id });
      for (const story of updates[row.id]?.events ?? [])
        add({ story, edition: row.id, update: true });
    }
    for (const item of savedHistory) add(item);
    return found;
  }, [bundles, index, savedHistory, savedIds, updates]);

  const savedFeatures = useMemo(() => {
    const recent = allWorkbenchFeatures.filter((ev) => hasFeatureMark(savedFeatureIds, ev));
    const archived = Object.values(archivedFeatures).filter((event): event is WorkbenchFeatureEvent =>
      Boolean(event && hasFeatureMark(savedFeatureIds, event) && !recent.some(({ id }) => event.id === id)),
    );
    return [...recent, ...archived];
  }, [allWorkbenchFeatures, archivedFeatures, savedFeatureIds]);
  const savedHistoricalLinks = [...savedFeatureIds].filter((id) => !findFeatureEvent(savedFeatures, id)).flatMap((id) => {
    const original = aihotFeaturedOriginal(id);
    if (original) return [{ id, label: '在 AIHOT 查看已收藏条目', href: original }];
    if (!historicalFeaturedStoryId(id)) return [];
    const mappedEventId = resolveHistoricalTopicEventId(eventIndex, id);
    if (mappedEventId) {
      return [{ id, label: '查看已收藏的本站专题', href: eventHref(mappedEventId), eventId: mappedEventId }];
    }
    return [{ id, label: '查看已收藏的本站专题', href: featureHref(id) }];
  });

  useEffect(() => {
    if (
      route.kind !== 'saved' ||
      !savedIds.size ||
      !index.length ||
      knownSavedStories.length >= savedIds.size
    ) {
      return;
    }
    const controller = new AbortController();
    const resolved = new Set(
      knownSavedStories.flatMap(({ story }) => [story.id, ...(story.aliases ?? [])]),
    );
    void (async () => {
      const found: StoryItem[] = [];
      for (const entry of index) {
        if ([...savedIds].every((id) => resolved.has(id))) break;
        const [edition, hourly] = await Promise.all([
          bundles[entry.id] ?? readEdition(entry.id, controller.signal).catch(() => null),
          updates[entry.id] ?? readUpdates(entry.id, controller.signal),
        ]);
        if (controller.signal.aborted) return;
        const items = [
          ...(edition?.issue.events ?? []).map((story) => ({ story, edition: entry.id })),
          ...(hourly?.events ?? []).map((story) => ({ story, edition: entry.id, update: true })),
        ];
        for (const item of items) {
          if (!hasStoryMark(savedIds, item.story) || resolved.has(item.story.id)) continue;
          found.push(item);
          for (const id of [item.story.id, ...(item.story.aliases ?? [])]) resolved.add(id);
        }
      }
      if (found.length) setSavedHistory((previous) => [...previous, ...found]);
    })();
    return () => controller.abort();
  }, [bundles, index, knownSavedStories, route.kind, savedIds, updates]);

  // Global keyboard shortcuts (arrows flip lower sheet on Briefing, J/K, S, R, T, /, ?, Escape)
  useEffect(() => {
    const handleKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (
        target?.matches('input, textarea, select, [contenteditable="true"]') ||
        event.metaKey ||
        event.ctrlKey ||
        event.altKey
      ) {
        return;
      }

      if (event.key === '/' && route.kind !== 'home') {
        event.preventDefault();
        setSearchOpen(true);
      } else if (event.key === '?') {
        setShortcutOpen((open) => !open);
      } else if (!searchOpen && event.key === 'Escape') {
        if (isBriefingDetail) backFromStory();
        else if (route.kind === 'event') backFromEvent();
        else if (route.kind === 'feature') backFromFeature();
        else if (route.kind === 'broker') backFromBroker();
        else if (route.kind === 'market-news') backFromMarketNews();
        else if (route.kind === 'models') backFromModels();
      } else if (
        !searchOpen &&
        route.kind === 'edition' &&
        (event.key === 'ArrowLeft' || event.key === 'ArrowRight')
      ) {
        const delta = event.key === 'ArrowLeft' ? -1 : 1;
        const adjacent = delta === 1 ? nextEdition : previousEdition;
        if (adjacent && !target?.closest('a, button, [role=dialog]')) {
          event.preventDefault();
          turnEdition(adjacent, delta === 1 ? 'next' : 'prev');
        }
      } else if (
        !searchOpen &&
        route.kind === 'edition' &&
        /^[jk]$/i.test(event.key)
      ) {
        const links = Array.from(
          document.querySelectorAll<HTMLAnchorElement>(
            'main .turn-sheet .reading-row a[href^="#story/"], main .turn-sheet .reading-row a[href^="#event/"]',
          ),
        ).filter((link) => link.getClientRects().length > 0);
        if (links.length) {
          event.preventDefault();
          const current = links.indexOf(document.activeElement as HTMLAnchorElement);
          const delta = event.key.toLowerCase() === 'j' ? 1 : -1;
          links[Math.max(0, Math.min(links.length - 1, current + delta))].focus();
        }
      } else if (!searchOpen && route.kind === 'event' && activeEvent) {
        if (event.key.toLowerCase() === 's') {
          const matchedFeature = findFeatureEvent(allWorkbenchFeatures, activeEvent.id) ?? {
            id: activeEvent.id,
            title: activeEvent.title,
          };
          toggleSaveFeature(matchedFeature);
        }
        if (event.key.toLowerCase() === 't') {
          (
            document.getElementById('event-developments') ??
            document.getElementById('event-heat')
          )?.scrollIntoView();
        }
      } else if (!searchOpen && route.kind === 'feature' && activeFeature) {
        if (event.key.toLowerCase() === 's') toggleSaveFeature(activeFeature);
        if (event.key.toLowerCase() === 't') {
          (
            document.getElementById('feature-developments') ??
            document.getElementById('feature-evidence')
          )?.scrollIntoView();
        }
      } else if (!searchOpen && (activeStory || target?.closest('.reading-row'))) {
        const id = target?.closest('.reading-row')?.id.replace(/^(story|update)-/, '');
        const story =
          activeStory ??
          issue?.events.find((item) => item.id === id) ??
          issueUpdates?.events.find((item) => item.id === id);
        if (event.key.toLowerCase() === 't' && activeStory) {
          (document.getElementById('story-evidence') ?? document.getElementById('story-timeline'))?.scrollIntoView();
        }
        if (story && event.key.toLowerCase() === 's') toggleSaveStory(story);
        if (story && event.key.toLowerCase() === 'r') toggleRead(story);
      }
    };

    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  });

  const copyShareUrl = async (hash: string) => {
    const url = currentUrl(hash);
    try {
      await navigator.clipboard.writeText(url.href);
      showToast('链接已复制');
    } catch {
      showToast('可从地址栏复制此页链接');
    }
  };

  const getSources = (item: StoryItem) => fallbackSources(item, updates[item.edition] ?? null);
  const totalSavedCount = savedIds.size + savedFeatureIds.size;

  const skipLink = (
    <a
      className="reading-skip"
      href="#main"
      onClick={(event) => {
        event.preventDefault();
        document.getElementById('main')?.focus();
      }}
    >
      跳转到正文
    </a>
  );

  const sharedOverlays = (
    <>
      <FloatingRailNav
        active={activeNavKey}
        savedCount={totalSavedCount}
        currentEditionId={lastViewedEditionRef.current}
        reading={
          isBriefingDetail ||
          route.kind === 'event' ||
          route.kind === 'feature' ||
          route.kind === 'broker' ||
          route.kind === 'market-news'
        }
        onSelect={handleRailSelect}
      />

      <SearchModal
        open={searchOpen}
        events={[...(issue?.events ?? []), ...(issueUpdates?.events ?? [])]}
        features={allWorkbenchFeatures}
        onClose={() => setSearchOpen(false)}
        onSelectFeature={(id) => openFeatureDetail(id)}
        onSelectResult={(_, id) => {
          if (!issue) return;
          const found = findStory(issue.events, id);
          const update = found ? undefined : findStory(issueUpdates?.events ?? [], id);
          if (found) openStoryDetail(found, issue.id);
          if (update) openStoryDetail(update, issue.id, true);
        }}
      />

      {toast && (
        <div className="reading-toast font-ui" role="status">
          {toast}
        </div>
      )}
    </>
  );

  // =========================================================================
  // VIEW 1: Shaken Workbench Home (Default No-Hash Curated Home)
  // =========================================================================
  if (route.kind === 'home') {
    return (
      <>
        {skipLink}
        {sharedOverlays}
        <WorkbenchHome
          selectedIndex={featuresLoading || featuresData?.timelineComplete !== undefined ? null : selectedIndex}
          data={featuresData}
          eventIndex={eventIndex}
          loading={featuresLoading}
          filters={featuredFilters}
          onFilterChange={setFeaturedFilters}
          savedFeatureIds={savedFeatureIds}
          readFeatureIds={readFeatureIds}
          onToggleSaveFeature={toggleSaveFeature}
          onOpenFeature={openFeaturedEntry}
          onOpenBriefing={openLatestEdition}
          onRefresh={() => { void refreshIndex(); void refresh(true); }}
        />
      </>
    );
  }

  // =========================================================================
  // VIEW 1.5: Independent Shareable Event Topic (#event/<eventId>)
  // =========================================================================
  if (route.kind === 'event') {
    const curState = (activeEventId && eventViewState[activeEventId]) || {
      order: 'desc' as EventOrderValue,
      developmentsExpanded: false,
    };
    const saveableEvent = activeEvent
      ? findFeatureEvent(allWorkbenchFeatures, activeEvent.id) ?? {
          id: activeEvent.id,
          title: activeEvent.title,
        }
      : undefined;
    const fallbackOrigin = aihotFeaturedOriginal(activeEventId);
    return (
      <>
        {skipLink}
        {sharedOverlays}
        {activeEvent && saveableEvent ? (
          <div
            style={{ display: 'contents' }}
            onClickCapture={(e) => {
              const anchor = e.target instanceof Element ? e.target.closest('a[href]') : null;
              if (anchor instanceof HTMLAnchorElement) {
                lastEventClickRef.current = {
                  element: anchor,
                  href: anchor.getAttribute('href') ?? '',
                  ts: performance.now(),
                };
              }
            }}
          >
            <EventDetail
            event={activeEvent}
            primaryArticle={activePrimaryArticle}
            primaryArticleStatus={primaryArticleStatus}
            onRetryPrimaryArticle={
              activePrimaryArticleId
                ? () =>
                    setFeatureDetails((prev) => {
                      const next = { ...prev };
                      delete next[activePrimaryArticleId];
                      return next;
                    })
                : undefined
            }
            allEvents={[...allWorkbenchFeatures, ...Object.values(archivedFeatures).filter((event) => event !== null)]}
            eventIndex={eventIndex}
            saved={hasFeatureMark(savedFeatureIds, saveableEvent)}
            order={curState.order}
            developmentsExpanded={curState.developmentsExpanded}
            onOrderChange={(nextOrder) => {
              if (!activeEventId) return;
              setEventViewState((prev) => ({
                ...prev,
                [activeEventId]: {
                  order: nextOrder,
                  developmentsExpanded: prev[activeEventId]?.developmentsExpanded ?? false,
                },
              }));
            }}
            onDevelopmentsExpandedChange={(nextExpanded) => {
              if (!activeEventId) return;
              setEventViewState((prev) => ({
                ...prev,
                [activeEventId]: {
                  order: prev[activeEventId]?.order ?? 'desc',
                  developmentsExpanded: nextExpanded,
                },
              }));
            }}
            onBack={backFromEvent}
            onHome={() => navigate(homeHref(), 'push')}
            onToggleSave={() => toggleSaveFeature(saveableEvent)}
            onCopyLink={() => void copyShareUrl(eventHref(activeEvent.id))}
            onOpenArticle={openArticleFromEvent}
            onOpenEvent={openEventDetail}
          />
          </div>
        ) : (
          <div className="wb-shell">
            <main id="main" className="reading-status" tabIndex={-1}>
              <h1 id="event-detail-heading" tabIndex={-1}>
                {eventDetailPending
                  ? '正在载入事件专题…'
                  : eventDetailFailed
                    ? '暂时无法载入该事件专题'
                    : '未找到该事件专题'}
              </h1>
              {!eventDetailPending && (
                <div className="flex flex-wrap justify-center gap-3">
                  {activeEventId && (
                    <button
                      type="button"
                      onClick={() =>
                        setEventDetails((prev) => {
                          const next = { ...prev };
                          delete next[activeEventId];
                          return next;
                        })
                      }
                    >
                      <RotateCw size={16} />
                      重试载入
                    </button>
                  )}
                  <button type="button" onClick={backFromEvent}>
                    {activeEventId?.startsWith('briefing-') ? '返回日报' : '返回精选'}
                  </button>
                  {fallbackOrigin && (
                    <a href={fallbackOrigin} target="_blank" rel="noopener noreferrer">
                      查看原来源
                    </a>
                  )}
                </div>
              )}
            </main>
          </div>
        )}
      </>
    );
  }

  // =========================================================================
  // VIEW 2: Independent Shareable Featured Detail (#feature/<id>)
  // =========================================================================
  if (route.kind === 'feature') {
    const featureBackLabel = window.history.state?.workbenchFromEvent ? '返回事件专题' : '返回';
    return (
      <>
        {skipLink}
        {sharedOverlays}
        {activeFeature ? (
          <FeatureDetail
            event={activeFeature}
            allEvents={[...allWorkbenchFeatures, ...Object.values(archivedFeatures).filter((event) => event !== null)]}
            eventIndex={eventIndex}
            saved={hasFeatureMark(savedFeatureIds, activeFeature)}
            backLabel={featureBackLabel}
            onBack={backFromFeature}
            onHome={() => navigate(homeHref(), 'push')}
            onToggleSave={() => toggleSaveFeature(activeFeature)}
            onCopyLink={() => void copyShareUrl(featureHref(activeFeature.id))}
            onOpenFeature={(id) => openFeatureDetail(id)}
            onOpenEvent={openEventDetail}
            onOpenCanonicalStory={openCanonicalStory}
          />
        ) : (
          <div className="wb-shell">
            <main id="main" className="reading-status" tabIndex={-1}>
              <h1>
                {featuresLoading || historicalFeaturePending || companyLinkedPending || featureDetailPending
                  ? '正在载入精选…'
                  : featureDetailFailed
                    ? '暂时无法载入完整正文'
                    : '未找到该条精选'}
              </h1>
              {!featuresLoading &&
                !historicalFeaturePending &&
                !companyLinkedPending &&
                !featureDetailPending && (
                  <div className="flex flex-wrap justify-center gap-3">
                    {featureDetailFailed && featureId && (
                      <button
                        type="button"
                        onClick={() =>
                          setFeatureDetails((prev) => {
                            const next = { ...prev };
                            delete next[featureId];
                            return next;
                          })
                        }
                      >
                        <RotateCw size={16} />
                        重试载入
                      </button>
                    )}
                    <button type="button" onClick={backFromFeature}>
                      {featureBackLabel === '返回事件专题' ? '返回事件专题' : '返回精选'}
                    </button>
                    {(cardFeature?.originalUrl || cardFeature?.sourceUrl || aihotFeaturedOriginal(route.id)) && (
                      <a
                        href={cardFeature?.originalUrl || cardFeature?.sourceUrl || aihotFeaturedOriginal(route.id)}
                        target="_blank"
                        rel="noopener noreferrer"
                      >
                        前往原站阅读
                      </a>
                    )}
                  </div>
                )}
            </main>
          </div>
        )}
      </>
    );
  }

  // =========================================================================
  // Model rankings and company updates (#models)
  // =========================================================================
  if (route.kind === 'models') {
    return (
      <>
        {skipLink}
        {sharedOverlays}
        <ModelsPage
          features={allWorkbenchFeatures}
          onOpenFeature={(ev) => pushDetailWithReturn(featuredReadingHref(ev))}
          onBack={backFromModels}
        />
      </>
    );
  }

  // Unified saved collection (#saved)
  if (route.kind === 'saved') {
    return (
      <>
        {skipLink}
        {sharedOverlays}
        <SavedCollectionView
          savedFeatures={savedFeatures}
          archivedLinks={savedHistoricalLinks}
          savedStories={knownSavedStories}
          pendingStoryCount={Math.max(0, savedIds.size - knownSavedStories.length)}
          readIds={readIds}
          skippedIds={skippedIds}
          eventIndex={eventIndex}
          getSources={getSources}
          onOpenFeature={(ev) => openFeatureDetail(ev.id)}
          onOpenEvent={openEventDetail}
          onOpenStory={openStoryDetail}
          onGoHome={() => navigate(homeHref(), 'push')}
          onGoBriefing={openLatestEdition}
        />
      </>
    );
  }

  // =========================================================================
  // =========================================================================
  // VIEW 3: Market & Broker Morning Archives (#market, #broker)
  // =========================================================================
  const screenError = error && (!error.edition || error.edition === editionId);

  if (route.kind === 'market') {
    if (!issue) {
      return (
        <>
          {skipLink}
          {sharedOverlays}
          <div className="wb-shell">
            <main
              id="main"
              className="reading-status"
              role={isMissingEditionArchive || (screenError && !editionId) ? undefined : 'status'}
              tabIndex={-1}
            >
              {isMissingEditionArchive ? (
                <>
                  <h1 id="market-edition-heading" tabIndex={-1}>
                    {editionId ? `未找到 ${editionId} 的股市档案` : '未找到该期股市档案'}
                  </h1>
                  <p>该日期暂无已发布的晨间简报、收盘行情、机构观点或券商晨会记录。</p>
                  <div className="flex flex-wrap justify-center gap-3">
                    <button type="button" onClick={() => void refresh(true)}>
                      <RotateCw size={16} />
                      刷新重试
                    </button>
                    {latestMarketId && latestMarketId !== editionId && (
                      <a
                        href={marketHref()}
                        onClick={(e) => {
                          e.preventDefault();
                          navigate(marketHref(), 'replace');
                        }}
                      >
                        返回最新股市
                      </a>
                    )}
                  </div>
                </>
              ) : screenError && !editionId ? (
                <>
                  <h1 id="market-edition-heading" tabIndex={-1}>
                    股市档案暂不可用
                  </h1>
                  <p>{error.text}</p>
                  <button type="button" onClick={() => void refresh(true)}>
                    <RotateCw size={16} />
                    刷新重试
                  </button>
                </>
              ) : (
                <>
                  <h1 id="market-edition-heading" tabIndex={-1}>
                    股市
                  </h1>
                  <p>正在载入股市档案…</p>
                </>
              )}
            </main>
          </div>
        </>
      );
    }

    const generated = new Date(market?.generatedAt || '');
    const previousDay = shanghaiDate(new Date(Date.parse(`${issue.date}T00:00:00+08:00`) - 86_400_000));
    const currentSnapshot = !isPreEdition && market && issue.id === latestId &&
      !Number.isNaN(generated.valueOf()) && shanghaiDate(generated) === issue.date && market.asOfDate === previousDay
      ? market : null;
    const issueMarket = marketsByDate[issue.date] ?? currentSnapshot;
    return (
      <>
        {skipLink}
        {sharedOverlays}
        <MarketEdition
          issue={issue}
          issueUpdates={issueUpdates}
          market={issueMarket}
          marketLoading={!issueMarket && !(issue.date in marketsByDate)}
          researchLoading={!(issue.date in researchByDate)}
          brokerLoading={!(issue.date in brokersByDate)}
          brokerData={brokersByDate[issue.date] ?? null}
          researchSnapshot={researchByDate[issue.date] ?? null}
          readingData={readingByDate[issue.date] ?? null}
          isPreEdition={isPreEdition}
          previousEdition={previousMarketEdition}
          nextEdition={nextMarketEdition}
          onOpenStory={openStoryDetail}
          onOpenBroker={openBrokerDetail}
          onOpenMarketNews={openMarketNews}
          onSelectEdition={(id) => navigate(marketHref(id), 'push')}
          onRefresh={() => void refresh(true)}
        />
      </>
    );
  }

  if (route.kind === 'market-news') {
    const targetEdition = editionId ?? route.edition ?? '';
    const targetDate = resolvedCalendarDate ?? targetEdition;
    const marketKey = route.marketKey === 'us' ? undefined : route.marketKey;
    const newsIdx = route.newsIndex;
    const marketChecked = !targetDate || targetDate in marketsByDate;
    const readingChecked = !targetDate || targetDate in readingByDate;
    const closeSnap =
      (targetDate ? marketsByDate[targetDate] : null) ??
      (market && targetDate && (market.editionDate === targetDate)
        ? market
        : null);
    const matchedTab = marketKey ? closeSnap?.markets.find((m) => m.key === marketKey) : undefined;
    const matchedItem =
      typeof newsIdx === 'number' && matchedTab ? matchedTab.news?.[newsIdx] : undefined;
    const closeReadingKey =
      marketKey && typeof newsIdx === 'number' ? `market-close-${marketKey}-${newsIdx}` : '';
    const closeReadingArticle = closeReadingKey
      ? activeReadingSnap?.articles?.[closeReadingKey]
      : undefined;

    const marketMetaMap: Record<Exclude<MarketKey, 'us'>, { label: string; english: string }> = {
      cn: { label: 'A股', english: 'A-SHARES' },
      hk: { label: '港股', english: 'HONG KONG' },
    };
    const effectiveTab =
      matchedTab ??
      (marketKey && closeReadingArticle
        ? {
            key: marketKey,
            label: marketMetaMap[marketKey].label,
            english: marketMetaMap[marketKey].english,
            status: 'open' as const,
            tradingDate: targetDate,
            sessionNote: '',
            indices: [],
            sectors: [],
            news: [],
            sourceNote: closeReadingArticle.byline ?? '',
          }
        : undefined);
    const effectiveItem =
      matchedItem ??
      (closeReadingArticle
        ? {
            tag: closeReadingArticle.readingKind || '收盘要闻',
            title:
              closeReadingArticle.guideSources?.[0]?.locator ||
              `${effectiveTab?.label ?? ''}收盘要闻`,
            summary:
              (Array.isArray(closeReadingArticle.guide)
                ? closeReadingArticle.guide.join('\n')
                : closeReadingArticle.guide) ||
              closeReadingArticle.summary ||
              '',
            sourceLabel:
              closeReadingArticle.sourceName || closeReadingArticle.guideSources?.[0]?.name || '',
            sourceUrl:
              closeReadingArticle.sourceUrl || closeReadingArticle.guideSources?.[0]?.url || '',
          }
        : undefined);

    return (
      <>
        {skipLink}
        {sharedOverlays}
        {effectiveTab && effectiveItem && marketKey && typeof newsIdx === 'number' ? (
          <MarketNewsDetail
            editionId={targetEdition}
            editionDate={targetDate}
            marketTab={effectiveTab}
            item={effectiveItem}
            readingArticle={closeReadingArticle}
            onBack={backFromMarketNews}
            onGoMarket={(id) => navigate(marketHref(id), 'push')}
            onCopyLink={() => void copyShareUrl(marketNewsHref(targetEdition, marketKey, newsIdx))}
          />
        ) : (
          <div className="wb-shell">
            <main id="main" className="reading-status" tabIndex={-1}>
              <h1 id="market-news-detail-heading" tabIndex={-1}>
                {!marketChecked || !readingChecked ? '正在载入收盘要闻…' : '未找到该条收盘要闻'}
              </h1>
              {marketChecked && readingChecked && (
                <div className="flex flex-wrap justify-center gap-3">
                  <button type="button" onClick={backFromMarketNews}>
                    返回股市
                  </button>
                </div>
              )}
            </main>
          </div>
        )}
      </>
    );
  }

  if (route.kind === 'broker') {
    if (!issue) {
      const missingBrokerArchive = isMissingEditionArchive || Boolean(screenError && !editionId);
      return (
        <>
          {skipLink}
          {sharedOverlays}
          <div className="wb-shell">
            <main
              id="main"
              className="reading-status"
              role={missingBrokerArchive ? undefined : 'status'}
              tabIndex={-1}
            >
              <h1 id="broker-detail-heading" tabIndex={-1}>
                {missingBrokerArchive
                  ? editionId
                    ? `未找到 ${editionId} 的券商晨会档案`
                    : '未找到该期券商晨会档案'
                  : '正在载入券商晨会…'}
              </h1>
              {missingBrokerArchive && (
                <div className="flex flex-wrap justify-center gap-3">
                  <button type="button" onClick={() => void refresh(true)}>
                    <RotateCw size={16} />
                    刷新重试
                  </button>
                  <button type="button" onClick={() => navigate(marketHref(), 'replace')}>
                    返回股市
                  </button>
                </div>
              )}
            </main>
          </div>
        </>
      );
    }

    const brokerLoading = !(issue.date in brokersByDate);
    const { rows: brokerRows } = resolveBrokerLedger(
      issue.date,
      issue.events,
      brokersByDate[issue.date] ?? null,
    );
    const activeBroker = findBrokerRow(brokerRows, route.id);
    const linkedBrokerStory = activeBroker?.storyId
      ? findStory(issue.events, activeBroker.storyId) ??
        findStory(activeResearchSnap?.events ?? [], activeBroker.storyId)
      : undefined;
    return (
      <>
        {skipLink}
        {sharedOverlays}
        {activeBroker && (!brokerLoading || activeBroker.status === 'verified') ? (
          <BrokerDetail
            issue={issue}
            row={activeBroker}
            linkedStory={linkedBrokerStory}
            onBack={backFromBroker}
            onGoMarket={(id) => navigate(marketHref(id), 'push')}
            onOpenStory={openStoryDetail}
            onCopyLink={() => void copyShareUrl(brokerHref(issue.id, activeBroker.slug))}
          />
        ) : (
          <div className="wb-shell">
            <main id="main" className="reading-status" tabIndex={-1}>
              <h1>{brokerLoading ? '正在载入券商晨会…' : '未找到该期券商晨会档案'}</h1>
              {!brokerLoading && (
                <button type="button" onClick={backFromBroker}>
                  返回股市
                </button>
              )}
            </main>
          </div>
        )}
      </>
    );
  }

  // =========================================================================
  // VIEW 4: Daily Briefing Area (Classic Warm-Paper Broadsheet「晨间简报」)
  // =========================================================================
  const isBriefingMissing = Boolean(
    !issue &&
      (screenError ||
        (route.kind === 'edition' && editionId && missingEditions.has(editionId)) ||
        (isBriefingDetail && isMissingEditionArchive && feedsReady && !activeStory && !legacyPending)),
  );
  if (isBriefingMissing && !issue) {
    return (
      <>
        {skipLink}
        {sharedOverlays}
        <div className="paper-sheet mx-auto min-h-screen w-full max-w-[1260px]">
          <main id="main" className="reading-status" tabIndex={-1}>
            <h1>
              {isBriefingDetail
                ? '未找到这条报道'
                : isPreEdition && editionId
                  ? `${editionId} 晨间简报尚未出刊`
                  : '晨间简报暂不可用'}
            </h1>
            <p>
              {isBriefingDetail
                ? editionId
                  ? `未找到 ${editionId} 对应的报刊或机构研究档案。`
                  : '该报道所属刊期暂不可用。'
                : isPreEdition
                  ? '当日晨间简报尚未发布，当天已核实的行情和券商晨会可在股市页查阅。'
                  : error?.text ?? '本期正文暂时无法读取'}
            </p>
            <div className="flex flex-wrap justify-center gap-3">
              <button type="button" onClick={() => void refresh(true)}>
                <RotateCw size={16} />
                刷新重试
              </button>
              {isPreEdition && editionId && (
                <a
                  href={marketHref(editionId)}
                  onClick={(e) => {
                    e.preventDefault();
                    navigate(marketHref(editionId), 'push');
                  }}
                >
                  查看当日股市快照
                </a>
              )}
              {route.edition && (
                <a
                  href={editionHref()}
                  onClick={(e) => {
                    e.preventDefault();
                    openLatestEdition();
                  }}
                >
                  返回最新一期
                </a>
              )}
            </div>
          </main>
        </div>
      </>
    );
  }

  if (!issue) {
    return (
      <>
        {skipLink}
        {sharedOverlays}
        <div className="paper-sheet mx-auto min-h-screen w-full max-w-[1260px]">
          <main id="main" className="reading-status" role="status" tabIndex={-1}>
            <h1>晨间简报</h1>
            <p>{isBriefingDetail ? '正在载入报道…' : '正在载入报刊…'}</p>
          </main>
        </div>
      </>
    );
  }

  const selectedItem = activeStory
    ? { story: activeStory, edition: issue.id, update: !!hourlyStory }
    : null;
  const linkToMorning = selectedItem?.update
    ? issue.events.find((story) => sameEvent(story, selectedItem.story))
    : null;
  const related = [
    ...(linkToMorning
      ? [{ id: linkToMorning.id, title: linkToMorning.title, date: issue.id }]
      : []),
    ...(activeStory?.relatedEvents ?? []),
  ].filter(
    (value, i, entries) =>
      entries.findIndex((entry) => entry.id === value.id && entry.date === value.date) === i,
  );
  const progress: StoryItem[] =
    selectedItem && !selectedItem.update
      ? (issueUpdates?.events ?? [])
          .filter((story) => sameEvent(story, selectedItem.story))
          .map((story) => ({ story, edition: issue.id, update: true }))
      : [];
  const currentBrokers = brokersByDate[issue.date] ?? null;
  const currentReading = selectedReading ?? null;
  const activeReadingArticle = findReadingArticle(currentReading, activeStory);
  const { excludedStoryIds: currentBrokerExcluded } = resolveBrokerLedger(
    issue.date,
    issue.events,
    currentBrokers,
  );
  const lineup = editionLineup(issue, currentBrokerExcluded);
  const readCount = lineup.all.filter((story) => hasStoryMark(readIds, story)).length;
  const isLatestFormalEdition = Boolean(latestId && issue.id === latestId && !issue.preview);
  const editionLinks = {
    eventIndex: isLatestFormalEdition ? eventIndex : null,
    onOpenStory: isLatestFormalEdition ? openBriefingStoryEntry : openStoryDetail,
  };

  return (
    <>
      {skipLink}
      {sharedOverlays}

      <div className="paper-sheet mx-auto min-h-screen w-full max-w-[1260px]">
        <BriefingMasthead
          issue={issue}
          issues={index}
          activeView={route.kind === 'archive' ? 'archive' : 'paper'}
          readCount={readCount}
          stories={lineup.all}
          {...editionLinks}
          contentsOpen={contentsEdition === issue.id}
          onContentsChange={(open) => setContentsEdition(open ? issue.id : undefined)}
          compact={isBriefingDetail}
          financeReader={Boolean(standaloneUpdate || hourlyStory?.financeSourceDigest)}
          savedCount={totalSavedCount}
          onSelectIssue={selectEdition}
          onOpenArchive={() => navigate(archiveHref(), 'push')}
          onOpenSaved={() => navigate(savedHref(), 'push')}
          onBackToPaper={() => {
            if (standaloneUpdate || hourlyStory?.financeSourceDigest) {
              navigate(homeHref(), 'push');
              return;
            }
            if (isPreEdition) {
              navigate(marketHref(issue.id), 'push');
              return;
            }
            if (route.kind !== 'edition') {
              navigate(editionHref(issue.id), 'push');
            }
          }}
          onOpenSearch={() => setSearchOpen(true)}
          onOpenLatest={openLatestEdition}
        />

        {newIssue && newIssue.id !== issue.id && (
          <div className="reading-new-edition px-4 sm:px-8 lg:px-11" role="status">
            <span>
              {newIssue.date} {newIssue.issueNumber} 已发布
            </span>
            <button type="button" onClick={() => selectEdition(newIssue.id)}>
              阅读新一期 <ArrowUpRight size={16} />
            </button>
          </div>
        )}

        <main id="main" tabIndex={-1} className="min-w-0">
          {isBriefingDetail ? (
            selectedItem && editionBody !== 'ready' ? (
              <section className="reading-status reading-recovery" role="status" aria-busy={editionBody === 'loading'}>
                <h1><ArticleTitle title={selectedItem.story.title} /></h1>
                {editionBody === 'loading' ? (
                  <p>正在载入全文和配图…</p>
                ) : (
                  <>
                    <p>这篇报道的正文暂时无法加载。</p>
                    <button type="button" className="reading-retry" onClick={() => setReadingByDate((prev) => {
                      const next = { ...prev };
                      delete next[readingKey ?? issue.date];
                      return next;
                    })}><RotateCw size={16} aria-hidden="true" />重新载入全文</button>
                    {safeLink(selectedItem.story.authority?.url) && (
                      <a href={safeLink(selectedItem.story.authority?.url)} target="_blank" rel="noreferrer">查看来源原文</a>
                    )}
                  </>
                )}
                <button type="button" onClick={backFromStory}>返回日报</button>
              </section>
            ) : selectedItem ? (
              <StoryDetail
                item={selectedItem}
                rawStory={findStory(bundle?.raw.events ?? [], selectedItem.story.id)}
                sources={getSources(selectedItem)}
                readingArticle={activeReadingArticle}
                allFeatures={allWorkbenchFeatures}
                onOpenFeature={openFeatureDetail}
                read={hasStoryMark(readIds, selectedItem.story)}
                saved={hasStoryMark(savedIds, selectedItem.story)}
                skipped={hasStoryMark(skippedIds, selectedItem.story)}
                related={related}
                progress={progress}
                onBack={backFromStory}
                onSave={() => toggleSaveStory(selectedItem.story)}
                onRead={() => toggleRead(selectedItem.story)}
                onSkip={() => toggleSkip(selectedItem.story)}
                onCopy={() =>
                  void copyShareUrl(storyHref(issue.id, selectedItem.story, !!hourlyStory))
                }
                onRelated={openRelated}
                onOpen={openStoryDetail}
              />
            ) : (
              <section className="reading-status">
                <h1>{readyDetail ? '未找到这条报道' : '正在载入报道…'}</h1>
                {readyDetail && (
                  <button type="button" onClick={backFromStory}>
                    {isPreEdition ? '返回股市' : '返回日报'}
                  </button>
                )}
              </section>
            )
          ) : route.kind === 'archive' ? (
            <div className="px-4 py-7 sm:px-8 lg:px-11">
              <ArchiveView
                issues={index}
                currentIssueId={issue.id}
                onSelectIssue={selectEdition}
                onBackToPaper={() => navigate(editionHref(issue.id), 'push')}
              />
            </div>
          ) : (
            <DailyBriefingPaper
              issue={issue}
              {...editionLinks}
              previousEdition={previousEdition}
              nextEdition={nextEdition}
              sheetRef={sheetRef}
              lineup={lineup}
              readIds={readIds}
              skippedIds={skippedIds}
              getSources={getSources}
              onTurnEdition={turnEdition}
            />
          )}
        </main>

        <footer className="reading-footer px-4 sm:px-8 lg:px-11">
          <span>{editionCoverage(issue)}</span>
          <button
            type="button"
            onClick={() => setShortcutOpen((open) => !open)}
            aria-expanded={shortcutOpen}
          >
            键盘快捷键
          </button>
          {shortcutOpen && (
            <p className="reading-shortcuts">
              ← / → 翻阅刊期 · J / K 选择报道 · S 收藏 · R 已读 · T 查看进展 · / 检索 · ESC 返回
            </p>
          )}
        </footer>
      </div>
    </>
  );
}
