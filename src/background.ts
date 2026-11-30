import type { ScanHistoryEntry, ScanReport } from "./report-view";

let historyWriteQueue = Promise.resolve();
let notificationQueue = Promise.resolve();
const scanningTabs = new Set<number>();

chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  if (changeInfo.status === "complete" && tab.url) void scanTabIfEnabled(tabId, tab.url);
});

chrome.tabs.onActivated.addListener(({ tabId }) => {
  void chrome.tabs.get(tabId).then((tab) => {
    if (tab.url) return scanTabIfEnabled(tabId, tab.url);
  }).catch(() => undefined);
});

chrome.storage.onChanged.addListener((changes, area) => {
  if (area === "local" && changes.autoScanEnabled?.newValue === true) {
    void scanAllOpenTabs();
  }
});

chrome.runtime.onInstalled.addListener(() => {
  void chrome.storage.local.remove("latestAutoReport");
  void chrome.storage.local.get({ autoScanEnabled: false }).then(async ({ autoScanEnabled }) => {
    if (!autoScanEnabled) return;
    await scanAllOpenTabs();
  });
});

chrome.runtime.onMessage.addListener((message, sender) => {
  if (typeof message !== "object" || message === null || message.type !== "AWARE_AUTO_SCAN_RESULT") return;
  const report = message.report as ScanReport | undefined;
  if (!report || !Array.isArray(report.findings)) return;
  void chrome.storage.local.get({ autoScanEnabled: false }).then(({ autoScanEnabled }) => {
    if (autoScanEnabled) processReport(report, sender.tab?.id);
  });
});

function processReport(report: ScanReport, tabId?: number): void {
  historyWriteQueue = historyWriteQueue.catch(() => undefined).then(() => saveHistoryEntry(report, tabId));
  const count = report.findings.length;
  const badge = { text: String(Math.min(count, 99)), ...(tabId === undefined ? {} : { tabId }) };
  void chrome.action.setBadgeText(badge);
  void chrome.action.setBadgeBackgroundColor({ color: count ? "#e2cb72" : "#6a80bd", ...(tabId === undefined ? {} : { tabId }) });
  void chrome.action.setTitle({
    title: `Aware: ${count} signal${count === 1 ? "" : "s"} found`,
    ...(tabId === undefined ? {} : { tabId }),
  });

  const alertable = report.findings.filter((finding) => finding.severity === "medium" || finding.severity === "high");
  for (const finding of alertable) {
    notificationQueue = notificationQueue.catch(() => undefined).then(() => notifyFinding(report, finding));
  }
}

async function notifyFinding(report: ScanReport, finding: ScanReport["findings"][number]): Promise<void> {
  const hasNotifications = await chrome.permissions.contains({ permissions: ["notifications"] });
  if (!hasNotifications) return;
  const key = `${historyUrl(report.url)}|${finding.id}`;
  const { notifiedFindingKeys } = await chrome.storage.session.get({ notifiedFindingKeys: [] });
  const previous = Array.isArray(notifiedFindingKeys) ? notifiedFindingKeys as string[] : [];
  if (previous.includes(key)) return;
  await chrome.storage.session.set({ notifiedFindingKeys: [...previous, key].slice(-500) });
  const notificationId = `aware-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
  const reportKey = `auto-report:${notificationId}`;
  const { autoReportKeys } = await chrome.storage.session.get({ autoReportKeys: [] });
  const priorKeys = Array.isArray(autoReportKeys) ? autoReportKeys as string[] : [];
  const nextKeys = [...priorKeys, reportKey].slice(-20);
  const expiredKeys = priorKeys.filter((savedKey) => !nextKeys.includes(savedKey));
  await chrome.storage.session.remove(expiredKeys);
  await chrome.storage.session.set({
    [reportKey]: { ...report, findings: [finding] },
    autoReportKeys: nextKeys,
  });
  await chrome.notifications.create(notificationId, {
    type: "basic",
    iconUrl: "icon.png",
    title: `Aware: ${finding.severity} signal`,
    message: finding.title,
  });
}

chrome.notifications.onClicked.addListener((notificationId) => {
  const reportKey = `auto-report:${notificationId}`;
  void chrome.tabs.create({ url: `${chrome.runtime.getURL("popup.html")}?report=${encodeURIComponent(reportKey)}` });
});

async function saveHistoryEntry(report: ScanReport, tabId?: number): Promise<void> {
  const { scanHistory } = await chrome.storage.local.get({ scanHistory: [] });
  const safeUrl = historyUrl(report.url);
  const entry: ScanHistoryEntry = {
    url: safeUrl,
    scannedAt: report.scannedAt,
    highestSeverity: highestSeverity(report),
    findingCount: report.findings.length,
    tabId,
  };
  const previous = Array.isArray(scanHistory) ? scanHistory as ScanHistoryEntry[] : [];
  const next = [entry, ...previous.filter((item) => item.url !== safeUrl || item.tabId !== tabId)].slice(0, 50);
  await chrome.storage.local.set({ scanHistory: next });
}

function historyUrl(value: string): string {
  try {
    const url = new URL(value);
    url.username = "";
    url.password = "";
    url.pathname = url.pathname.slice(0, 2048);
    url.search = "";
    url.hash = "";
    return url.href;
  } catch {
    return "Unknown page";
  }
}

function highestSeverity(report: ScanReport): ScanHistoryEntry["highestSeverity"] {
  const rank: Record<ScanHistoryEntry["highestSeverity"], number> = {
    none: 0,
    info: 1,
    low: 2,
    medium: 3,
    high: 4,
  };
  return report.findings.reduce<ScanHistoryEntry["highestSeverity"]>(
    (highest, finding) => rank[finding.severity] > rank[highest] ? finding.severity : highest,
    "none",
  );
}

async function scanTabIfEnabled(tabId: number, url: string): Promise<void> {
  const { autoScanEnabled } = await chrome.storage.local.get({ autoScanEnabled: false });
  if (!autoScanEnabled || !/^https?:\/\//i.test(url)) return;
  if (scanningTabs.has(tabId)) return;
  scanningTabs.add(tabId);
  try {
    const granted = await chrome.permissions.contains({ origins: [new URL(url).origin + "/*"] });
    if (!granted) {
      await setTabBadge(tabId, "!", "Aware: site access is needed to scan this page", "#e3a9ba");
      return;
    }
    await setTabBadge(tabId, "...", "Aware: scanning this page", "#6a80bd");
    await chrome.scripting.executeScript({ target: { tabId }, files: ["content.js"] });
    const response = await chrome.tabs.sendMessage(tabId, { type: "AWARE_START_AUTO_SCAN" });
    if (!response?.ok) throw new Error("The page scanner did not start.");
  } catch (error) {
    console.warn("Aware Auto Scan could not start on this tab.", error);
    await setTabBadge(tabId, "!", "Aware: could not scan this page", "#e3a9ba").catch(() => undefined);
  } finally {
    scanningTabs.delete(tabId);
  }
}

async function scanAllOpenTabs(): Promise<void> {
  const tabs = await chrome.tabs.query({});
  await Promise.all(tabs
    .filter((tab) => tab.id !== undefined && tab.url !== undefined)
    .map((tab) => scanTabIfEnabled(tab.id!, tab.url!)));
}

async function setTabBadge(tabId: number, text: string, title: string, color: string): Promise<void> {
  await Promise.all([
    chrome.action.setBadgeText({ tabId, text }),
    chrome.action.setBadgeBackgroundColor({ tabId, color }),
    chrome.action.setTitle({ tabId, title }),
  ]);
}
