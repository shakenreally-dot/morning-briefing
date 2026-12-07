import { lazy, Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { ArrowUpRight, Bookmark, Globe, LineChart, RotateCw, Trophy } from 'lucide-react';
import type { ArenaSnapshot, EditionUpdates, IssueMeta, MarketSnapshot, RelatedEvent, SectionCode, Story } from './types/news';
import { getAdjacentSection, getSectionStories, SECTIONS } from './utils/edition';
import {
  editionHref, findMorningRedirect, findStory, hasStoryMark, loadMarks, mapStoryMark, readBoard, readEdition, readEditionIndex, readRoute,
  readUpdates, saveMarks, shanghaiDate, storyHref, type EditionBundle,
} from './utils/reading';
import { ArchiveView } from './components/ArchiveDrawer';
import { SearchModal } from './components/SearchModal';
import {
  DailyUpdates, editionCoverage, fallbackSources, MorningHero, ReadingMasthead, ScanList, StoryDetail,
  type ReadingView, type StoryItem,
} from './components/ReadingPaper';

const Market = lazy(() => import('./components/MarketCloseBoard').then((module) => ({ default: module.MarketCloseBoard })));
const Arena = lazy(() => import('./components/ArenaLeaderboardBoard').then((module) => ({ default: module.ArenaLeaderboardBoard })));
const WorldMap = lazy(() => import('./components/WorldPoliticsMap').then((module) => ({ default: module.WorldPoliticsMap })));

const READ_STORAGE = 'morning-broadsheet-read-v1';
const SAVED_STORAGE = 'morning-broadsheet-saved-v1';
const SKIPPED_STORAGE = 'morning-broadsheet-skipped-v1';
const CHECK_INTERVAL = 120_000;
const TOPICS = SECTIONS.filter((item) => item.code !== 'A1');

interface ListPosition {
  view: ReadingView;
  section: SectionCode;
  top: number;
  href: string;
}

function currentUrl(hash: string) {
  const url = new URL(window.location.href);
  url.searchParams.delete('story');
  url.searchParams.delete('issue');
  url.hash = hash;
  return url;
}

function setStoryMark(key: string, values: Set<string>, story: Story, value: boolean) {
  if (hasStoryMark(values, story) === value) return values;
  const next = mapStoryMark(values, story, value);
  saveMarks(key, next);
  return next;
}

function sameEvent(first: Story, second: Story) {
  return Boolean((first.eventId && first.eventId === second.eventId) || first.id === second.id);
}

export function App() {
  const [route, setRoute] = useState(readRoute);
  const [section, setSection] = useState<SectionCode>('A1');
  const [view, setView] = useState<ReadingView>('paper');
  const [index, setIndex] = useState<IssueMeta[]>([]);
  const [homeId, setHomeId] = useState<string>();
  const [bundles, setBundles] = useState<Record<string, EditionBundle>>({});
  const [updates, setUpdates] = useState<Record<string, EditionUpdates>>({});
  const [checkedUpdates, setCheckedUpdates] = useState<Set<string>>(new Set());
  const [error, setError] = useState<{ edition?: string; text: string }>();
  const [newIssue, setNewIssue] = useState<IssueMeta>();
  const [legacyMissing, setLegacyMissing] = useState('');
  const [market, setMarket] = useState<MarketSnapshot | null>(null);
  const [arena, setArena] = useState<ArenaSnapshot | null>(null);
  const [searchOpen, setSearchOpen] = useState(false);
  const [shortcutOpen, setShortcutOpen] = useState(false);
  const [toast, setToast] = useState<string>();
  const [readIds, setReadIds] = useState(() => loadMarks(READ_STORAGE));
  const [savedIds, setSavedIds] = useState(() => loadMarks(SAVED_STORAGE));
  const [skippedIds, setSkippedIds] = useState(() => loadMarks(SKIPPED_STORAGE));
  const [savedHistory, setSavedHistory] = useState<StoryItem[]>([]);

  const restore = useRef<ListPosition | null>(null);
  const previousPage = useRef('');
  const toastTimeout = useRef<number | null>(null);
  const latestKnown = useRef<IssueMeta | null>(null);
  const refreshing = useRef(false);
  const lastCheck = useRef(Date.now());

  const editionId = route.edition ?? homeId;
  const bundle = editionId ? bundles[editionId] : undefined;
  const issue = bundle?.issue;
  const issueUpdates = editionId ? updates[editionId] ?? null : null;
  const today = shanghaiDate();
  const latestId = index[0]?.id;
  const dailyUpdates = issue?.date === today && issue.id === latestId ? issueUpdates : null;
  const isDetail = route.kind !== 'edition';
  const morningStory = route.kind === 'story' && route.id
    ? findStory(issue?.events ?? [], route.id) ?? findStory(bundle?.raw.events ?? [], route.id)
    : undefined;
  const redirect = route.kind === 'update' && route.id ? findMorningRedirect(issueUpdates, route.id) : undefined;
  const hourlyStory = !morningStory && !redirect && route.id ? findStory(issueUpdates?.events ?? [], route.id) : undefined;
  const activeStory = morningStory ?? hourlyStory;
  const feedsReady = editionId ? checkedUpdates.has(editionId) : false;
  const legacyPending = route.kind === 'story' && !route.edition && route.id && !activeStory && legacyMissing !== route.id;
  const readyDetail = !!activeStory || (!!bundle && !redirect && !legacyPending && feedsReady);

  const showToast = useCallback((message: string) => {
    setToast(message);
    if (toastTimeout.current !== null) window.clearTimeout(toastTimeout.current);
    toastTimeout.current = window.setTimeout(() => setToast(undefined), 2300);
  }, []);

  useEffect(() => () => {
    if (toastTimeout.current !== null) window.clearTimeout(toastTimeout.current);
  }, []);

  const navigate = useCallback((href: string, method: 'push' | 'replace', state: object | null = null) => {
    const url = currentUrl(href);
    if (method === 'replace') window.history.replaceState(state, '', url);
    else window.history.pushState(state, '', url);
    setRoute(readRoute());
  }, []);

  useEffect(() => {
    const oldMode = window.history.scrollRestoration;
    window.history.scrollRestoration = 'manual';
    const onNavigation = () => {
      const next = readRoute();
      const position = next.kind === 'edition' ? window.history.state?.morningList as ListPosition | undefined : undefined;
      restore.current = position ?? null;
      if (next.kind === 'edition') {
        setView(position?.view ?? 'paper');
        setSection(position?.section ?? 'A1');
      }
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
    if (!bundle || (isDetail && !readyDetail)) return;
    const page = [route.kind, editionId, route.id, view, section].join('/');
    if (previousPage.current === page) return;
    previousPage.current = page;
    if (isDetail) {
      window.scrollTo(0, 0);
      document.getElementById('reading-story-heading')?.focus({ preventScroll: true });
      return;
    }
    const position = restore.current;
    restore.current = null;
    window.scrollTo(0, position?.top ?? 0);
    if (position) {
      const link = [...document.querySelectorAll<HTMLAnchorElement>('main a[href]')].find((item) =>
        item.getAttribute('href') === position.href && item.getBoundingClientRect().height > 0);
      link?.focus({ preventScroll: true });
    }
  }, [bundle, editionId, isDetail, readyDetail, route, section, view]);

  useEffect(() => {
    const controller = new AbortController();
    void readEditionIndex(controller.signal).then((list) => {
      if (controller.signal.aborted) return;
      latestKnown.current = list[0];
      setIndex(list);
      setHomeId(list[0].id);
    }).catch((err: Error) => {
      if (!controller.signal.aborted) setError({ text: err.message });
    });
    void readBoard<MarketSnapshot>('market').then(setMarket);
    void readBoard<ArenaSnapshot>('arena').then(setArena);
    return () => controller.abort();
  }, []);

  useEffect(() => {
    if (!editionId || bundle) return;
    const controller = new AbortController();
    void readEdition(editionId, controller.signal).then((selected) => {
      if (controller.signal.aborted) return;
      setBundles((previous) => ({ ...previous, [editionId]: selected }));
    }).catch((err: Error) => {
      if (!controller.signal.aborted) setError({ edition: editionId, text: err.message });
    });
    return () => controller.abort();
  }, [editionId, bundle]);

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

  useEffect(() => {
    if (redirect) {
      navigate(storyHref(redirect.date, redirect), 'replace', window.history.state);
    } else if (route.kind === 'story' && hourlyStory && editionId) {
      navigate(storyHref(editionId, hourlyStory, true), 'replace', window.history.state);
    }
  }, [editionId, hourlyStory, navigate, redirect, route.kind]);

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
        const morning = findStory(found.issue.events, storyId) ?? findStory(found.raw.events, storyId);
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

  const refresh = useCallback(async (manual = false) => {
    if (refreshing.current) return;
    refreshing.current = true;
    lastCheck.current = Date.now();
    try {
      const nextIndex = await readEditionIndex();
      const latest = nextIndex[0];
      const known = latestKnown.current;
      if (known && (latest.date < known.date || (latest.date === known.date && latest.cutoff < known.cutoff))) {
        throw new Error('公开目录仍在更新');
      }
      const [next, hourly] = await Promise.all([readEdition(latest.id), readUpdates(latest.id)]);
      if (next.raw.cutoff !== latest.cutoff || next.raw.storyCount !== latest.storyCount) {
        throw new Error('报刊目录与正文尚未同步');
      }
      if (hourly) setUpdates((previous) => ({ ...previous, [latest.id]: hourly }));
      setCheckedUpdates((previous) => new Set(previous).add(latest.id));
      setBundles((previous) => ({ ...previous, [latest.id]: next }));
      setIndex(nextIndex);
      latestKnown.current = latest;
      if (latest.id !== known?.id) setNewIssue(latest);
      if (manual) {
        showToast(latest.id !== known?.id ? '新一期已发布' : '已检查最新一期和出刊后进展');
        void readBoard<MarketSnapshot>('market').then((snapshot) => { if (snapshot) setMarket(snapshot); });
        void readBoard<ArenaSnapshot>('arena').then((snapshot) => { if (snapshot) setArena(snapshot); });
      }
    } catch {
      if (manual) showToast('检查更新失败，请稍后重试');
    } finally {
      refreshing.current = false;
    }
  }, [showToast]);

  useEffect(() => {
    const checkWhenVisible = () => {
      if (document.visibilityState === 'visible' && navigator.onLine && Date.now() - lastCheck.current >= CHECK_INTERVAL) {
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

  useEffect(() => {
    if (!activeStory) return;
    setReadIds((current) => setStoryMark(READ_STORAGE, current, activeStory, true));
  }, [activeStory?.id]);

  const toggleRead = (story: Story) => {
    setReadIds((current) => setStoryMark(READ_STORAGE, current, story, !hasStoryMark(current, story)));
  };
  const toggleSave = (story: Story) => {
    const on = !hasStoryMark(savedIds, story);
    setSavedIds((current) => setStoryMark(SAVED_STORAGE, current, story, on));
    showToast(on ? '已加入收藏' : '已移出收藏');
  };
  const toggleSkip = (story: Story) => {
    const on = !hasStoryMark(skippedIds, story);
    setSkippedIds((current) => setStoryMark(SKIPPED_STORAGE, current, story, on));
    showToast(on ? '已标记少看此类' : '已取消少看此类');
  };

  const openDetail = (href: string) => {
    const fromReading = route.kind !== 'edition';
    if (!fromReading) {
      const position: ListPosition = { view, section, top: window.scrollY, href };
      window.history.replaceState({ ...window.history.state, morningList: position }, '');
    }
    navigate(href, fromReading ? 'replace' : 'push', {
      morningDetail: fromReading ? Boolean(window.history.state?.morningDetail) : true,
    });
    setSearchOpen(false);
  };

  const openStory = (story: Story, id: string, update = false) => {
    openDetail(storyHref(id, story, update));
  };

  const openRelated = (item: RelatedEvent) => {
    openDetail('#story/' + encodeURIComponent(item.date) + '/' + encodeURIComponent(item.id));
  };

  const backToList = () => {
    if (window.history.state?.morningDetail) {
      window.history.back();
      return;
    }
    setView('paper');
    setSection(route.kind === 'update' ? 'A1' : activeStory?.section && activeStory.section !== 'A1' ? activeStory.section : 'A1');
    navigate(editionHref(editionId), 'replace');
  };

  const switchSection = (next: SectionCode) => {
    restore.current = null;
    setSection(next);
    setView('paper');
    if (isDetail) navigate(editionHref(editionId), 'replace');
    window.scrollTo(0, 0);
  };

  const switchView = (next: ReadingView) => {
    restore.current = null;
    setView(next);
    if (isDetail) navigate(editionHref(editionId), 'replace');
    window.scrollTo(0, 0);
  };

  const selectEdition = (id: string) => {
    restore.current = null;
    if (id === newIssue?.id) {
      setHomeId(id);
      setNewIssue(undefined);
    }
    setSection('A1');
    setView('paper');
    navigate(editionHref(id), 'push');
  };

  const knownSaved = useMemo(() => {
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
      for (const story of updates[row.id]?.events ?? []) add({ story, edition: row.id, update: true });
    }
    for (const item of savedHistory) add(item);
    return found;
  }, [bundles, index, savedHistory, savedIds, updates]);

  useEffect(() => {
    if (view !== 'saved' || !savedIds.size || !index.length || knownSaved.length >= savedIds.size) return;
    const controller = new AbortController();
    const resolved = new Set(knownSaved.flatMap(({ story }) => [story.id, ...(story.aliases ?? [])]));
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
  }, [index, savedIds, view]);

  const visibleStories = issue ? (section === 'A1' ? issue.events : getSectionStories(issue.events, section)) : [];

  useEffect(() => {
    const handleKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (target?.matches('input, textarea, select, [contenteditable="true"]') || event.metaKey || event.ctrlKey || event.altKey) return;
      if (event.key === '/') {
        event.preventDefault();
        setSearchOpen(true);
      } else if (event.key === '?') {
        setShortcutOpen((open) => !open);
      } else if (!searchOpen && event.key === 'Escape' && isDetail) {
        backToList();
      } else if (!searchOpen && !isDetail && view === 'paper' && /^(ArrowLeft|ArrowRight)$/.test(event.key)) {
        const next = getAdjacentSection(section, event.key === 'ArrowLeft' ? -1 : 1);
        if (next) switchSection(next.code);
      } else if (!searchOpen && !isDetail && view === 'paper' && /^[jk]$/i.test(event.key) && visibleStories.length) {
        event.preventDefault();
        const currentId = target?.closest('.reading-row')?.id.replace(/^story-/, '');
        const current = visibleStories.findIndex((story) => story.id === currentId);
        const next = Math.max(0, Math.min(visibleStories.length - 1, current + (event.key.toLowerCase() === 'j' ? 1 : -1)));
        document.getElementById('story-' + visibleStories[next].id)?.querySelector('a')?.focus();
      } else if (!searchOpen && (activeStory || target?.closest('.reading-row'))) {
        const id = target?.closest('.reading-row')?.id.replace(/^(story|update)-/, '');
        const story = activeStory ?? visibleStories.find((item) => item.id === id) ?? issueUpdates?.events.find((item) => item.id === id);
        if (event.key.toLowerCase() === 't' && activeStory) document.getElementById('story-timeline')?.scrollIntoView();
        if (story && event.key.toLowerCase() === 's') toggleSave(story);
        if (story && event.key.toLowerCase() === 'r') toggleRead(story);
      }
    };
    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  });

  const copyAddress = async () => {
    if (!activeStory || !editionId) return;
    const url = currentUrl(storyHref(editionId, activeStory, !!hourlyStory));
    try {
      await navigator.clipboard.writeText(url.href);
      showToast('链接已复制');
    } catch {
      showToast('可从地址栏复制这条报道的链接');
    }
  };

  const screenError = error && (!error.edition || error.edition === editionId);
  if (screenError && !issue) {
    return <main className="reading-status"><h1>晨间简报暂不可用</h1><p>{error.text}</p><button type="button" onClick={() => window.location.reload()}><RotateCw size={16} />重新加载</button>{route.edition && <a href="#">返回最新一期</a>}</main>;
  }
  if (!issue) return <main className="reading-status" role="status"><h1>晨间简报</h1><p>正在载入报刊…</p></main>;

  const toItems = (stories: Story[]) => stories.map((story) => ({ story, edition: issue.id }));
  const getSources = (item: StoryItem) => fallbackSources(item, updates[item.edition] ?? null);
  const selectedItem = activeStory ? { story: activeStory, edition: issue.id, update: !!hourlyStory } : null;
  const linkToMorning = selectedItem?.update ? issue.events.find((story) => sameEvent(story, selectedItem.story)) : null;
  const related = [
    ...(linkToMorning ? [{ id: linkToMorning.id, title: linkToMorning.title, date: issue.id }] : []),
    ...(activeStory?.relatedEvents ?? []),
  ].filter((value, i, entries) => entries.findIndex((entry) => entry.id === value.id && entry.date === value.date) === i);
  const progress: StoryItem[] = selectedItem && !selectedItem.update
    ? (issueUpdates?.events ?? []).filter((story) => sameEvent(story, selectedItem.story)).map((story) => ({ story, edition: issue.id, update: true }))
    : [];
  const readCount = issue.events.filter((story) => hasStoryMark(readIds, story)).length;

  return (
    <div className="reading-paper">
      <a className="reading-skip" href="#main" onClick={(event) => {
        event.preventDefault();
        document.getElementById('main')?.focus();
      }}>跳转到正文</a>
      <ReadingMasthead issue={issue} section={section} view={view} readCount={readCount} savedCount={savedIds.size} onSection={switchSection} onView={switchView} onSearch={() => setSearchOpen(true)} onRefresh={() => void refresh(true)} />
      {newIssue && newIssue.id !== issue.id && (
        <div className="reading-new-edition" role="status"><span>{newIssue.date} {newIssue.issueNumber} 已发布</span><button type="button" onClick={() => selectEdition(newIssue.id)}>阅读新一期 <ArrowUpRight size={16} /></button></div>
      )}

      <main id="main" className="reading-content" tabIndex={-1}>
        {isDetail ? (
          selectedItem ? (
            <StoryDetail item={selectedItem} sources={getSources(selectedItem)} read={hasStoryMark(readIds, selectedItem.story)} saved={hasStoryMark(savedIds, selectedItem.story)} skipped={hasStoryMark(skippedIds, selectedItem.story)} related={related} progress={progress} onBack={backToList} onSave={() => toggleSave(selectedItem.story)} onRead={() => toggleRead(selectedItem.story)} onSkip={() => toggleSkip(selectedItem.story)} onCopy={() => void copyAddress()} onRelated={openRelated} onOpen={openStory} />
          ) : (
            <section className="reading-status"><h1>{readyDetail ? '未找到这条报道' : '正在载入报道…'}</h1>{readyDetail && <button type="button" onClick={backToList}>返回列表</button>}</section>
          )
        ) : view === 'archive' ? (
          <ArchiveView issues={index} currentIssueId={issue.id} onSelectIssue={selectEdition} onBackToPaper={() => switchView('paper')} />
        ) : view === 'saved' ? (
          <section className="reading-single">
            <div className="reading-section-heading"><h1>剪报收藏</h1><Bookmark size={20} /></div>
            {knownSaved.length ? <ScanList items={knownSaved} readIds={readIds} skippedIds={skippedIds} getSources={getSources} onOpen={openStory} /> : <p className="reading-empty">{savedIds.size ? '正在查看收藏所在的刊期…' : '阅读报道时点击「收藏」，即可在这里回看。'}</p>}
          </section>
        ) : section === 'A1' ? (
          <>
            {dailyUpdates && <DailyUpdates updates={dailyUpdates} readIds={readIds} onOpen={openStory} />}
            <MorningHero issue={issue} updates={issueUpdates} readIds={readIds} onOpen={openStory} />
            <div className="reading-board-nav" aria-label="数据看板">
              {market && <button type="button" onClick={() => switchSection('A2')}><LineChart size={17} />市场行情 <ArrowUpRight size={14} /></button>}
              {arena && <button type="button" onClick={() => switchSection('B1')}><Trophy size={17} />Arena 榜单 <ArrowUpRight size={14} /></button>}
              <button type="button" onClick={() => switchSection('C1')}><Globe size={17} />国际时政地图 <ArrowUpRight size={14} /></button>
            </div>
            <div className="reading-category-grid">
              {TOPICS.map((topic) => {
                const items = toItems(getSectionStories(issue.events, topic.code));
                return (
                  <section className="reading-category" key={topic.code}>
                    <div className="reading-category-heading">
                      <h2>{topic.name}</h2>
                      <button type="button" aria-label={`查看${topic.name}版面`} onClick={() => switchSection(topic.code)}>{items.length} 条 <ArrowUpRight size={17} /></button>
                    </div>
                    {items.length ? <ScanList items={items} readIds={readIds} skippedIds={skippedIds} getSources={getSources} onOpen={openStory} /> : <p className="reading-empty">本期暂无报道。</p>}
                  </section>
                );
              })}
            </div>
          </>
        ) : (
          <section className="reading-single">
            <div className="reading-section-heading"><h1>{TOPICS.find((item) => item.code === section)?.name}</h1><span>{visibleStories.length} 条</span></div>
            <Suspense fallback={<p className="reading-empty" role="status">正在载入看板…</p>}>
              {section === 'A2' && market && <Market data={market} />}
              {section === 'B1' && arena && <Arena data={arena} />}
              {section === 'C1' && <WorldMap stories={visibleStories} readIds={readIds} onJumpToStory={(story) => openStory(story, issue.id)} />}
            </Suspense>
            {visibleStories.length ? <ScanList items={toItems(visibleStories)} readIds={readIds} skippedIds={skippedIds} getSources={getSources} onOpen={openStory} /> : <p className="reading-empty">本期暂无报道。</p>}
          </section>
        )}
      </main>

      <footer className="reading-footer">
        <span>{editionCoverage(issue)}</span>
        <button type="button" onClick={() => setShortcutOpen((open) => !open)} aria-expanded={shortcutOpen}>键盘快捷键</button>
        {shortcutOpen && <p className="reading-shortcuts">← / → 切换版面 · J / K 选择报道 · S 收藏 · R 已读 · T 查看进展 · / 搜索</p>}
      </footer>

      <SearchModal open={searchOpen} events={[...issue.events, ...(issueUpdates?.events ?? [])]} onClose={() => setSearchOpen(false)}
        onSelectResult={(_, id) => {
          const found = findStory(issue.events, id);
          const update = found ? undefined : findStory(issueUpdates?.events ?? [], id);
          if (found) openStory(found, issue.id);
          if (update) openStory(update, issue.id, true);
        }} />
      {toast && <div className="reading-toast" role="status">{toast}</div>}
    </div>
  );
}
