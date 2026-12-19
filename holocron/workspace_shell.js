(function () {
  "use strict";

  var SIDEBAR_KEY = "holocron:sidebar-collapsed";
  var SETUP_DISMISSED_KEY = "holocron:setup-dismissed";
  var DESKTOP_QUERY = "(min-width: 861px)";

  function readStorage(key) {
    try {
      return window.localStorage.getItem(key) === "1";
    } catch (_err) {
      return false;
    }
  }

  function writeStorage(key, value) {
    try {
      window.localStorage.setItem(key, value ? "1" : "0");
    } catch (_err) {
      // Ignore storage restrictions.
    }
  }

  function readCollapsed() {
    return readStorage(SIDEBAR_KEY);
  }

  function writeCollapsed(collapsed) {
    writeStorage(SIDEBAR_KEY, collapsed);
  }

  function isDesktop() {
    if (typeof window.matchMedia === "function") {
      return window.matchMedia(DESKTOP_QUERY).matches;
    }
    return window.innerWidth > 860;
  }

  function isEditable(target) {
    if (!target || !target.tagName) {
      return false;
    }
    var tag = target.tagName.toLowerCase();
    return tag === "input" || tag === "textarea" || tag === "select" || Boolean(target.isContentEditable);
  }

  var layout = document.getElementById("app-layout");
  var toggleBtn = document.getElementById("sidebar-toggle");
  var captureSheet = document.getElementById("capture-sheet");
  var captureFab = document.getElementById("mob-capture-fab");
  var mobileUrl = document.getElementById("mobile-capture-url");
  var engineDrawer = document.getElementById("engine-drawer");
  var setupCard = document.getElementById("first-run-setup-card");
  var dropUrl = document.getElementById("drop-url");
  var lastEngineTrigger = null;

  function applySidebar(collapsed) {
    if (!layout) {
      return;
    }
    layout.classList.toggle("collapsed", collapsed);
    if (toggleBtn) {
      toggleBtn.textContent = collapsed ? "\u00bb" : "\u00ab";
      toggleBtn.setAttribute("aria-expanded", collapsed ? "false" : "true");
      toggleBtn.setAttribute("title", collapsed ? "Expand sidebar ([)" : "Minimize sidebar ([)");
      toggleBtn.setAttribute("aria-label", collapsed ? "Expand sidebar" : "Minimize sidebar");
    }
  }

  if (layout) {
    applySidebar(readCollapsed());
    if (typeof window.requestAnimationFrame === "function") {
      window.requestAnimationFrame(function () {
        layout.classList.add("shell-ready");
      });
    } else {
      layout.classList.add("shell-ready");
    }
  }

  if (toggleBtn && layout) {
    toggleBtn.addEventListener("click", function () {
      var next = !layout.classList.contains("collapsed");
      applySidebar(next);
      writeCollapsed(next);
    });
  }

  function isCaptureOpen() {
    return Boolean(captureSheet && !captureSheet.hidden);
  }

  function isEngineOpen() {
    return Boolean(engineDrawer && !engineDrawer.hidden);
  }

  function setEngineExpanded(expanded) {
    var triggers = document.querySelectorAll("[data-open-engine]");
    for (var i = 0; i < triggers.length; i += 1) {
      triggers[i].setAttribute("aria-expanded", expanded ? "true" : "false");
    }
  }

  function stripEngineQueryParam() {
    if (!window.history || typeof window.history.replaceState !== "function") {
      return;
    }
    try {
      var url = new URL(window.location.href);
      if (!url.searchParams.has("engine")) {
        return;
      }
      url.searchParams.delete("engine");
      window.history.replaceState(null, "", url.pathname + url.search + url.hash);
    } catch (_err) {
      // Ignore URL manipulation failures.
    }
  }

  function openCaptureSheet() {
    if (!captureSheet) {
      return;
    }
    if (isEngineOpen()) {
      closeEngineDrawer(true);
    }
    captureSheet.hidden = false;
    document.body.classList.add("sheet-open");
    if (captureFab) {
      captureFab.setAttribute("aria-expanded", "true");
    }
    if (mobileUrl && typeof mobileUrl.focus === "function") {
      mobileUrl.focus();
    }
  }

  function closeCaptureSheet() {
    if (!captureSheet || captureSheet.hidden) {
      return;
    }
    captureSheet.hidden = true;
    if (!isEngineOpen()) {
      document.body.classList.remove("sheet-open");
    }
    if (captureFab) {
      captureFab.setAttribute("aria-expanded", "false");
      if (typeof captureFab.focus === "function") {
        captureFab.focus();
      }
    }
  }

  var engineTimer;
  var engineRequest;

  function stopEngineRefresh() {
    clearTimeout(engineTimer);
    if (engineRequest) {
      engineRequest.abort();
      engineRequest = null;
    }
  }

  async function refreshEngine() {
    if (!isEngineOpen() || document.hidden) return;
    var request = new AbortController();
    engineRequest = request;
    var offline = engineDrawer.querySelector("[data-engine-offline]");
    try {
      var response = await fetch("/engine/status", {signal: request.signal, credentials: "same-origin"});
      if (!response.ok) throw new Error("Status unavailable");
      var status = await response.json();
      if (request.signal.aborted) return;
      document.querySelectorAll("[data-engine-value]").forEach(function (node) {
        node.textContent = status[node.dataset.engineValue];
      });
      engineDrawer.querySelectorAll("[data-engine-alert]").forEach(function (node) {
        var message = status[node.dataset.engineAlert];
        if (node.textContent !== message) node.textContent = message;
        node.hidden = !message;
      });
      document.querySelectorAll("[data-open-engine] .dot, #engine-drawer .sheet-head .dot").forEach(function (dot) {
        dot.className = "dot " + status.dot_cls;
      });
      engineDrawer.querySelector(".sheet-head .pill").className = "pill " + status.pill_cls;
      engineDrawer.querySelector('[data-engine-value="blocked"]').classList.toggle("stat-gold", status.blocked > 0);
      document.getElementById("sidebar-engine-trigger").title = "Engine & Settings (" + status.admissions_text + ")";
      offline.hidden = true;
    } catch (error) {
      if (!request.signal.aborted) offline.hidden = false;
    } finally {
      if (engineRequest === request) {
        engineRequest = null;
        engineTimer = setTimeout(refreshEngine, 5000);
      }
    }
  }

  function startEngineRefresh() {
    stopEngineRefresh();
    // Only these scripts are served with the same-origin connect permission.
    if (document.querySelector('script[src="/assets/workspace-reader.js"], script[src="/assets/smart-unblock.js"], script[src="/assets/recovery-draft.js"]')) {
      refreshEngine();
    }
  }

  document.addEventListener("visibilitychange", function () {
    if (isEngineOpen()) startEngineRefresh();
  });

  function openEngineDrawer(trigger) {
    if (!engineDrawer) {
      return;
    }
    if (isCaptureOpen()) {
      captureSheet.hidden = true;
      if (captureFab) {
        captureFab.setAttribute("aria-expanded", "false");
      }
    }
    lastEngineTrigger = trigger || document.activeElement;
    engineDrawer.hidden = false;
    startEngineRefresh();
    document.body.classList.add("sheet-open");
    setEngineExpanded(true);
    var closeBtn = engineDrawer.querySelector("[data-close-engine]");
    if (closeBtn && typeof closeBtn.focus === "function") {
      closeBtn.focus();
    }
  }

  function closeEngineDrawer(skipFocus) {
    if (!engineDrawer || engineDrawer.hidden) {
      return;
    }
    engineDrawer.hidden = true;
    stopEngineRefresh();
    if (!isCaptureOpen()) {
      document.body.classList.remove("sheet-open");
    }
    setEngineExpanded(false);
    stripEngineQueryParam();
    if (!skipFocus && lastEngineTrigger && typeof lastEngineTrigger.focus === "function") {
      if (lastEngineTrigger.offsetParent !== null) {
        lastEngineTrigger.focus();
      }
    }
  }

  if (captureFab && captureSheet) {
    captureFab.addEventListener("click", function (event) {
      event.preventDefault();
      if (isCaptureOpen()) {
        closeCaptureSheet();
      } else {
        openCaptureSheet();
      }
    });
  }

  if (captureSheet) {
    captureSheet.addEventListener("click", function (event) {
      if (event.target === captureSheet) {
        closeCaptureSheet();
        return;
      }
      var closeTarget = event.target && typeof event.target.closest === "function"
        ? event.target.closest("[data-close-capture]")
        : null;
      if (closeTarget) {
        event.preventDefault();
        closeCaptureSheet();
      }
    });
  }

  if (engineDrawer) {
    engineDrawer.addEventListener("click", function (event) {
      if (event.target === engineDrawer) {
        closeEngineDrawer(false);
        return;
      }
      var closeTarget = event.target && typeof event.target.closest === "function"
        ? event.target.closest("[data-close-engine]")
        : null;
      if (closeTarget) {
        event.preventDefault();
        closeEngineDrawer(false);
      }
    });
  }

  if (setupCard) {
    if (readStorage(SETUP_DISMISSED_KEY)) {
      setupCard.hidden = true;
    }
  }

  document.addEventListener("click", function (event) {
    if (!event.target || typeof event.target.closest !== "function") {
      return;
    }
    var dismissBtn = event.target.closest("[data-dismiss-setup]");
    if (dismissBtn && setupCard) {
      event.preventDefault();
      setupCard.hidden = true;
      writeStorage(SETUP_DISMISSED_KEY, true);
      return;
    }
    var engineTrigger = event.target.closest("[data-open-engine]");
    if (!engineTrigger || !engineDrawer) {
      return;
    }
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) {
      return;
    }
    event.preventDefault();
    if (isEngineOpen()) {
      closeEngineDrawer(false);
    } else {
      openEngineDrawer(engineTrigger);
    }
  });

  if (engineDrawer) {
    try {
      if (new URLSearchParams(window.location.search).get("engine") === "1") {
        openEngineDrawer(document.getElementById("sidebar-engine-trigger"));
      }
    } catch (_err) {
      // Ignore URLSearchParams errors on older browsers.
    }
  }

  function adjustDropHeight() {
    if (!dropUrl) {
      return;
    }
    dropUrl.style.height = "auto";
    var hasNewline = dropUrl.value.indexOf("\n") !== -1;
    var nextHeight = hasNewline ? Math.min(108, Math.max(36, dropUrl.scrollHeight)) : 32;
    dropUrl.style.height = nextHeight + "px";
  }

  if (dropUrl) {
    adjustDropHeight();
    dropUrl.addEventListener("input", adjustDropHeight);
    dropUrl.addEventListener("keydown", function (event) {
      if (event.key !== "Enter" || event.shiftKey || event.isComposing) {
        return;
      }
      event.preventDefault();
      var form = dropUrl.form;
      if (!form) {
        return;
      }
      if (dropUrl.value.trim()) {
        if (typeof form.requestSubmit === "function") {
          form.requestSubmit();
        } else {
          form.submit();
        }
      } else if (typeof form.reportValidity === "function") {
        form.reportValidity();
      }
    });
  }

  document.addEventListener("keydown", function (event) {
    if (event.isComposing) {
      return;
    }
    if (event.key === "Escape" && isEngineOpen()) {
      event.preventDefault();
      closeEngineDrawer(false);
      return;
    }
    if (event.key === "Escape" && isCaptureOpen()) {
      event.preventDefault();
      closeCaptureSheet();
      return;
    }
    if (
      event.key === "[" &&
      !event.ctrlKey &&
      !event.metaKey &&
      !event.altKey &&
      isDesktop() &&
      !isEditable(event.target) &&
      !isCaptureOpen() &&
      !document.body.classList.contains("reader-open") &&
      !isEngineOpen() &&
      layout
    ) {
      event.preventDefault();
      var next = !layout.classList.contains("collapsed");
      applySidebar(next);
      writeCollapsed(next);
    }
  });
})();
