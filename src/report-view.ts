export type FindingSeverity = "info" | "low" | "medium" | "high";

export interface Finding {
  id: string;
  category: string;
  severity: FindingSeverity;
  title: string;
  description: string;
  evidence: string;
  selector?: string;
  reason?: string;
}

export interface ScanReport {
  url: string;
  scannedAt: string;
  findings: Finding[];
}

export interface ScanHistoryEntry {
  url: string;
  scannedAt: string;
  highestSeverity: FindingSeverity | "none";
  findingCount: number;
  tabId?: number;
}

export interface ReportViewOptions {
  onScan?: () => void;
  onExportFindings?: () => void;
  isScanning?: boolean;
  scanMode?: "manual" | "auto";
  autoNeedsSetup?: boolean;
  onModeChange?: (mode: "manual" | "auto") => void;
  onEnableAuto?: () => void;
  onCancelAuto?: () => void;
  autoEnabled?: boolean;
  autoError?: string;
  autoBusy?: boolean;
  recentScans?: ScanHistoryEntry[];
  onClearHistory?: () => void;
}

/** Render the local scan report using text-only page content. */
export function renderReport(
  root: HTMLElement,
  report: ScanReport | null,
  options: ReportViewOptions = {},
): void {
  const isScanning = options.isScanning === true;
  root.replaceChildren();
  root.className = isScanning ? "aware-report is-scanning" : "aware-report";
  root.setAttribute("aria-label", "Aware scan report");

  const header = document.createElement("header");
  header.className = "aware-report__header";

  const brand = document.createElement("div");
  brand.className = "aware-report__brand";

  const mark = document.createElement("span");
  mark.className = "aware-report__mark";
  mark.setAttribute("aria-hidden", "true");
  const svgNamespace = "http://www.w3.org/2000/svg";
  const eye = document.createElementNS(svgNamespace, "svg");
  eye.classList.add("aware-report__eye-art");
  eye.setAttribute("viewBox", "0 0 36 26");
  eye.setAttribute("width", "36");
  eye.setAttribute("height", "26");

  const upperArc = document.createElementNS(svgNamespace, "path");
  upperArc.setAttribute("d", "M2 13 C9 4 27 4 34 13");
  upperArc.setAttribute("fill", "none");
  upperArc.setAttribute("stroke", "#93a6d6");
  upperArc.setAttribute("stroke-width", "1.7");
  upperArc.setAttribute("stroke-linecap", "round");

  const lowerArc = document.createElementNS(svgNamespace, "path");
  lowerArc.setAttribute("d", "M2 13 C9 22 27 22 34 13");
  lowerArc.setAttribute("fill", "none");
  lowerArc.setAttribute("stroke", "#93a6d6");
  lowerArc.setAttribute("stroke-width", "1.7");
  lowerArc.setAttribute("stroke-linecap", "round");

  const echoRing = document.createElementNS(svgNamespace, "circle");
  echoRing.setAttribute("cx", "18");
  echoRing.setAttribute("cy", "13");
  echoRing.setAttribute("r", "7");
  echoRing.setAttribute("fill", "none");
  echoRing.setAttribute("stroke", "#6a80bd");
  echoRing.setAttribute("stroke-width", "1");
  echoRing.setAttribute("opacity", ".72");

  const center = document.createElementNS(svgNamespace, "circle");
  center.setAttribute("cx", "18");
  center.setAttribute("cy", "13");
  center.setAttribute("r", "3.3");
  center.setAttribute("fill", "#93a6d6");

  eye.append(upperArc, lowerArc, echoRing, center);
  mark.append(eye);

  const brandText = document.createElement("div");
  const wordmark = document.createElement("p");
  wordmark.className = "aware-report__wordmark";
  wordmark.textContent = "AWARE";
  const subtitle = document.createElement("p");
  subtitle.className = "aware-report__subtitle";
  subtitle.textContent = "WEB SIGNAL SCANNER";
  brandText.append(wordmark, subtitle);
  brand.append(mark, brandText);

  const localLabel = document.createElement("span");
  localLabel.className = "aware-report__local";
  localLabel.textContent = "LOCAL";
  header.append(brand, localLabel);
  root.append(header);

  const pageStatus = document.createElement("section");
  pageStatus.className = "aware-report__page-status";
  pageStatus.setAttribute("aria-label", "Current page scan status");

  const statusCopy = document.createElement("div");
  statusCopy.className = "aware-report__status-copy";

  const echo = document.createElement("span");
  echo.className = "aware-report__echo";
  echo.setAttribute("aria-hidden", "true");
  echo.append(document.createElement("i"), document.createElement("i"));

  const statusText = document.createElement("span");
  statusText.className = "aware-report__status-text";
  statusText.setAttribute("role", "status");
  statusText.setAttribute("aria-live", "polite");
  statusText.textContent = isScanning
    ? "Scanning page"
    : report
      ? "Scan complete"
      : "Ready to scan";

  const pageName = document.createElement("span");
  pageName.className = "aware-report__page-name";
  pageName.textContent = report ? getPageLabel(report.url) : "Current browser tab";
  statusCopy.append(echo, statusText, pageName);

  const scanButton = document.createElement("button");
  scanButton.className = "aware-report__scan";
  scanButton.type = "button";
  scanButton.textContent = isScanning ? "Scanning…" : report ? "Rescan" : "Scan";
  scanButton.disabled = isScanning || !options.onScan;
  scanButton.setAttribute("aria-label", "Scan the current page");
  if (options.onScan) scanButton.addEventListener("click", options.onScan);

  const actions = document.createElement("div");
  actions.className = "aware-report__actions";
  actions.append(scanButton);
  const exportButton = document.createElement("button");
  exportButton.className = "aware-report__export";
  exportButton.type = "button";
  exportButton.textContent = "Export findings";
  exportButton.disabled = !report?.findings.length || !options.onExportFindings;
  exportButton.title = "Download finding text without the page URL for private, local review";
  if (options.onExportFindings) exportButton.addEventListener("click", options.onExportFindings);
  actions.append(exportButton);

  pageStatus.append(statusCopy, actions);
  root.append(pageStatus);

  const modeBar = document.createElement("section");
  modeBar.className = "aware-mode";
  modeBar.setAttribute("aria-label", "Scan mode");
  const modeLabel = document.createElement("span");
  modeLabel.className = "aware-mode__label";
  modeLabel.textContent = "SCAN MODE";
  const modeChoices = document.createElement("div");
  modeChoices.className = "aware-mode__choices";
  for (const mode of ["manual", "auto"] as const) {
    const choice = document.createElement("button");
    choice.type = "button";
    choice.className = "aware-mode__choice";
    choice.textContent = mode === "manual" ? "Manual" : "Auto";
    choice.setAttribute("aria-pressed", String((options.scanMode ?? "manual") === mode));
    choice.addEventListener("click", () => options.onModeChange?.(mode));
    modeChoices.append(choice);
  }
  modeBar.append(modeLabel, modeChoices);
  root.append(modeBar);

  if (options.autoNeedsSetup) {
    const setup = document.createElement("section");
    setup.className = "aware-auto-setup";
    const setupTitle = document.createElement("h2");
    setupTitle.textContent = "What Auto Scan does";
    const setupCopy = document.createElement("p");
    setupCopy.textContent = "Aware scans HTTP/HTTPS tabs in this Chrome profile and rechecks pages when their text or visibility changes. It stores up to 50 recent page paths with scan time, finding count, and highest signal in this browser profile. It does not store query strings or finding text in history. You can clear this history at any time. For notification click-through, up to 20 individual finding reports are kept in temporary browser-session storage until opened or the browser closes. Page text and findings stay in your browser. Turning Auto off stops scans and removes its site, tabs, and notification permissions; history stays until you clear it.";
    const permissionsTitle = document.createElement("p");
    permissionsTitle.className = "aware-auto-setup__permissions-title";
    permissionsTitle.textContent = "Permissions requested";
    const permissions = document.createElement("ul");
    const sites = document.createElement("li");
    sites.textContent = "Access to websites you visit (HTTP and HTTPS), so Aware can inspect their page content.";
    const tabs = document.createElement("li");
    tabs.textContent = "Tabs access, so Aware can find and scan all open tabs and newly opened pages.";
    const notifications = document.createElement("li");
    notifications.textContent = "Notifications, to alert you about medium or high signals.";
    permissions.append(sites, tabs, notifications);
    const actions = document.createElement("div");
    actions.className = "aware-auto-setup__actions";
    const enable = document.createElement("button");
    enable.type = "button";
    enable.className = "aware-report__scan";
    enable.textContent = options.autoBusy ? "Enabling…" : "Enable Auto Scan";
    enable.disabled = options.autoBusy || !options.onEnableAuto;
    enable.addEventListener("click", () => options.onEnableAuto?.());
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "aware-auto-setup__cancel";
    cancel.textContent = "Keep Manual";
    cancel.addEventListener("click", () => options.onCancelAuto?.());
    actions.append(enable, cancel);
    setup.append(setupTitle, setupCopy, permissionsTitle, permissions, actions);
    if (options.autoError) {
      const error = document.createElement("p");
      error.className = "aware-auto-setup__error";
      error.setAttribute("role", "alert");
      error.textContent = options.autoError;
      setup.append(error);
    }
    root.append(setup);
  } else if (options.autoEnabled) {
    const enabledNote = document.createElement("p");
    enabledNote.className = "aware-auto-enabled";
    enabledNote.textContent = "Auto Scan is on in this Chrome profile. The icon shows … while scanning, 0 when clear, a count for findings, or ! if access failed.";
    root.append(enabledNote);
  }

  const history = document.createElement("section");
  history.className = "aware-history";
  const historyHeader = document.createElement("div");
  historyHeader.className = "aware-history__header";
  const historyTitle = document.createElement("h2");
  historyTitle.textContent = "Recent auto scans";
  const clearHistory = document.createElement("button");
  clearHistory.type = "button";
  clearHistory.className = "aware-history__clear";
  clearHistory.textContent = "Clear history";
  clearHistory.disabled = !options.recentScans?.length;
  clearHistory.addEventListener("click", () => options.onClearHistory?.());
  historyHeader.append(historyTitle, clearHistory);
  history.append(historyHeader);

  if (options.recentScans?.length) {
    const historyList = document.createElement("ol");
    historyList.className = "aware-history__list";
    for (const entry of options.recentScans.slice(0, 50)) {
      const item = document.createElement("li");
      item.className = "aware-history__item";
      const details = document.createElement("div");
      details.className = "aware-history__details";
      const page = document.createElement("span");
      page.className = "aware-history__page";
      page.textContent = getHistoryPageLabel(entry.url);
      page.title = entry.tabId === undefined ? entry.url : `${entry.url} · tab ${entry.tabId}`;
      if (entry.tabId !== undefined) page.textContent += ` · TAB ${entry.tabId}`;
      const time = document.createElement("time");
      time.className = "aware-history__time";
      time.dateTime = entry.scannedAt;
      time.textContent = formatTimestamp(entry.scannedAt);
      details.append(page, time);
      const level = document.createElement("span");
      level.className = "aware-history__level";
      level.dataset.severity = entry.highestSeverity;
      level.textContent = entry.highestSeverity === "none"
        ? "CLEAR"
        : `${entry.highestSeverity.toUpperCase()} · ${entry.findingCount}`;
      item.append(details, level);
      historyList.append(item);
    }
    history.append(historyList);
  } else {
    const emptyHistory = document.createElement("p");
    emptyHistory.className = "aware-history__empty";
    emptyHistory.textContent = "Auto scan visits will appear here. History stays on this device.";
    history.append(emptyHistory);
  }
  root.append(history);

  const resultHeader = document.createElement("section");
  resultHeader.className = "aware-report__result-header";

  const titleGroup = document.createElement("div");
  const eyebrow = document.createElement("p");
  eyebrow.className = "aware-report__eyebrow";
  eyebrow.textContent = report ? "PAGE SCAN / RESULTS" : "PAGE SCAN";

  const title = document.createElement("h1");
  title.className = "aware-report__title";
  title.textContent = !report
    ? "Check this page"
    : report.findings.length > 0
      ? "Signals found"
      : "No signals found";

  const description = document.createElement("p");
  description.className = "aware-report__description";
  description.textContent = !report
    ? "Look for page content that could mislead an AI agent."
    : report.findings.length > 0
      ? "Review these signals before an agent uses this page."
      : "The current checks did not detect warning signs.";
  titleGroup.append(eyebrow, title, description);

  const count = document.createElement("span");
  count.className = "aware-report__count";
  count.textContent = report
    ? String(report.findings.length).padStart(2, "0")
    : "—";
  count.setAttribute("aria-label", report ? `${report.findings.length} findings` : "No scan yet");
  resultHeader.append(titleGroup, count);
  root.append(resultHeader);

  if (report?.findings.length) {
    const list = document.createElement("ol");
    list.className = "aware-report__findings";
    for (const finding of report.findings) list.append(renderFinding(finding));
    root.append(list);
  } else if (report) {
    const empty = document.createElement("p");
    empty.className = "aware-report__empty";
    empty.textContent = "No warning signals were found by the current checks.";
    root.append(empty);
  } else {
    const hint = document.createElement("p");
    hint.className = "aware-report__hint";
    hint.textContent = "Start a local scan to review hidden text, comments, and page metadata.";
    root.append(hint);
  }

  const footer = document.createElement("footer");
  footer.className = "aware-report__footer";
  footer.textContent = report
    ? `Warnings are signals, not verdicts · ${formatTimestamp(report.scannedAt)}`
    : "Page content stays in this browser. Nothing is uploaded.";
  root.append(footer);
}

