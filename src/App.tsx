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
  WorkbenchFeatureEvent,
  WorkbenchFeaturesData,
} from './types/news';
import { readModelCompanies } from './utils/aihotModels';
import { selectDailyFrontPageStories } from './utils/edition';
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
  isCompanyLinkedFeatureId,
  isValidFeatureId,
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
  readFeatureDetail,
  readHistoricalFeature,
  readResearchIndexSnapshot,
  readResearchSnapshot,
  readRoute,
  readUpdates,
  readWorkbenchFeatures,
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
import { FeatureDetail } from './components/FeatureDetail';
import { FloatingRailNav, type WorkbenchNavKey } from './components/FloatingRailNav';
import {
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
  top: number;
  href: string;
}

interface PendingFlip {
  snapshot: BookFlipSnapshot;
  direction: 'next' | 'prev';
  targetEdition: string;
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

  // Workbench Featured state
  const [featuresData, setFeaturesData] = useState<WorkbenchFeaturesData | null>(null);
  const [featuresLoading, setFeaturesLoading] = useState(true);
  const [archivedFeatures, setArchivedFeatures] = useState<Record<string, WorkbenchFeatureEvent | null>>({});
  const [featureDetails, setFeatureDetails] = useState<
    Record<string, { status: 'loading' | 'ready' | 'error'; data?: WorkbenchFeatureEvent }>
  >({});
  const [featureDetailRetry, setFeatureDetailRetry] = useState(0);
  const featureDetailsRef = useRef(featureDetails);
  featureDetailsRef.current = featureDetails;
  const [companyLinkedArticles, setCompanyLinkedArticles] = useState<WorkbenchFeatureEvent[] | null>(null);
  const [companyLinkedFailedVisit, setCompanyLinkedFailedVisit] = useState<string | null>(null);

