/**
 * Google Apps Script — Pure-Cloud Daily Trigger for 《晨间简报》
 *
 * Deploy once at https://script.google.com/ so today's edition triggers reliably
 * every morning even if your Mac is powered off or asleep for days.
 *
 * Setup:
 * 1. Create a new project on script.google.com and paste this file.
 * 2. Project Settings -> Script Properties -> Add:
 *      Property: GH_TOKEN
 *      Value:    <your GitHub Fine-Grained PAT with Actions: Read and write on morning-briefing>
 * 3. Triggers -> Add Trigger:
 *      Function: triggerMorningBriefing | Event source: Time-driven | Day timer | 8am to 9am (UTC+8)
 *      (Optional backup trigger at 9am to 10am UTC+8; skips automatically if already published.)
 */

const MB_OWNER = 'shakenreally-dot';
const MB_REPO = 'morning-briefing';
const MB_WORKFLOW = 'daily-edition.yml';

function triggerMorningBriefing() {
  const today = Utilities.formatDate(new Date(), 'Asia/Shanghai', 'yyyy-MM-dd');
  const pagesUrl = `https://${MB_OWNER}.github.io/${MB_REPO}/data/issues.json?v=${Date.now()}`;

  try {
    const pagesResp = UrlFetchApp.fetch(pagesUrl, { muteHttpExceptions: true });
    if (pagesResp.getResponseCode() === 200) {
      const issues = JSON.parse(pagesResp.getContentText());
      if (Array.isArray(issues) && issues.some((item) => item && item.id === today)) {
        Logger.log(`[skip] ${today} already live on GitHub Pages`);
        return;
      }
    }
  } catch (err) {
    Logger.log(`[warn] could not read issues.json: ${err}`);
  }

  const token = PropertiesService.getScriptProperties().getProperty('GH_TOKEN');
  if (!token) {
    throw new Error('Missing Script Property GH_TOKEN');
  }

  const headers = {
    Authorization: `Bearer ${token}`,
    Accept: 'application/vnd.github+json',
  };

  const runsUrl = `https://api.github.com/repos/${MB_OWNER}/${MB_REPO}/actions/workflows/${MB_WORKFLOW}/runs?per_page=3`;
  const runsResp = UrlFetchApp.fetch(runsUrl, { method: 'get', headers, muteHttpExceptions: true });
  if (runsResp.getResponseCode() === 200) {
    const runs = JSON.parse(runsResp.getContentText()).workflow_runs || [];
    if (runs.some((r) => ['in_progress', 'queued', 'waiting', 'pending'].includes(r.status))) {
      Logger.log('[skip] workflow already running');
      return;
    }
  }

  const dispatchUrl = `https://api.github.com/repos/${MB_OWNER}/${MB_REPO}/actions/workflows/${MB_WORKFLOW}/dispatches`;
  const resp = UrlFetchApp.fetch(dispatchUrl, {
    method: 'post',
    contentType: 'application/json',
    headers,
    payload: JSON.stringify({
      ref: 'main',
      inputs: { window_hours: '36', skip_if_published: 'true' },
    }),
    muteHttpExceptions: true,
  });

  const code = resp.getResponseCode();
  if (code !== 204) {
    throw new Error(`GitHub dispatch failed (HTTP ${code}): ${resp.getContentText()}`);
  }
  Logger.log(`[ok] dispatched ${MB_WORKFLOW} for ${today}`);
}
