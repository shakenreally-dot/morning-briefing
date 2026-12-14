/**
 * Standalone Apps Script checks for the existing 晨间简报每日云端触发器 project.
 * Keep the GH_TOKEN script property and time-driven trigger function name.
 * The project's regular trigger windows are evaluated in Asia/Shanghai.
 */

// Cloud Dot now owns both jobs. Retain the old functions and trigger windows for rollback.
const MB_LEGACY_DISPATCH_ENABLED = false;
const MB_OWNER = 'shakenreally-dot';
const MB_REPO = 'morning-briefing';
const MB_WORKFLOW = 'daily-edition.yml';
const MB_TIME_ZONE = 'Asia/Shanghai';
const MB_DISPATCH_STATE = 'MB_LAST_DISPATCH';
const MB_MAX_DISPATCHES = 3;
const MB_COOLDOWN_MS = 30 * 60 * 1000;
const MB_ACTIVE_RUNS = ['requested', 'waiting', 'pending', 'queued', 'in_progress'];

function triggerMorningBriefing() {
  if (!MB_LEGACY_DISPATCH_ENABLED) {
    Logger.log('[skip] 日报已交由云端小噜采编，未请求 GitHub 旧工作流');
    return;
  }
  const now = new Date();
  const hour = Number(Utilities.formatDate(now, MB_TIME_ZONE, 'HH'));
  if (hour < 8 || hour >= 18) {
    Logger.log('[skip] outside the Beijing verification window');
    return;
  }

  const target = Utilities.formatDate(now, MB_TIME_ZONE, 'yyyy-MM-dd');
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(1000)) {
    Logger.log('[skip] another Apps Script check is running');
    return;
  }

  try {
    const publication = mbPublicationState(target);
    if (publication === 'complete') {
      Logger.log('[skip] ' + target + ' directory and edition are live');
      return;
    }

    const properties = PropertiesService.getScriptProperties();
    const previous = JSON.parse(properties.getProperty(MB_DISPATCH_STATE) || '{}');
    const count = previous.target === target ? previous.count : 0;
    if (count >= MB_MAX_DISPATCHES || now.getTime() - previous.at < MB_COOLDOWN_MS) {
      Logger.log('[skip] ' + target + ' dispatch limit or cooldown');
      return;
    }

    const token = properties.getProperty('GH_TOKEN');
    if (!token) {
      throw new Error('Missing Script Property GH_TOKEN');
    }
    const headers = {
      Authorization: 'Bearer ' + token,
      Accept: 'application/vnd.github+json',
    };
    const workflowUrl = 'https://api.github.com/repos/' + MB_OWNER + '/' + MB_REPO
      + '/actions/workflows/' + MB_WORKFLOW;
    const runsResp = mbFetchJson(workflowUrl + '/runs?branch=main&per_page=20', headers);
    if (runsResp.status !== 200 || !Array.isArray(runsResp.body?.workflow_runs)) {
      throw new Error('Could not verify GitHub workflow status (HTTP ' + runsResp.status + ')');
    }
    if (runsResp.body.workflow_runs.some((run) =>
      MB_ACTIVE_RUNS.includes(run.status)
      || now.getTime() - Date.parse(run.updated_at) < MB_COOLDOWN_MS
    )) {
      Logger.log('[skip] GitHub workflow is active or was updated recently');
      return;
    }

    const response = UrlFetchApp.fetch(workflowUrl + '/dispatches', {
      method: 'post',
      contentType: 'application/json',
      headers,
      payload: JSON.stringify({
        ref: 'main',
        inputs: { target_date: target, window_hours: '36', skip_if_published: 'true' },
      }),
      muteHttpExceptions: true,
    });
    const status = response.getResponseCode();
    if (status !== 204 && status !== 200) {
      throw new Error('GitHub dispatch failed (HTTP ' + status + ')');
    }
    properties.setProperty(MB_DISPATCH_STATE, JSON.stringify({
      target,
      count: count + 1,
      at: Date.now(),
    }));
    Logger.log('[ok] dispatched GitHub verification for ' + target + ' (' + publication + ')');
  } finally {
    lock.releaseLock();
  }
}

