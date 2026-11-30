import { scanPage } from "./scanner";

type AwareWindow = Window & {
  __awareScanListenerInstalled?: boolean;
  __awareAutoObserver?: MutationObserver;
  __awareAutoTimer?: number;
  __awareAutoMaxTimer?: number;
};

const pageWindow = window as AwareWindow;

if (!pageWindow.__awareScanListenerInstalled) {
  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (typeof message !== "object" || message === null || !("type" in message)) {
      return false;
    }

    if (message.type === "AWARE_SCAN_PAGE") {
      sendResponse(scanPage(document));
      return false;
    }

    if (message.type === "AWARE_START_AUTO_SCAN") {
      sendResponse({ ok: true });
      startAutoObserver();
      void chrome.runtime.sendMessage({ type: "AWARE_AUTO_SCAN_RESULT", report: scanPage(document) });
      return false;
    }
    if (message.type === "AWARE_STOP_AUTO_SCAN") {
      pageWindow.__awareAutoObserver?.disconnect();
      pageWindow.__awareAutoObserver = undefined;
      if (pageWindow.__awareAutoTimer !== undefined) window.clearTimeout(pageWindow.__awareAutoTimer);
      pageWindow.__awareAutoTimer = undefined;
      if (pageWindow.__awareAutoMaxTimer !== undefined) window.clearTimeout(pageWindow.__awareAutoMaxTimer);
      pageWindow.__awareAutoMaxTimer = undefined;
      sendResponse({ ok: true });
      return false;
    }
    return false;
  });

  pageWindow.__awareScanListenerInstalled = true;
}

function startAutoObserver(): void {
  if (pageWindow.__awareAutoObserver) return;
  const runScan = () => {
    if (pageWindow.__awareAutoTimer !== undefined) window.clearTimeout(pageWindow.__awareAutoTimer);
    if (pageWindow.__awareAutoMaxTimer !== undefined) window.clearTimeout(pageWindow.__awareAutoMaxTimer);
    pageWindow.__awareAutoTimer = undefined;
    pageWindow.__awareAutoMaxTimer = undefined;
    void chrome.runtime.sendMessage({ type: "AWARE_AUTO_SCAN_RESULT", report: scanPage(document) });
  };
  const observer = new MutationObserver(() => {
    if (pageWindow.__awareAutoTimer === undefined && pageWindow.__awareAutoMaxTimer === undefined) {
      // Keep scanning responsive while preventing a busy page from postponing
      // analysis indefinitely. Continuous mutations trigger at most once/5s.
      pageWindow.__awareAutoMaxTimer = window.setTimeout(runScan, 5_000);
    }
    if (pageWindow.__awareAutoTimer !== undefined) window.clearTimeout(pageWindow.__awareAutoTimer);
    pageWindow.__awareAutoTimer = window.setTimeout(runScan, 900);
  });
  observer.observe(document.documentElement, {
    subtree: true,
    childList: true,
    characterData: true,
    attributes: true,
    attributeFilter: ["class", "style", "hidden", "aria-hidden"],
  });
  pageWindow.__awareAutoObserver = observer;
}
