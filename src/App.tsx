import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { ArrowUpRight, RotateCw } from 'lucide-react';
import type {
  BrokerBriefsData,
  EditionUpdates,
  IssueMeta,
  MarketSnapshot,
  ReadingEditionData,
  RelatedEvent,
  Story,
  WorkbenchFeatureEvent,
  WorkbenchFeaturesData,
} from './types/news';
import {
  cancelActiveBookFlip,
  captureSheetSnapshot,
  runCenterCreaseBookFlip,
  type BookFlipSnapshot,
} from './utils/motion';
import {
  aihotFeaturedOriginal,
  archiveHref,
  editionHref,
  featuredReadingHref,
  featureHref,
  findFeatureEvent,
  findMorningRedirect,
  findReadingArticle,
  findStory,
  hasFeatureMark,
  hasStoryMark,
  historicalFeaturedStoryId,
  homeHref,
  loadMarks,
  mapFeatureMark,
  mapStoryMark,
  marketHref,
  modelsHref,
  readBoard,
  readBrokerBriefs,
  readEdition,
  readEditionIndex,
  readEditionMarket,
  readEditionReading,
  readHistoricalFeature,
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
import { ModelsPage } from './components/ModelsPage';
import { SavedCollectionView } from './components/SavedCollectionView';
import { SearchModal } from './components/SearchModal';
import { WorkbenchHome, type FeaturedFilters } from './components/WorkbenchHome';

const READ_STORAGE = 'morning-broadsheet-read-v1';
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

  // Daily Briefing state
  const [index, setIndex] = useState<IssueMeta[]>([]);
  const [homeId, setHomeId] = useState<string>();
  const [bundles, setBundles] = useState<Record<string, EditionBundle>>({});
  const [updates, setUpdates] = useState<Record<string, EditionUpdates>>({});
  const [checkedUpdates, setCheckedUpdates] = useState<Set<string>>(new Set());
  const [brokersByDate, setBrokersByDate] = useState<Record<string, BrokerBriefsData | null>>({});
  const [readingByDate, setReadingByDate] = useState<Record<string, ReadingEditionData | null>>({});
  const [error, setError] = useState<{ edition?: string; text: string }>();
  const [newIssue, setNewIssue] = useState<IssueMeta>();
  const [legacyMissing, setLegacyMissing] = useState('');
  const [market, setMarket] = useState<MarketSnapshot | null>(null);
  const [marketsByDate, setMarketsByDate] = useState<Record<string, MarketSnapshot | null>>({});

  // Shared UI & marks state
  const [searchOpen, setSearchOpen] = useState(false);
  const [shortcutOpen, setShortcutOpen] = useState(false);
  const [toast, setToast] = useState<string>();
  const [readIds, setReadIds] = useState(() => loadMarks(READ_STORAGE));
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

  const editionId =
    route.edition ??
    (route.kind === 'archive' ? lastViewedEditionRef.current : undefined) ??
    homeId;
  useEffect(() => {
    if (route.edition) lastViewedEditionRef.current = route.edition;
  }, [route.edition]);

  const bundle = editionId ? bundles[editionId] : undefined;
  const issue = bundle?.issue;
  const editionIndex = index.findIndex((item) => item.id === editionId);
  const previousEdition = editionIndex >= 0 ? index[editionIndex + 1] : undefined;
  const nextEdition = editionIndex > 0 ? index[editionIndex - 1] : undefined;
  const issueUpdates = editionId ? updates[editionId] ?? null : null;
  const today = shanghaiDate();
  const latestId = index[0]?.id;
  const isTodayLatest = Boolean(issue && issue.date === today && issue.id === latestId);

  const isBriefingDetail = route.kind === 'story' || route.kind === 'update';
  const isBriefingArea =
    route.kind === 'edition' ||
    route.kind === 'archive' ||
    route.kind === 'story' ||
    route.kind === 'update';

  const morningStory =
    route.kind === 'story' && route.id
      ? findStory(issue?.events ?? [], route.id) ?? findStory(bundle?.raw.events ?? [], route.id)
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
  const legacyPending =
    route.kind === 'story' &&
    !route.edition &&
    route.id &&
    !activeStory &&
    legacyMissing !== route.id;
  const readyDetail =
    !!activeStory || (!!bundle && !redirect && !legacyPending && feedsReady);

  const featureId = route.kind === 'feature' ? route.id : undefined;
  const recentFeature = featureId ? findFeatureEvent(featuresData?.events ?? [], featureId) : undefined;
  const activeFeature = featureId ? recentFeature ?? archivedFeatures[featureId] : undefined;
  const historicalFeaturePending = Boolean(featureId && !recentFeature && historicalFeaturedStoryId(featureId) &&
    !(featureId in archivedFeatures) && (!error || index.length));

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
      document.title = 'Shaken Workbench · 跨领域精选';
    } else if (route.kind === 'feature') {
      document.title = activeFeature
        ? `${activeFeature.title} · Shaken Workbench`
        : '精选详情 · Shaken Workbench';
    } else if (route.kind === 'market') {
      document.title = issue ? `股市 · ${issue.date} · Shaken Workbench` : '股市 · Shaken Workbench';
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
  }, [activeFeature, activeStory, isBriefingDetail, issue, route.kind]);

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
    if ((route.kind === 'edition' || route.kind === 'market') && !bundle) return;
    if (isBriefingDetail && !readyDetail) return;
    if (route.kind === 'home' && featuresLoading) return;
    if (route.kind === 'feature' && (featuresLoading || historicalFeaturePending) && !activeFeature) return;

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
        : route.kind === 'models' ? 'models-heading'
          : route.kind === 'market' ? 'market-edition-heading' : '';
    if (headingId) document.getElementById(headingId)?.focus({ preventScroll: true });

    const pending = pendingFlipRef.current;
    if (pending && route.kind === 'edition' && pending.targetEdition === editionId) {
      pendingFlipRef.current = null;
      if (sheetRef.current) void runCenterCreaseBookFlip(pending.snapshot, sheetRef.current, pending.direction);
    }
  }, [activeFeature, bundle, editionId, featuresLoading, historicalFeaturePending, isBriefingDetail, readyDetail, route.id, route.kind]);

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
      })
      .catch((err: Error) => {
        if (!controller.signal.aborted) setError({ text: err.message });
      });

    void readBoard<MarketSnapshot>('market').then((data) => {
      if (!controller.signal.aborted) setMarket(data);
    });

    return () => controller.abort();
  }, []);

  // Load current Daily Briefing edition bundle
  useEffect(() => {
    if (!editionId || bundle) return;
    const controller = new AbortController();
    void readEdition(editionId, controller.signal)
      .then((selected) => {
        if (controller.signal.aborted) return;
        setBundles((previous) => ({ ...previous, [editionId]: selected }));
      })
      .catch((err: Error) => {
        if (!controller.signal.aborted) setError({ edition: editionId, text: err.message });
      });
    return () => controller.abort();
  }, [editionId, bundle]);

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

  // Load Broker Morning Briefings & Reading Full-Text data per edition date (async, missing-safe)
  const issueDate = issue?.date;
  useEffect(() => {
    if (route.kind !== 'market' || !issueDate || issueDate in marketsByDate) return;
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

  useEffect(() => {
    if (!issueDate) return;
    const controller = new AbortController();

    if (!(issueDate in brokersByDate)) {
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
    }

    if (!(issueDate in readingByDate)) {
      void readEditionReading(issueDate, controller.signal)
        .then((data) => {
          if (controller.signal.aborted) return;
          setReadingByDate((prev) => ({ ...prev, [issueDate]: data }));
        })
        .catch(() => {
          if (!controller.signal.aborted) {
            setReadingByDate((prev) => ({ ...prev, [issueDate]: null }));
          }
        });
    }

    return () => controller.abort();
  }, [brokersByDate, issueDate, readingByDate]);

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

  // Manual & periodic refresh across Workbench Features, Daily Briefing, Brokers & Reading
  const refresh = useCallback(
    async (manual = false) => {
      if (refreshing.current) return;
      refreshing.current = true;
      lastCheck.current = Date.now();
      try {
        const featuresPromise = readWorkbenchFeatures().then((f) => {
          if (f) setFeaturesData(f);
          setFeaturesLoading(false);
        });

        const nextIndex = await readEditionIndex();
        const latest = nextIndex[0];
        const known = latestKnown.current;
        if (
          known &&
          (latest.date < known.date ||
            (latest.date === known.date && latest.cutoff < known.cutoff))
        ) {
          throw new Error('公开目录仍在更新');
        }
        const [next, hourly, brokerSnap, readingSnap] = await Promise.all([
          readEdition(latest.id),
          readUpdates(latest.id),
          readBrokerBriefs(latest.date),
          readEditionReading(latest.date),
        ]);
        if (next.raw.cutoff !== latest.cutoff || next.raw.storyCount !== latest.storyCount) {
          throw new Error('报刊目录与正文尚未同步');
        }
        if (hourly) setUpdates((previous) => ({ ...previous, [latest.id]: hourly }));
        setCheckedUpdates((previous) => new Set(previous).add(latest.id));
        setBundles((previous) => ({ ...previous, [latest.id]: next }));
        setBrokersByDate((previous) => ({ ...previous, [latest.date]: brokerSnap }));
        setReadingByDate((previous) => ({ ...previous, [latest.date]: readingSnap }));
        setIndex(nextIndex);
        latestKnown.current = latest;
        if (latest.id !== known?.id) setNewIssue(latest);
        await featuresPromise;

        if (manual) {
          showToast(
            latest.id !== known?.id
              ? '新一期已发布'
              : '已检查最新精选、日报与出刊后进展',
          );
          void readBoard<MarketSnapshot>('market').then((snap) => {
            if (snap) setMarket(snap);
          });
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
    const fromDetail = isBriefingDetail || route.kind === 'feature';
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
    navigate(homeHref(), 'replace');
  };

  const backFromStory = () => {
    if (window.history.state?.workbenchDetail || window.history.state?.morningDetail) {
      window.history.back();
      return;
    }
    navigate(activeStory?.section === 'A3' ? marketHref(editionId) : editionHref(editionId), 'replace');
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
      if (route.kind !== 'market') navigate(marketHref(lastViewedEditionRef.current), 'push');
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
    const recent = (featuresData?.events ?? []).filter((ev) => hasFeatureMark(savedFeatureIds, ev));
    const archived = Object.values(archivedFeatures).filter((event): event is WorkbenchFeatureEvent =>
      Boolean(event && hasFeatureMark(savedFeatureIds, event) && !recent.some(({ id }) => event.id === id)),
    );
    return [...recent, ...archived];
  }, [archivedFeatures, featuresData, savedFeatureIds]);
  const savedHistoricalLinks = [...savedFeatureIds].filter((id) => !findFeatureEvent(savedFeatures, id)).flatMap((id) => {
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
        reading={isBriefingDetail || route.kind === 'feature'}
        onSelect={handleRailSelect}
      />

      <SearchModal
        open={searchOpen}
        events={[...(issue?.events ?? []), ...(issueUpdates?.events ?? [])]}
        features={featuresData?.events ?? []}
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
          data={featuresData}
          loading={featuresLoading}
          filters={featuredFilters}
          onFilterChange={setFeaturedFilters}
          savedFeatureIds={savedFeatureIds}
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
    return (
      <>
        {skipLink}
        {sharedOverlays}
        {activeFeature ? (
          <FeatureDetail
            event={activeFeature}
            allEvents={[...(featuresData?.events ?? []), ...Object.values(archivedFeatures).filter((event) => event !== null)]}
            saved={hasFeatureMark(savedFeatureIds, activeFeature)}
            onBack={backFromFeature}
            onHome={() => navigate(homeHref(), 'push')}
            onToggleSave={() => toggleSaveFeature(activeFeature)}
            onCopyLink={() => void copyShareUrl(featureHref(activeFeature.id))}
            onOpenFeature={(id) => openFeatureDetail(id)}
            onOpenCanonicalStory={openCanonicalStory}
          />
        ) : (
          <div className="wb-shell">
            <main id="main" className="reading-status" tabIndex={-1}>
              <h1>{featuresLoading || historicalFeaturePending ? '正在载入精选…' : '未找到该条精选'}</h1>
              {!featuresLoading && !historicalFeaturePending && (
                <div className="flex flex-wrap justify-center gap-3">
                  <button type="button" onClick={backFromFeature}>返回精选</button>
                  {aihotFeaturedOriginal(route.id) && <a href={aihotFeaturedOriginal(route.id)}>在 AIHOT 查看</a>}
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
        <ModelsPage onBack={backFromModels} />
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
  // VIEW 4: Daily Briefing Area (Classic Warm-Paper Broadsheet「晨间简报」)
  // =========================================================================
  const screenError = error && (!error.edition || error.edition === editionId);
  if (screenError && !issue) {
    return (
      <>
        {skipLink}
        {sharedOverlays}
        <div className="paper-sheet mx-auto min-h-screen w-full max-w-[1260px]">
          <main id="main" className="reading-status" tabIndex={-1}>
            <h1>晨间简报暂不可用</h1>
            <p>{error.text}</p>
            <button type="button" onClick={() => window.location.reload()}>
              <RotateCw size={16} />
              重新加载
            </button>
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
            <p>正在载入报刊…</p>
          </main>
        </div>
      </>
    );
  }

  if (route.kind === 'market') {
    const generated = new Date(market?.generatedAt || '');
    const previousDay = shanghaiDate(new Date(Date.parse(`${issue.date}T00:00:00+08:00`) - 86_400_000));
    const currentSnapshot = market && issue.id === latestId &&
      !Number.isNaN(generated.valueOf()) && shanghaiDate(generated) === issue.date && market.asOfDate === previousDay
      ? market : null;
    const issueMarket = marketsByDate[issue.date] ?? currentSnapshot;
    return (
      <>
        {skipLink}
        {sharedOverlays}
        <MarketEdition
          issue={issue}
          market={issueMarket}
          marketLoading={!issueMarket && !(issue.date in marketsByDate)}
          brokerData={brokersByDate[issue.date] ?? null}
          previousEdition={previousEdition}
          nextEdition={nextEdition}
          onOpenStory={openStoryDetail}
          onSelectEdition={(id) => navigate(marketHref(id), 'push')}
        />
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
  const readCount = issue.events.filter((story) => hasStoryMark(readIds, story)).length;

  const currentBrokers = brokersByDate[issue.date] ?? null;
  const currentReading = readingByDate[issue.date] ?? null;
  const activeReadingArticle = findReadingArticle(currentReading, activeStory);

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
          savedCount={totalSavedCount}
          onSelectIssue={selectEdition}
          onOpenArchive={() => navigate(archiveHref(), 'push')}
          onOpenSaved={() => navigate(savedHref(), 'push')}
          onBackToPaper={() => {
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
                sources={getSources(selectedItem)}
                readingArticle={activeReadingArticle}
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
                    返回日报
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
              issueUpdates={issueUpdates}
              isTodayLatest={isTodayLatest}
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