function renderFinding(finding: Finding): HTMLElement {
  const item = document.createElement("li");
  item.className = "aware-finding";
  item.dataset.severity = finding.severity;

  const topLine = document.createElement("div");
  topLine.className = "aware-finding__top";

  const severity = document.createElement("span");
  severity.className = "aware-finding__severity";
  severity.dataset.severity = finding.severity;
  severity.textContent = `THREAT LEVEL · ${finding.severity.toUpperCase()}`;
  severity.setAttribute("aria-label", `Threat level: ${finding.severity}`);

  const category = document.createElement("span");
  category.className = "aware-finding__category";
  category.textContent = finding.category.replaceAll("-", " ");
  topLine.append(severity, category);

  const title = document.createElement("h2");
  title.className = "aware-finding__title";
  title.textContent = finding.title;

  const description = document.createElement("p");
  description.className = "aware-finding__description";
  description.textContent = finding.description;

  const details = document.createElement("details");
  details.className = "aware-finding__details";
  const summary = document.createElement("summary");
  summary.textContent = "View evidence";
  details.append(summary);

  if (finding.evidence) {
    const label = document.createElement("p");
    label.className = "aware-finding__detail-label";
    label.textContent = "OBSERVED TEXT";
    const evidence = document.createElement("pre");
    evidence.className = "aware-finding__evidence";
    evidence.textContent = finding.evidence;
    details.append(label, evidence);
  }

  if (finding.reason) {
    const label = document.createElement("p");
    label.className = "aware-finding__detail-label";
    label.textContent = "WHY IT WAS FLAGGED";
    const reason = document.createElement("p");
    reason.className = "aware-finding__reason";
    reason.textContent = finding.reason;
    details.append(label, reason);
  }

  if (finding.selector) {
    const label = document.createElement("p");
    label.className = "aware-finding__detail-label";
    label.textContent = "PAGE LOCATION";
    const selector = document.createElement("code");
    selector.className = "aware-finding__selector";
    selector.textContent = finding.selector;
    details.append(label, selector);
  }

  item.append(topLine, title, description, details);
  return item;
}

function getPageLabel(value: string): string {
  try {
    const url = new URL(value);
    if (url.protocol === "file:") {
      return decodeURIComponent(url.pathname.split("/").pop() || "Local file");
    }
    return url.hostname || "Current browser tab";
  } catch {
    return "Current browser tab";
  }
}

function getHistoryPageLabel(value: string): string {
  try {
    const url = new URL(value);
    return `${url.hostname}${url.pathname === "/" ? "" : url.pathname}`;
  } catch {
    return value;
  }
}

function formatTimestamp(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "scan time unavailable";
  return `scanned ${new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(date)}`;
}