  // Daily Briefing & 9:00 Research Snapshot state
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
  const [searchSelectTick, setSearchSelectTick] = useState(0);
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
  const previousPageRef = useRef('');
  const sheetRef = useRef<HTMLDivElement | null>(null);
  const pendingFlipRef = useRef<PendingFlip | null>(null);
  const toastTimeout = useRef<number | null>(null);
  const latestKnown = useRef<IssueMeta | null>(null);
  const refreshing = useRef(false);
  const lastCheck = useRef(Date.now());
  const lastViewedEditionRef = useRef<string | undefined>(undefined);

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
        return !bothCheckedAndEmpty;
      }),
    [brokersByDate, researchByDate, researchIndex],
  );

  const preliminaryMarketEntries = useMemo(
    () => buildMarketEditionEntries(index, verifiedResearchIndex),
    [index, verifiedResearchIndex],
  );
  const latestMarketId = preliminaryMarketEntries[0]?.id ?? homeId;

  const editionId =
    route.edition ??
    (route.kind === 'market'
      ? latestMarketId
      : route.kind === 'archive'
        ? lastViewedEditionRef.current
        : undefined) ??
    homeId;
  useEffect(() => {
    if (route.edition && index.some((item) => item.id === route.edition)) {
      lastViewedEditionRef.current = route.edition;
    }
  }, [index, route.edition]);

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
  const isPreEdition = canUsePreEditionSnapshot({
    editionId,
    hasBundle: Boolean(bundle),
    isKnownEdition,
    researchIndex: verifiedResearchIndex,
    researchSnapshot: rawResearchEntry,
    brokerSnapshot: rawBrokerEntry,
  });
  const issue =
    bundle?.issue ??
    (isPreEdition && isResearchOnlyRoute && editionId
      ? createResearchOnlyIssue(editionId)
      : undefined);

  const isCalendarEditionId = Boolean(editionId && /^\d{4}-\d{2}-\d{2}$/.test(editionId));
  const sidecarsChecked = Boolean(
    !isCalendarEditionId ||
      (researchIndexLoaded &&
        editionId &&
        editionId in researchByDate &&
        editionId in brokersByDate),
  );
  const isMissingEditionArchive = Boolean(
    editionId &&
      indexLoaded &&
      !bundle &&
      missingEditions.has(editionId) &&
      !isPreEdition &&
      (!isResearchOnlyRoute || sidecarsChecked),
  );

  const activeContextRef = useRef({
    routeKind: route.kind,
    editionId,
    calendarDate: resolvedCalendarDate,
    researchIndex,
  });
  activeContextRef.current = {
    routeKind: route.kind,
    editionId,
    calendarDate: resolvedCalendarDate,
    researchIndex,
  };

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
  const issueUpdates = editionId ? updates[editionId] ?? null : null;
  const today = shanghaiDate();
  const latestId =
    index.find((item) => !item.preview && !item.id.startsWith('preview-'))?.id ?? index[0]?.id;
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
  const feedsReady = editionId ? checkedUpdates.has(editionId) : false;
  const researchReady = resolvedCalendarDate ? resolvedCalendarDate in researchByDate : true;
  const legacyPending =
    route.kind === 'story' &&
    !route.edition &&
    route.id &&
    !activeStory &&
    legacyMissing !== route.id;
  const readyDetail =
    !!activeStory ||
    ((!!bundle || isPreEdition || isMissingEditionArchive) &&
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
  const companyLinkedVisitKey =
    route.kind === 'saved'
      ? 'saved'
      : route.kind === 'feature' && featureId
        ? `feature:${featureId}`
        : null;
  const companyLinkedFailed =
    companyLinkedFailedVisit !== null && companyLinkedFailedVisit === companyLinkedVisitKey;
  const hasSavedCompanyFeature = useMemo(
    () => [...savedFeatureIds].some((id) => isCompanyLinkedFeatureId(id)),
    [savedFeatureIds],
  );
  const companyLinkedPending = Boolean(
    featureId &&
      !recentFeature &&
      isCompanyLinkedFeatureId(featureId) &&
      companyLinkedArticles === null &&
      !companyLinkedFailed,
  );
  const companyLinkedSavedPending = Boolean(
    route.kind === 'saved' &&
      hasSavedCompanyFeature &&
      companyLinkedArticles === null &&
      !companyLinkedFailed,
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

  useEffect(() => {
    if (route.kind !== 'feature' || !featureId || !needsReaderFile) return;
    const currentStatus = featureDetailsRef.current[featureId]?.status;
    if (currentStatus === 'ready' || currentStatus === 'error') return;
    const controller = new AbortController();
    const requestedId = featureId;
    setFeatureDetails((prev) =>
      prev[requestedId]?.status === 'ready' || prev[requestedId]?.status === 'loading'
        ? prev
        : { ...prev, [requestedId]: { status: 'loading' } },
    );
    void readFeatureDetail(requestedId, controller.signal)
      .then((detail) => {
        if (controller.signal.aborted) return;
        setFeatureDetails((prev) => ({
          ...prev,
          [requestedId]: detail ? { status: 'ready', data: detail } : { status: 'error' },
        }));
      })
      .catch(() => {
        if (controller.signal.aborted) return;
        setFeatureDetails((prev) => ({ ...prev, [requestedId]: { status: 'error' } }));
      });
    return () => controller.abort();
  }, [featureDetailRetry, featureId, needsReaderFile, route.kind]);

  useEffect(() => {
    if (companyLinkedFailedVisit !== null && companyLinkedFailedVisit !== companyLinkedVisitKey) {
      setCompanyLinkedFailedVisit(null);
    }
  }, [companyLinkedFailedVisit, companyLinkedVisitKey]);

  useEffect(() => {
    if (!companyLinkedPending && !companyLinkedSavedPending) return;
    const controller = new AbortController();
    const visitKey = companyLinkedVisitKey;
    void readModelCompanies(controller.signal)
      .then((data) => {
        if (controller.signal.aborted) return;
        if (data) {
          setCompanyLinkedArticles(data.linkedArticles ?? []);
          setCompanyLinkedFailedVisit(null);
        } else {
          setCompanyLinkedFailedVisit(visitKey);
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setCompanyLinkedFailedVisit(visitKey);
        }
      });
    return () => controller.abort();
  }, [companyLinkedPending, companyLinkedSavedPending, companyLinkedVisitKey]);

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
    } else if (route.kind === 'feature') {
      const featureTitle = activeFeature?.title ?? cardFeature?.title;
      document.title = featureTitle
        ? `${featureTitle} · Shaken Workbench`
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
  }, [activeFeature, activeStory, cardFeature, isBriefingDetail, issue, route.kind]);

  const navigate = useCallback(
    (href: string, method: 'push' | 'replace', state: object | null = null) => {
      cancelActiveBookFlip();
      pendingFlipRef.current = null;
      const url = currentUrl(href);
      if (method === 'replace') window.history.replaceState(state, '', url);
      else window.history.pushState(state, '', url);
      setRoute(readRoute());
    },
    [],
  );

  // History & hash synchronization with exact list-position restoration
  useEffect(() => {
    const oldMode = window.history.scrollRestoration;
    window.history.scrollRestoration = 'manual';
    const onNavigation = () => {
      cancelActiveBookFlip();
      pendingFlipRef.current = null;
      const next = readRoute();
      const isListRoute =
        next.kind === 'home' || next.kind === 'edition' || next.kind === 'saved' || next.kind === 'market';
      const position = isListRoute
        ? (window.history.state?.workbenchList as ListPosition | undefined)
        : undefined;
      restoreRef.current = position ?? null;
      setRoute(next);
    };
    window.addEventListener('popstate', onNavigation);
    window.addEventListener('hashchange', onNavigation);
    return () => {
      window.history.scrollRestoration = oldMode;
      window.removeEventListener('popstate', onNavigation);
      window.removeEventListener('hashchange', onNavigation);
    };
  }, []);

  useLayoutEffect(() => {
    if (route.kind === 'edition' && !bundle && !isMissingEditionArchive) return;
    if ((route.kind === 'market' || route.kind === 'broker') && !issue && !isMissingEditionArchive) return;
    if (route.kind === 'broker' && issue?.date && !(issue.date in brokersByDate)) return;
    if (isBriefingDetail && !readyDetail) return;
    if (route.kind === 'home' && featuresLoading) return;
    if (
      route.kind === 'feature' &&
      (featuresLoading || historicalFeaturePending || companyLinkedPending || featureDetailPending) &&
      !activeFeature
    ) {
      const pendingHeading = document.getElementById('feature-detail-heading');
      if (pendingHeading && !document.getElementById('main')?.contains(document.activeElement)) {
        pendingHeading.focus({ preventScroll: true });
      }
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
      ? route.kind : [route.kind, route.kind === 'feature' ? '' : editionId ?? '', route.id ?? ''].join('/');
    if (previousPageRef.current === pageKey) return;
    previousPageRef.current = pageKey;

    const position = restoreRef.current;
    restoreRef.current = null;
    if (position && position.routeKind === route.kind) {
      window.scrollTo(0, position.top);
      const links = [...document.querySelectorAll<HTMLAnchorElement>('main a[href]')];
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
  }, [activeFeature, brokersByDate, bundle, companyLinkedPending, editionId, featureDetailPending, featuresLoading, historicalFeaturePending, isBriefingDetail, isMissingEditionArchive, issue?.date, marketsByDate, readingByDate, readyDetail, resolvedCalendarDate, route.id, route.kind, searchSelectTick]);

  // Initial parallel async loads: Workbench Features + Daily Briefing Index + Boards
  useEffect(() => {
    const controller = new AbortController();

    void readWorkbenchFeatures(controller.signal)
      .then((data) => {
        if (controller.signal.aborted) return;
        setFeaturesData(data);
        setFeaturesLoading(false);
      })
      .catch(() => {
        if (!controller.signal.aborted) setFeaturesLoading(false);
      });

    void readEditionIndex(controller.signal)
      .then((list) => {
        if (controller.signal.aborted) return;
        latestKnown.current = list[0];
        setIndex(list);
        setHomeId(list[0].id);
        setIndexLoaded(true);
      })
      .catch((err: Error) => {
        if (controller.signal.aborted) return;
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

  // Load current Daily Briefing edition bundle (missing-safe for 9:00 pre-edition research dates)
  useEffect(() => {
    if (!editionId || bundle || missingEditions.has(editionId)) return;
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
  }, [editionId, bundle, missingEditions]);

  // Load intraday updates for current edition
  useEffect(() => {
    if (!editionId) return;
    const controller = new AbortController();
    void readUpdates(editionId, controller.signal).then((data) => {
      if (controller.signal.aborted) return;
      if (data) setUpdates((previous) => ({ ...previous, [editionId]: data }));
      setCheckedUpdates((previous) => new Set(previous).add(editionId));
    });
    return () => controller.abort();
  }, [editionId]);

  // Load Broker Morning Briefings, 9:00 Research Snapshots & Reading Full-Text data per date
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

  const hasBrokerForDate = Boolean(issueDate && issueDate in brokersByDate);
  const hasResearchForDate = Boolean(issueDate && issueDate in researchByDate);
  const hasReadingForDate = Boolean(issueDate && issueDate in readingByDate);

  useEffect(() => {
    if (!issueDate || hasBrokerForDate) return;
    const controller = new AbortController();
    void readBrokerBriefs(issueDate, controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) setBrokersByDate((prev) => ({ ...prev, [issueDate]: data }));
      })
      .catch(() => {
        if (!controller.signal.aborted) setBrokersByDate((prev) => ({ ...prev, [issueDate]: null }));
      });
    return () => controller.abort();
  }, [hasBrokerForDate, issueDate]);

  useEffect(() => {
    if (!issueDate || hasResearchForDate) return;
    const controller = new AbortController();
    void readResearchSnapshot(issueDate, controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) setResearchByDate((prev) => ({ ...prev, [issueDate]: data }));
      })
      .catch(() => {
        if (!controller.signal.aborted) setResearchByDate((prev) => ({ ...prev, [issueDate]: null }));
      });
    return () => controller.abort();
  }, [hasResearchForDate, issueDate]);

  useEffect(() => {
    if (!issueDate || hasReadingForDate) return;
    const controller = new AbortController();
    void readEditionReading(issueDate, controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) setReadingByDate((prev) => ({ ...prev, [issueDate]: data }));
      })
      .catch(() => {
        if (!controller.signal.aborted) setReadingByDate((prev) => ({ ...prev, [issueDate]: null }));
      });
    return () => controller.abort();
  }, [hasReadingForDate, issueDate]);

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

  // Manual & periodic refresh across Workbench Features, Daily Briefing, Research Index, Brokers & Reading
  const refresh = useCallback(
    async (manual = false) => {
      if (refreshing.current) return;
      refreshing.current = true;
      lastCheck.current = Date.now();
      try {
        const {
          routeKind,
          editionId: currentEditionId,
          calendarDate: currentCalendarDate,
          researchIndex: currentResearchIndex,
        } = activeContextRef.current;

        const featuresPromise = readWorkbenchFeatures().then((f) => {
          if (f) setFeaturesData(f);
          setFeaturesLoading(false);
        });

        const [nextResearchSnap, nextIndexResult] = await Promise.all([
          readResearchIndexSnapshot().catch(() => null),
          readEditionIndex().then(
            (list) => ({ ok: true as const, list }),
            (err: Error) => ({ ok: false as const, err }),
          ),
        ]);

        const effectiveResearchDates = nextResearchSnap ?? currentResearchIndex;
        if (nextResearchSnap !== null) {
          setResearchIndex(nextResearchSnap);
        }
        setResearchIndexLoaded(true);

        const latestFromIndex = nextIndexResult.ok ? nextIndexResult.list[0] : latestKnown.current;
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
          const [researchSnap, brokerSnap, readingSnap, marketSnap] = await Promise.all([
            readResearchSnapshot(date),
            readBrokerBriefs(date),
            readEditionReading(date),
            routeKind === 'market' || routeKind === 'market-news'
              ? readEditionMarket(date)
              : Promise.resolve(undefined),
          ]);
          setResearchByDate((previous) => ({ ...previous, [date]: researchSnap }));
          setBrokersByDate((previous) => ({ ...previous, [date]: brokerSnap }));
          setReadingByDate((previous) => ({ ...previous, [date]: readingSnap }));
          if (marketSnap !== undefined) {
            setMarketsByDate((previous) => ({ ...previous, [date]: marketSnap }));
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

        const nextIndex = nextIndexResult.list;
        setIndexLoaded(true);
        const latest = nextIndex[0];
        const known = latestKnown.current;
        if (
          known &&
          (latest.date < known.date ||
            (latest.date === known.date && latest.cutoff < known.cutoff))
        ) {
          await Promise.all([sidecarsPromise, featuresPromise, marketBoardPromise]);
          throw new Error('公开目录仍在更新');
        }

        const [next, hourly] = await Promise.all([
          readEdition(latest.id),
          readUpdates(latest.id),
        ]);
        if (next.raw.cutoff !== latest.cutoff || next.raw.storyCount !== latest.storyCount) {
          await Promise.all([sidecarsPromise, featuresPromise, marketBoardPromise]);
          throw new Error('报刊目录与正文尚未同步');
        }

        if (hourly) setUpdates((previous) => ({ ...previous, [latest.id]: hourly }));
        setCheckedUpdates((previous) => new Set(previous).add(latest.id));
        setBundles((previous) => ({ ...previous, [latest.id]: next }));
        setMissingEditions((previous) => {
          if (!previous.has(latest.id)) return previous;
          const copy = new Set(previous);
          copy.delete(latest.id);
          return copy;
        });

        if (currentEditionId && currentEditionId !== latest.id) {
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

        await Promise.all([sidecarsPromise, featuresPromise, marketBoardPromise]);

        setIndex(nextIndex);
        if (!known) setHomeId(latest.id);
        latestKnown.current = latest;
        setError(undefined);
        if (known && latest.id !== known.id) setNewIssue(latest);

        if (manual) {
          showToast(
            known && latest.id !== known.id
              ? '新一期已发布'
              : '已检查最新精选、日报与出刊后进展',
          );
        }
      } catch {
        if (manual) showToast('检查更新失败，请稍后重试');
      } finally {
        refreshing.current = false;
      }
    },
    [showToast],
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
    if (!activeStory) return;
    setReadIds((current) => setStoryMark(READ_STORAGE, current, activeStory, true));
  }, [activeStory?.id]);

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

  const pushDetailWithReturn = (href: string) => {
    if (searchOpen) {
      previousPageRef.current = '';
      setSearchSelectTick((n) => n + 1);
    }
    const fromDetail =
      isBriefingDetail ||
      route.kind === 'feature' ||
      route.kind === 'broker' ||
      route.kind === 'market-news';
    if (!fromDetail) {
      const position: ListPosition = { routeKind: route.kind, edition: editionId, top: window.scrollY, href };
      window.history.replaceState({ ...window.history.state, workbenchList: position }, '');
    }
    navigate(href, fromDetail ? 'replace' : 'push', {
      workbenchDetail: fromDetail
        ? Boolean(window.history.state?.workbenchDetail || window.history.state?.workbenchFeature || window.history.state?.morningDetail)
        : true,
    });
    setSearchOpen(false);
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
    setCompanyLinkedArticles((prev) => (articles.length > 0 || prev === null ? articles : prev));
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

  const backFromFeature = () => {
    if (window.history.state?.workbenchDetail || window.history.state?.workbenchFeature) {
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
      navigate(editionHref(lastViewedEditionRef.current), 'push');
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
    const byId = new Map<string, WorkbenchFeatureEvent>();
    const candidates: Array<WorkbenchFeatureEvent | null | undefined> = [
      ...allWorkbenchFeatures,
      ...(companyLinkedArticles ?? []),
      ...Object.values(archivedFeatures),
    ];
    for (const event of candidates) {
      if (!event || byId.has(event.id)) continue;
      if (hasFeatureMark(savedFeatureIds, event)) {
        byId.set(event.id, event);
      }
    }
    return [...byId.values()];
  }, [allWorkbenchFeatures, archivedFeatures, companyLinkedArticles, savedFeatureIds]);
  const savedHistoricalLinks = [...savedFeatureIds].filter((id) => !findFeatureEvent(savedFeatures, id)).flatMap((id) => {
    if (isCompanyLinkedFeatureId(id) && companyLinkedSavedPending) return [];
    const original = aihotFeaturedOriginal(id);
    if (original) return [{ id, label: '在 AIHOT 查看已收藏条目', href: original }];
    return historicalFeaturedStoryId(id) ? [{ id, label: '查看已收藏的本站专题', href: featureHref(id) }] : [];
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
        const links = Array.from(document.querySelectorAll<HTMLAnchorElement>('main .turn-sheet .reading-row a[href^="#story/"]'))
          .filter(link => link.getClientRects().length > 0);
        if (links.length) {
          event.preventDefault();
          const current = links.indexOf(document.activeElement as HTMLAnchorElement);
          const delta = event.key.toLowerCase() === 'j' ? 1 : -1;
          links[Math.max(0, Math.min(links.length - 1, current + delta))].focus();
        }
      } else if (!searchOpen && route.kind === 'feature' && activeFeature) {
        if (event.key.toLowerCase() === 's') toggleSaveFeature(activeFeature);
        if (event.key.toLowerCase() === 't') {
          (document.getElementById('feature-evidence') ?? document.getElementById('feature-timeline'))?.scrollIntoView();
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
        onSelectFeature={(ev) => pushDetailWithReturn(featuredReadingHref(ev))}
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
          data={featuresData}
          loading={featuresLoading}
          filters={featuredFilters}
          onFilterChange={setFeaturedFilters}
          savedFeatureIds={savedFeatureIds}
          readFeatureIds={readFeatureIds}
          onToggleSaveFeature={toggleSaveFeature}
          onOpenFeature={(ev) => pushDetailWithReturn(featuredReadingHref(ev))}
          onOpenBriefing={() => navigate(editionHref(lastViewedEditionRef.current), 'push')}
          onRefresh={() => void refresh(true)}
        />
      </>
    );
  }

  // =========================================================================
  // VIEW 2: Independent Shareable Featured Detail (#feature/<id>)
  // =========================================================================
  if (route.kind === 'feature') {
    const isFeatureLoading =
      featuresLoading || historicalFeaturePending || companyLinkedPending || featureDetailPending;
    return (
      <>
        {skipLink}
        {sharedOverlays}
        {activeFeature ? (
          <FeatureDetail
            event={activeFeature}
            allEvents={[
              ...allWorkbenchFeatures,
              ...(companyLinkedArticles ?? []),
              ...Object.values(archivedFeatures).filter((event) => event !== null),
            ]}
            saved={hasFeatureMark(savedFeatureIds, activeFeature)}
            onBack={backFromFeature}
            onHome={() => navigate(homeHref(), 'push')}
            onToggleSave={() => toggleSaveFeature(activeFeature)}
            onCopyLink={() => void copyShareUrl(featureHref(activeFeature.id))}
            onOpenFeature={(id) => openFeatureDetail(id)}
            onOpenCanonicalStory={openCanonicalStory}
          />
        ) : (
          <div className="wb-shell wb-feature-detail">
            <header className="wb-masthead wb-detail-topbar">
              <div className="wb-masthead-row wb-top-safe-left">
                <button
                  type="button"
                  onClick={backFromFeature}
                  className="font-ui inline-flex items-center gap-1.5 text-[12.5px] font-semibold text-[var(--accent-coral-deep)] hover:underline"
                >
                  <ArrowLeft className="h-4 w-4" aria-hidden="true" />
                  返回
                </button>
                <a
                  href={homeHref()}
                  onClick={(e) => {
                    if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
                    e.preventDefault();
                    navigate(homeHref(), 'push');
                  }}
                  className="font-serif-headline font-semibold text-[var(--ink-primary)] hover:underline"
                >
                  Shaken Workbench
                </a>
                <span aria-hidden="true" />
              </div>
            </header>
            <main id="main" className="reading-status" tabIndex={-1}>
              <h1 id="feature-detail-heading" tabIndex={-1}>
                {isFeatureLoading
                  ? cardFeature?.title ?? '正在载入精选…'
                  : featureDetailFailed
                    ? '暂时无法载入完整正文'
                    : '未找到该条精选'}
              </h1>
              {isFeatureLoading ? (
                <p role="status" className="font-ui text-[13.5px] text-[var(--ink-muted)]">
                  {cardFeature ? '正在载入完整正文…' : '正在读取详情内容…'}
                </p>
              ) : (
                cardFeature &&
                featureDetailFailed && (
                  <p className="font-ui max-w-xl text-[13.5px] text-[var(--ink-muted)]">
                    {cardFeature.title}
                  </p>
                )
              )}
              <div className="flex flex-wrap justify-center gap-3">
                {!isFeatureLoading && featureDetailFailed && featureId && (
                  <button
                    type="button"
                    onClick={() => {
                      previousPageRef.current = '';
                      if (companyLinkedFailed) setCompanyLinkedFailedVisit(null);
                      setFeatureDetails((prev) => {
                        const next = { ...prev };
                        delete next[featureId];
                        return next;
                      });
                      setFeatureDetailRetry((n) => n + 1);
                    }}
                  >
                    <RotateCw size={16} />
                    重试载入
                  </button>
                )}
                <button type="button" onClick={backFromFeature}>
                  {isCompanyLinkedFeatureId(featureId) ? '返回模型榜' : '返回精选'}
                </button>
                {!isFeatureLoading &&
                  (cardFeature?.originalUrl || cardFeature?.sourceUrl || aihotFeaturedOriginal(route.id)) && (
                    <a
                      href={cardFeature?.originalUrl || cardFeature?.sourceUrl || aihotFeaturedOriginal(route.id)}
                      target="_blank"
                      rel="noopener noreferrer"
                    >
                      前往原站阅读
                    </a>
                  )}
              </div>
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
          onLinkedArticlesLoaded={handleCompanyLinkedArticlesLoaded}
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
          pendingCompanySaved={companyLinkedSavedPending}
          readIds={readIds}
          skippedIds={skippedIds}
          getSources={getSources}
          onOpenFeature={(ev) => openFeatureDetail(ev.id)}
          onOpenStory={openStoryDetail}
          onGoHome={() => navigate(homeHref(), 'push')}
          onGoBriefing={() => navigate(editionHref(lastViewedEditionRef.current), 'push')}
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
                  <p>该日期暂无已发布的晨间简报、9 点机构观点快照或券商晨会记录。</p>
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
    const marketKey = route.marketKey;
    const newsIdx = route.newsIndex;
    const marketChecked = !targetDate || targetDate in marketsByDate;
    const readingChecked = !targetDate || targetDate in readingByDate;
    const closeSnap =
      (targetDate ? marketsByDate[targetDate] : null) ??
      (market && targetDate && (market.editionDate === targetDate || market.asOfDate === targetDate)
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

    const marketMetaMap: Record<MarketKey, { label: string; english: string }> = {
      cn: { label: 'A股', english: 'A-SHARES' },
      us: { label: '美股', english: 'US EQUITIES' },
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
                  ? '当日晨间简报尚未发布，9 点机构观点与券商晨会快照已在股市页同步。'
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
                    navigate(editionHref(), 'replace');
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
  const currentReading = readingByDate[issue.date] ?? null;
  const activeReadingArticle = findReadingArticle(currentReading, activeStory);
  const { excludedStoryIds: currentBrokerExcluded } = resolveBrokerLedger(
    issue.date,
    issue.events,
    currentBrokers,
  );
  const frontPageStories = selectDailyFrontPageStories(issue, currentBrokerExcluded, 10);
  const readCount = frontPageStories.filter((story) => hasStoryMark(readIds, story)).length;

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
          displayStoryCount={frontPageStories.length}
          savedCount={totalSavedCount}
          onSelectIssue={selectEdition}
          onOpenArchive={() => navigate(archiveHref(), 'push')}
          onOpenSaved={() => navigate(savedHref(), 'push')}
          onBackToPaper={() => {
            if (isPreEdition) {
              navigate(marketHref(issue.id), 'push');
              return;
            }
            if (route.kind !== 'edition') {
              navigate(editionHref(issue.id), 'push');
            }
          }}
          onOpenSearch={() => setSearchOpen(true)}
          onRefresh={() => void refresh(true)}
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
            selectedItem ? (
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
              previousEdition={previousEdition}
              nextEdition={nextEdition}
              sheetRef={sheetRef}
              brokerData={currentBrokers}
              readIds={readIds}
              skippedIds={skippedIds}
              getSources={getSources}
              onTurnEdition={turnEdition}
              onOpenStory={openStoryDetail}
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