function mbPublicationState(target) {
  const baseUrl = 'https://' + MB_OWNER + '.github.io/' + MB_REPO + '/data';
  const fresh = '?v=' + Date.now();
  const directory = mbFetchJson(baseUrl + '/issues.json' + fresh);
  if (directory.status !== 200 || !Array.isArray(directory.body)) {
    return 'unknown';
  }

  const listed = directory.body.find((item) => item?.id === target && item.preview === false);
  if (!listed) {
    return 'missing';
  }
  if (!Number.isInteger(listed.storyCount) || listed.storyCount < 0 || !listed.cutoff) {
    return 'unknown';
  }

  const edition = mbFetchJson(baseUrl + '/issues/' + target + '.json' + fresh);
  if (edition.status === 404) {
    return 'missing';
  }
  if (edition.status !== 200 || !edition.body || !Array.isArray(edition.body.events)) {
    return 'unknown';
  }
  const body = edition.body;
  if (body.id !== target || body.preview !== false || body.cutoff !== listed.cutoff
    || body.storyCount !== listed.storyCount || body.events.length !== listed.storyCount) {
    return 'missing';
  }
  return 'complete';
}

function mbFetchJson(url, headers = { 'Cache-Control': 'no-cache' }) {
  try {
    const response = UrlFetchApp.fetch(url, { headers, muteHttpExceptions: true });
    const status = response.getResponseCode();
    return { status, body: status === 200 ? JSON.parse(response.getContentText()) : null };
  } catch {
    return { status: 0, body: null };
  }
}

// The separate hourly time-driven trigger uses the same existing script permissions.
function triggerIntradayBriefing() {
  if (!MB_LEGACY_DISPATCH_ENABLED) {
    Logger.log('[skip] 盘中采编已交由云端小噜，未请求 GitHub 旧工作流');
    return;
  }
  const now = new Date();
  const hour = Number(Utilities.formatDate(now, MB_TIME_ZONE, 'HH'));
  if (hour < 7 || hour > 22) return;
  const token = PropertiesService.getScriptProperties().getProperty('GH_TOKEN');
  if (!token) throw new Error('Missing Script Property GH_TOKEN');
  const endpoint = 'https://api.github.com/repos/' + MB_OWNER + '/' + MB_REPO
    + '/actions/workflows/intraday.yml';
  const headers = {Authorization: 'Bearer ' + token, Accept: 'application/vnd.github+json'};
  const result = mbFetchJson(endpoint + '/runs?branch=main&per_page=5', headers);
  if (result.status !== 200 || !Array.isArray(result.body?.workflow_runs)) {
    throw new Error('Cannot verify newsroom runs (HTTP ' + result.status + ')');
  }
  const previous = result.body.workflow_runs;
  if (previous.some(run => MB_ACTIVE_RUNS.includes(run.status)
    || ((run.conclusion === 'success') && now.getTime() - Date.parse(run.created_at) < 45 * 60 * 1000
      && (hour < 22 || Number(Utilities.formatDate(new Date(run.created_at), MB_TIME_ZONE, 'HH')) === 22)))) {
    Logger.log('[skip] newsroom already checked or checking');
    return;
  }
  const response = UrlFetchApp.fetch(endpoint + '/dispatches', {
    method: 'post', contentType: 'application/json', headers,
    payload: JSON.stringify({ref: 'main'}), muteHttpExceptions: true,
  });
  const code = response.getResponseCode();
  if (code !== 204 && code !== 200) throw new Error('Newsroom dispatch failed (HTTP ' + code + ')');
  Logger.log('[ok] requested cloud newsroom check');
}
