import { renderReport, type ScanHistoryEntry, type ScanReport } from "./report-view";

const app = document.querySelector<HTMLElement>("#app")!;
let report: ScanReport | null = null;
let isScanning = false;
let errorMessage = "";
let scanMode: "manual" | "auto" = "manual";
let autoEnabled = false;
let autoNeedsSetup = false;
let autoBusy = false;
let autoError = "";
let recentScans: ScanHistoryEntry[] = [];

void chrome.storage.local.get({ autoScanEnabled: false, scanHistory: [] }).then((value) => {
  autoEnabled = value.autoScanEnabled === true;
  scanMode = autoEnabled ? "auto" : "manual";
  recentScans = Array.isArray(value.scanHistory) ? value.scanHistory : [];
  draw();
});

const reportKey = new URLSearchParams(window.location.search).get("report");
if (reportKey?.startsWith("auto-report:")) {
  void chrome.storage.session.get(reportKey).then(async (value) => {
    const saved = value[reportKey];
    if (isScanReport(saved)) {
      report = saved;
    } else {
      errorMessage = "This notification report has expired. Run a manual scan to inspect the current page.";
    }
    await chrome.storage.session.remove(reportKey);
    const { autoReportKeys } = await chrome.storage.session.get({ autoReportKeys: [] });
    const keys = Array.isArray(autoReportKeys) ? autoReportKeys as string[] : [];
    await chrome.storage.session.set({ autoReportKeys: keys.filter((key) => key !== reportKey) });
    draw();
  });
}

chrome.storage.onChanged.addListener((changes, area) => {
  if (area !== "local" || !changes.scanHistory) return;
  recentScans = Array.isArray(changes.scanHistory.newValue) ? changes.scanHistory.newValue : [];
  draw();
});

draw();

async function scanCurrentPage(): Promise<void> {
  if (isScanning) return;
  isScanning = true;
  errorMessage = "";
  draw();

  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab?.id) throw new Error("No active tab is available.");

    // Opening the popup grants temporary activeTab access. Inject the local
    // scanner only into this tab, then request its in-memory report.
    await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      files: ["content.js"],
    });

    const response: unknown = await chrome.tabs.sendMessage(tab.id, {
      type: "AWARE_SCAN_PAGE",
    });

    if (!isScanReport(response)) {
      throw new Error("The page scanner returned an invalid report.");
    }
    report = response;
  } catch (error) {
    errorMessage =
      error instanceof Error
        ? error.message
        : "The active page could not be scanned.";
  } finally {
    isScanning = false;
    draw();
  }
}

function isScanReport(value: unknown): value is ScanReport {
  if (typeof value !== "object" || value === null) return false;
  const candidate = value as Partial<ScanReport>;
  return (
    typeof candidate.url === "string" &&
    typeof candidate.scannedAt === "string" &&
    Array.isArray(candidate.findings)
  );
}

function draw(): void {
  renderReport(app, report, {
    onScan: () => void scanCurrentPage(),
    onExportFindings: () => exportFindingsForReview(),
    isScanning,
    scanMode,
    autoEnabled,
    autoNeedsSetup,
    autoBusy,
    autoError,
    recentScans,
    onClearHistory: () => void chrome.storage.local.set({ scanHistory: [] }),
    onModeChange: (mode) => {
      autoError = "";
      scanMode = mode;
      autoNeedsSetup = mode === "auto" && !autoEnabled;
      if (mode === "manual" && autoEnabled) {
        autoEnabled = false;
        autoNeedsSetup = false;
        void disableAutoScan();
      }
      draw();
    },
    onCancelAuto: () => {
      scanMode = "manual";
      autoNeedsSetup = false;
      autoError = "";
      draw();
    },
    onEnableAuto: () => void enableAutoScan(),
  });

  if (errorMessage) {
    const error = document.createElement("p");
    error.className = "scan-error";
    error.setAttribute("role", "alert");
    error.textContent = errorMessage.startsWith("This notification report")
      ? errorMessage
      : `Could not scan this page: ${errorMessage}. Browser-internal pages may not allow scanning.`;
    app.append(error);
  }
}

function exportFindingsForReview(): void {
  if (!report?.findings.length) return;
  if (!window.confirm(
    "Download the finding text for private review? The export omits page URLs, but evidence can still contain sensitive page content. It stays on your computer unless you choose to share it.",
  )) return;
  // Deliberately exclude the page URL, selectors, and tab history. Evidence
  // text can still contain page content, so the download is user initiated.
  const payload = {
    format: "aware-candidate-review-v1",
    scannedAt: report.scannedAt,
    findings: report.findings.map(({ id, category, severity, evidence }) => ({
      id,
      category,
      severity,
      evidence,
    })),
  };
  const blob = new Blob([JSON.stringify(payload, null, 2) + "\n"], {
    type: "application/json",
  });
  const objectUrl = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = objectUrl;
  anchor.download = `aware-findings-${new Date().toISOString().slice(0, 10)}.json`;
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1_000);
}

async function enableAutoScan(): Promise<void> {
  if (autoBusy) return;
  autoBusy = true;
  autoError = "";
  draw();
  try {
    const granted = await chrome.permissions.request({
      origins: ["http://*/*", "https://*/*"],
      permissions: ["tabs"],
    });
    if (!granted) {
      autoError = "Permission was not granted. Manual scanning remains available.";
      return;
    }
    // Notifications are useful but not required for scanning. If declined,
    // the badge and history remain available in the popup.
    await chrome.permissions.request({ permissions: ["notifications"] }).catch(() => false);
    await chrome.storage.local.set({ autoScanEnabled: true });
    autoEnabled = true;
    scanMode = "auto";
    autoNeedsSetup = false;
    autoError = "";
  } catch (error) {
    autoError = error instanceof Error ? error.message : "Could not enable Auto Scan.";
  } finally {
    autoBusy = false;
    draw();
  }
}

async function disableAutoScan(): Promise<void> {
  await chrome.storage.local.set({ autoScanEnabled: false });
  const tabs = await chrome.tabs.query({});
  await Promise.all(tabs.flatMap((tab) => tab.id === undefined ? [] : [
    chrome.tabs.sendMessage(tab.id, { type: "AWARE_STOP_AUTO_SCAN" }).catch(() => undefined),
    chrome.action.setBadgeText({ tabId: tab.id, text: "" }).catch(() => undefined),
  ]));
  await chrome.permissions.remove({
    origins: ["http://*/*", "https://*/*"],
    permissions: ["tabs", "notifications"],
  });
}
