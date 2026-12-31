(function () {
  "use strict";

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

  var layout = document.getElementById("app-layout");
  var captureSheet = document.getElementById("capture-sheet");
  var advancedBtn = document.getElementById("wp-cap-advanced");
  var captureForm = document.getElementById("wp-cap-form");
  var capturePopover = document.getElementById("wp-cap-popover");
  var mobileUrl = document.getElementById("mobile-capture-url");
  var engineSummary = document.getElementById("engine-summary");
  var setupCard = document.getElementById("first-run-setup-card");
  var dropUrl = document.getElementById("drop-url");
  var moreToggle = document.getElementById("wp-more-toggle");
  var moreMenu = document.getElementById("wp-more-menu");
  var mobMoreToggle = document.getElementById("wp-mob-more-toggle");
  var mobMoreSheet = document.getElementById("wp-mob-more-sheet");
  var mobMoreClose = document.getElementById("wp-mob-more-close");

  if (layout) {
    if (typeof window.requestAnimationFrame === "function") {
      window.requestAnimationFrame(function () {
        layout.classList.add("shell-ready");
      });
    } else {
      layout.classList.add("shell-ready");
    }
  }

  function closeMoreMenu(restoreFocus) {
    if (moreMenu && !moreMenu.hidden) {
      moreMenu.hidden = true;
      if (moreToggle) {
        moreToggle.setAttribute("aria-expanded", "false");
        if (restoreFocus && typeof moreToggle.focus === "function") {
          moreToggle.focus();
        }
      }
    }
  }

  function closeMobMore(restoreFocus) {
    if (mobMoreSheet && !mobMoreSheet.hidden) {
      mobMoreSheet.hidden = true;
      if (mobMoreToggle) {
        mobMoreToggle.setAttribute("aria-expanded", "false");
        if (restoreFocus && typeof mobMoreToggle.focus === "function") {
          mobMoreToggle.focus();
        }
      }
    }
  }

  if (moreToggle && moreMenu) {
    moreToggle.addEventListener("click", function (event) {
      event.stopPropagation();
      var nextHidden = !moreMenu.hidden;
      moreMenu.hidden = nextHidden;
      moreToggle.setAttribute("aria-expanded", nextHidden ? "false" : "true");
    });
  }

  if (mobMoreToggle && mobMoreSheet) {
    mobMoreToggle.addEventListener("click", function (event) {
      event.stopPropagation();
      var nextHidden = !mobMoreSheet.hidden;
      mobMoreSheet.hidden = nextHidden;
      mobMoreToggle.setAttribute("aria-expanded", nextHidden ? "false" : "true");
    });
  }
  if (mobMoreClose) {
    mobMoreClose.addEventListener("click", function () {
      closeMobMore(true);
    });
  }

  function isCaptureOpen() {
    return Boolean(captureSheet && !captureSheet.hidden);
  }

  function setModalBackgroundInert(isInert) {
    if (!layout) {
      return;
    }
    if ("inert" in layout) {
      layout.inert = Boolean(isInert);
    }
    if (isInert) {
      layout.setAttribute("aria-hidden", "true");
    } else {
      layout.removeAttribute("aria-hidden");
    }
  }

  function openCaptureSheet(prefill) {
    if (!captureSheet) {
      return;
    }
    closeMoreMenu(false);
    closeMobMore(false);
    hideCapturePopover();
    captureSheet.hidden = false;
    document.body.classList.add("sheet-open");
    setModalBackgroundInert(true);
    if (advancedBtn) {
      advancedBtn.setAttribute("aria-expanded", "true");
    }
    if (mobileUrl) {
      if (typeof prefill === "string" && prefill.length > 0) {
        mobileUrl.value = prefill;
      }
      if (typeof mobileUrl.focus === "function") {
        mobileUrl.focus();
      }
    }
  }

  function closeCaptureSheet() {
    if (!captureSheet || captureSheet.hidden) {
      return;
    }
    captureSheet.hidden = true;
    document.body.classList.remove("sheet-open");
    setModalBackgroundInert(false);
    if (advancedBtn) {
      advancedBtn.setAttribute("aria-expanded", "false");
      if (typeof advancedBtn.focus === "function") {
        advancedBtn.focus();
      }
    }
  }

  function clearEl(el) {
    while (el && el.firstChild) {
      el.removeChild(el.firstChild);
    }
  }

  function hideCapturePopover() {
    if (searchTimer !== null) {
      clearTimeout(searchTimer);
      searchTimer = null;
    }
    if (searchAbort) {
      searchAbort.abort();
      searchAbort = null;
    }
    if (capturePopover) {
      capturePopover.hidden = true;
      clearEl(capturePopover);
    }
  }

  var ACTIVE_INTERVAL_MS = 1500;
  var IDLE_INTERVALS_MS = [5000, 10000, 20000, 30000, 60000];
  var INACTIVITY_PAUSE_MS = 300000;
  var ERROR_BACKOFF_BASE_MS = 2000;
  var ERROR_BACKOFF_MAX_MS = 30000;
  var LIVE_COUNT_KEYS = {
    total_items: "total_items",
    ready_count: "ready",
    sources_count: "sources",
    priorities_count: "priorities",
    blocked_count: "blocked",
    working_count: "working",
  };

  var liveRoute = layout ? (layout.dataset.liveRoute || "") : "";
  var liveItemId = layout ? (layout.dataset.liveItem || "") : "";
  var currentVersion = layout ? (layout.dataset.liveVersion || "") : "";
  var staleBanner = document.getElementById("workspace-live-stale");
  var retryBtn = staleBanner ? staleBanner.querySelector("[data-live-retry]") : null;

  var liveTimer = null;
  var liveRequest = null;
  var idleStep = 0;
  var errorStep = 0;
  var lastActivityAt = Date.now();
  var sessionLost = false;
  var deferredDocUpdate = false;
  var smartUnblockLoading = false;

  function canUseLiveFetch() {
    if (liveRoute || engineSummary) {
      return true;
    }
    return Boolean(document.querySelector('script[src="/assets/workspace-reader.js"], script[src="/assets/smart-unblock.js"], script[src="/assets/recovery-draft.js"]'));
  }

  function setStaleVisible(isStale) {
    if (staleBanner) {
      staleBanner.hidden = !isStale;
    }
    if (engineSummary) {
      var offline = engineSummary.querySelector("[data-engine-offline]");
      if (offline) {
        offline.hidden = !isStale;
      }
    }
  }

  function stopLiveSync() {
    if (liveTimer !== null) {
      clearTimeout(liveTimer);
      liveTimer = null;
    }
    if (liveRequest) {
      liveRequest.abort();
      liveRequest = null;
    }
  }

  function nextIdleDelay() {
    var idx = Math.min(idleStep, IDLE_INTERVALS_MS.length - 1);
    return IDLE_INTERVALS_MS[idx];
  }

  function nextErrorDelay() {
    var delay = ERROR_BACKOFF_BASE_MS * Math.pow(2, errorStep);
    return Math.min(ERROR_BACKOFF_MAX_MS, delay);
  }

  function scheduleNextPoll(delayMs) {
    if (sessionLost || document.hidden || !canUseLiveFetch()) {
      return;
    }
    if (!liveRoute && !engineSummary) {
      return;
    }
    if (liveTimer !== null) {
      clearTimeout(liveTimer);
    }
    liveTimer = setTimeout(function () {
      liveTimer = null;
      pollLiveState(false);
    }, delayMs);
  }

  function markUserActivity() {
    lastActivityAt = Date.now();
    if (!sessionLost && !document.hidden && (liveRoute || engineSummary) && liveTimer === null && liveRequest === null) {
      idleStep = 0;
      pollLiveState(false);
    }
  }

  function hasUnsavedFormState(container) {
    if (!container) {
      return false;
    }
    if (container.querySelector('[data-su-form][data-su-dirty="1"]')) {
      return true;
    }
    var fields = container.querySelectorAll("input, textarea, select");
    for (var i = 0; i < fields.length; i += 1) {
      var field = fields[i];
      if (!field || field.type === "hidden" || field.type === "submit" || field.type === "button") {
        continue;
      }
      var tag = field.tagName.toLowerCase();
      if (tag === "select") {
        for (var j = 0; j < field.options.length; j += 1) {
          if (field.options[j].selected !== field.options[j].defaultSelected) {
            return true;
          }
        }
      } else if (field.type === "checkbox" || field.type === "radio") {
        if (field.checked !== field.defaultChecked) {
          return true;
        }
      } else if (field.value !== field.defaultValue) {
        return true;
      }
    }
    return false;
  }

  function captureDetailsState(root) {
    var map = {};
    if (!root) {
      return map;
    }
    var details = root.querySelectorAll("details[data-details-key]");
    for (var i = 0; i < details.length; i += 1) {
      var key = details[i].getAttribute("data-details-key");
      if (key) {
        map[key] = details[i].open;
      }
    }
    return map;
  }

  function restoreDetailsState(root, map) {
    if (!root || !map) {
      return;
    }
    var details = root.querySelectorAll("details[data-details-key]");
    for (var i = 0; i < details.length; i += 1) {
      var key = details[i].getAttribute("data-details-key");
      if (key && Object.prototype.hasOwnProperty.call(map, key)) {
        details[i].open = Boolean(map[key]);
      }
    }
  }

  function captureFocusKey(root) {
    var active = document.activeElement;
    if (!active || !root || !root.contains(active) || active === document.body) {
      return null;
    }
    if (active.id) {
      return { kind: "id", value: active.id };
    }
    if (active.tagName && active.tagName.toLowerCase() === "a") {
      var href = active.getAttribute("href");
      if (href) {
        return { kind: "href", value: href };
      }
    }
    var name = active.getAttribute && active.getAttribute("name");
    var form = active.form;
    if (name && form) {
      var action = form.getAttribute("action") || "";
      return { kind: "form-field", action: action, name: name };
    }
    return null;
  }

  function restoreFocusKey(root, key) {
    if (!key || !root) {
      return;
    }
    if (document.activeElement && document.activeElement !== document.body && root.contains(document.activeElement)) {
      return;
    }
    var target = null;
    if (key.kind === "id") {
      target = document.getElementById(key.value);
    } else if (key.kind === "href") {
      var links = root.querySelectorAll("a[href]");
      for (var i = 0; i < links.length; i += 1) {
        if (links[i].getAttribute("href") === key.value) {
          target = links[i];
          break;
        }
      }
    } else if (key.kind === "form-field") {
      var forms = root.querySelectorAll("form");
      for (var j = 0; j < forms.length; j += 1) {
        if ((forms[j].getAttribute("action") || "") === key.action) {
          target = forms[j].elements.namedItem(key.name);
          break;
        }
      }
    }
    if (target && typeof target.focus === "function") {
      try {
        target.focus({ preventScroll: true });
      } catch (_err) {
        target.focus();
      }
    }
  }

  function preserveScrollAnchor(mainEl, mutateFn) {
    var scrollY = window.scrollY || window.pageYOffset || 0;
    var anchorSelector = null;
    var anchorFallback = null;
    var prevTop = 0;
    if (mainEl && scrollY > 0) {
      var candidates = mainEl.querySelectorAll("article[data-item-id], article[data-job-id], section[id], h2, p[id], p, blockquote");
      for (var i = 0; i < candidates.length; i += 1) {
        var el = candidates[i];
        var rect = el.getBoundingClientRect();
        if (rect.bottom > 0 && rect.top < window.innerHeight) {
          if (el.hasAttribute("data-item-id")) {
            anchorSelector = 'article[data-item-id="' + el.getAttribute("data-item-id") + '"]';
          } else if (el.hasAttribute("data-job-id")) {
            anchorSelector = 'article[data-job-id="' + el.getAttribute("data-job-id") + '"]';
          } else if (el.id) {
            anchorSelector = '[id="' + el.id + '"]';
          } else if (el.textContent && el.textContent.trim()) {
            var region = typeof el.closest === "function" ? el.closest("[data-live-region]") : null;
            anchorFallback = {
              regionName: region ? region.getAttribute("data-live-region") : null,
              tag: el.tagName.toLowerCase(),
              text: el.textContent.trim().slice(0, 120),
            };
          }
          if (anchorSelector || anchorFallback) {
            prevTop = rect.top;
            break;
          }
        }
      }
    }
    mutateFn();
    if (mainEl && (anchorSelector || anchorFallback)) {
      var nextEl = anchorSelector ? mainEl.querySelector(anchorSelector) : null;
      if (!nextEl && anchorFallback) {
        var scope = anchorFallback.regionName
          ? mainEl.querySelector('[data-live-region="' + anchorFallback.regionName + '"]')
          : mainEl;
        if (scope) {
          var matches = scope.querySelectorAll(anchorFallback.tag);
          for (var m = 0; m < matches.length; m += 1) {
            if (matches[m].textContent && matches[m].textContent.trim().slice(0, 120) === anchorFallback.text) {
              nextEl = matches[m];
              break;
            }
          }
        }
      }
      if (nextEl) {
        var delta = nextEl.getBoundingClientRect().top - prevTop;
        if (Math.abs(delta) > 1) {
          window.scrollBy(0, delta);
        }
      }
    }
  }

  function ensureSmartUnblock(root) {
    if (!root || !root.querySelector("[data-su-form]")) {
      return;
    }
    if (typeof window.__holocronInitSmartUnblock === "function") {
      window.__holocronInitSmartUnblock(root);
      return;
    }
    if (smartUnblockLoading) {
      return;
    }
    if (document.querySelector('script[src="/assets/smart-unblock.js"]')) {
      return;
    }
    smartUnblockLoading = true;
    var script = document.createElement("script");
    script.src = "/assets/smart-unblock.js";
    script.defer = true;
    script.addEventListener("load", function () {
      smartUnblockLoading = false;
      if (typeof window.__holocronInitSmartUnblock === "function") {
        window.__holocronInitSmartUnblock(document);
      }
    });
    script.addEventListener("error", function () {
      smartUnblockLoading = false;
    });
    document.body.appendChild(script);
  }

  function replaceChildrenFrom(target, source) {
    if (!target || !source) {
      return;
    }
    var frag = document.createDocumentFragment();
    var child = source.firstChild;
    while (child) {
      frag.appendChild(document.importNode(child, true));
      child = child.nextSibling;
    }
    target.replaceChildren(frag);
  }

  function applyEngineStatus(status) {
    document.querySelectorAll("[data-engine-value]").forEach(function (node) {
      var key = node.dataset.engineValue;
      if (Object.prototype.hasOwnProperty.call(status, key)) {
        var val = String(status[key]);
        if (node.textContent !== val) {
          node.textContent = val;
        }
      }
    });
    document.querySelectorAll("[data-engine-alert]").forEach(function (node) {
      var message = status[node.dataset.engineAlert] || "";
      if (node.textContent !== message) {
        node.textContent = message;
      }
      node.hidden = !message;
    });
    if (engineSummary) {
      var pill = engineSummary.querySelector(".sheet-head .pill");
      if (pill) {
        pill.className = "pill " + status.pill_cls;
      }
      var blockedStat = engineSummary.querySelector('[data-engine-value="blocked"]');
      if (blockedStat) {
        blockedStat.classList.toggle("stat-gold", status.blocked > 0);
      }
    }
    document.querySelectorAll("[data-engine-link] .dot, #engine-summary .sheet-head .dot").forEach(function (dot) {
      dot.className = "dot " + status.dot_cls;
    });
    var trigger = document.getElementById("sidebar-engine-trigger");
    if (trigger) {
      var label = status.sidebar_label || status.status_label || "Engine";
      trigger.title = label + " · Engine & Settings (" + status.admissions_text + ")";
      trigger.setAttribute("aria-label", label + " (" + status.admissions_text + ")");
    }
    document.querySelectorAll("[data-live-count]").forEach(function (node) {
      var mapped = LIVE_COUNT_KEYS[node.dataset.liveCount];
      if (!mapped || !Object.prototype.hasOwnProperty.call(status, mapped)) {
        return;
      }
      var count = status[mapped];
      var text = String(count);
      if (node.textContent !== text) {
        node.textContent = text;
      }
      if (node.dataset.liveCount === "blocked_count") {
        node.className = count > 0 ? "wp-nav-count is-alert" : "wp-nav-count";
      }
    });
    document.querySelectorAll("[data-live-filter-count]").forEach(function (node) {
      var mapped = LIVE_COUNT_KEYS[node.dataset.liveFilterCount];
      if (mapped && Object.prototype.hasOwnProperty.call(status, mapped)) {
        var text = String(status[mapped]);
        if (node.textContent !== text) {
          node.textContent = text;
        }
      }
    });
    document.querySelectorAll("[data-live-blocked-badge]").forEach(function (badge) {
      badge.hidden = !(status.blocked > 0);
    });
    var deskMark = document.querySelector('[data-holo-mark="desktop"]');
    if (deskMark) {
      deskMark.classList.toggle("spin", Boolean(status.spinning));
    }
    var mobMark = document.querySelector('[data-holo-mark="mobile"]');
    if (mobMark) {
      mobMark.classList.toggle("spin", Boolean(status.mob_spinning));
    }
  }

  function clearNodeText(selector) {
    document.querySelectorAll(selector).forEach(function (node) {
      node.textContent = "";
    });
  }

  function handleSessionLoss() {
    if (sessionLost) {
      return;
    }
    sessionLost = true;
    stopLiveSync();
    setStaleVisible(false);
    if (window.__holocronReaderLive && typeof window.__holocronReaderLive.clearForSessionLoss === "function") {
      window.__holocronReaderLive.clearForSessionLoss();
    }
    if (captureSheet && !captureSheet.hidden) {
      captureSheet.hidden = true;
      setModalBackgroundInert(false);
      if (advancedBtn) {
        advancedBtn.setAttribute("aria-expanded", "false");
      }
    }
    hideCapturePopover();
    closeMoreMenu(false);
    closeMobMore(false);
    document.body.classList.remove("sheet-open");
    document.body.classList.remove("reader-open");
    document.body.classList.remove("resizing-sheet");

    clearNodeText("[data-live-count]");
    clearNodeText("[data-live-filter-count]");
    clearNodeText("[data-engine-value]");
    document.querySelectorAll(".mob-header-title").forEach(function (node) {
      node.textContent = "Sign in";
    });
    ["drop-url", "global-search", "mobile-capture-url", "mobile-capture-note"].forEach(function (id) {
      var input = document.getElementById(id);
      if (input && "value" in input) {
        input.value = "";
        input.defaultValue = "";
        if (typeof input.removeAttribute === "function") {
          input.removeAttribute("value");
        }
      }
    });
    try {
      if (typeof window.localStorage !== "undefined") {
        var keysToRemove = [];
        for (var i = 0; i < window.localStorage.length; i += 1) {
          var k = window.localStorage.key(i);
          if (k && (k.indexOf("holocron:recovery-draft:") === 0 || k.indexOf("holocron:recovery-scope:") === 0)) {
            keysToRemove.push(k);
          }
        }
        keysToRemove.forEach(function (k) {
          window.localStorage.removeItem(k);
        });
      }
    } catch (_err) {
      // Ignore storage restrictions.
    }
    var engineTrigger = document.getElementById("sidebar-engine-trigger");
    if (engineTrigger) {
      engineTrigger.title = "Engine & Settings";
    }
    document.querySelectorAll("[data-live-blocked-badge]").forEach(function (badge) {
      badge.hidden = true;
    });
    document.querySelectorAll("[data-engine-alert]").forEach(function (node) {
      node.textContent = "";
      node.hidden = true;
    });
    var topicsEl = document.querySelector(".side-topics");
    if (topicsEl) {
      topicsEl.replaceChildren();
    }
    var mainEl = document.getElementById("content");
    if (mainEl) {
      var card = document.createElement("section");
      card.className = "live-signed-out";
      card.setAttribute("role", "alert");
      var heading = document.createElement("h1");
      heading.textContent = "Session ended";
      var desc = document.createElement("p");
      desc.className = "muted";
      desc.textContent = "Your private content has been cleared. Sign in again to continue.";
      var link = document.createElement("a");
      link.className = "btn primary sm";
      link.href = window.location.pathname;
      link.textContent = "Sign in again";
      card.appendChild(heading);
      card.appendChild(desc);
      card.appendChild(link);
      mainEl.replaceChildren(card);
    }
    document.title = "Sign in \u00b7 Holocron";
  }

  window.__holocronHandleSessionLoss = handleSessionLoss;

  function reconcileSidebarTopics(nextDoc) {
    var cur = document.querySelector(".side-topics");
    var next = nextDoc.querySelector(".side-topics");
    if (!cur || !next) {
      return;
    }
    if (cur.outerHTML === next.outerHTML) {
      return;
    }
    var focusKey = captureFocusKey(cur);
    replaceChildrenFrom(cur, next);
    restoreFocusKey(cur, focusKey);
  }

  function reconcileRegionSimple(regionName, nextDoc, options) {
    var cur = document.querySelector('[data-live-region="' + regionName + '"]');
    var next = nextDoc.querySelector('[data-live-region="' + regionName + '"]');
    if (!cur || !next) {
      return false;
    }
    if (cur.outerHTML === next.outerHTML) {
      return false;
    }
    if (options && options.skipIfDirty && (hasUnsavedFormState(cur) || cur.contains(document.activeElement))) {
      deferredDocUpdate = true;
      return false;
    }
    var detailsState = captureDetailsState(cur);
    var focusKey = captureFocusKey(cur);
    replaceChildrenFrom(cur, next);
    restoreDetailsState(cur, detailsState);
    restoreFocusKey(cur, focusKey);
    return true;
  }

  function reconcileKeyedList(container, nextContainer, itemSelector, keyAttr, updateExisting) {
    if (!container || !nextContainer) {
      return;
    }
    var curMap = {};
    var curItems = container.querySelectorAll(itemSelector);
    for (var i = 0; i < curItems.length; i += 1) {
      var id = curItems[i].getAttribute(keyAttr);
      if (id) {
        curMap[id] = curItems[i];
      }
    }
    var nextItems = nextContainer.querySelectorAll(itemSelector);
    var activeBefore = document.activeElement;
    var activeFocusInList = (activeBefore && container.contains(activeBefore)) ? activeBefore : null;
    var nextIds = {};
    var cursor = null;
    for (var j = 0; j < nextItems.length; j += 1) {
      var nextEl = nextItems[j];
      var nextId = nextEl.getAttribute(keyAttr);
      if (!nextId) {
        continue;
      }
      nextIds[nextId] = true;
      var existing = curMap[nextId];
      var nodeToPlace;
      if (existing) {
        updateExisting(existing, nextEl);
        nodeToPlace = existing;
      } else {
        nodeToPlace = document.importNode(nextEl, true);
      }
      var expectedNext = cursor ? cursor.nextElementSibling : container.firstElementChild;
      if (expectedNext !== nodeToPlace) {
        container.insertBefore(nodeToPlace, expectedNext);
      }
      cursor = nodeToPlace;
    }
    if (activeFocusInList && container.contains(activeFocusInList) && document.activeElement !== activeFocusInList) {
      try {
        activeFocusInList.focus({ preventScroll: true });
      } catch (_err) {
        activeFocusInList.focus();
      }
    }
    for (var k = 0; k < curItems.length; k += 1) {
      var oldEl = curItems[k];
      var oldId = oldEl.getAttribute(keyAttr);
      if (oldId && !nextIds[oldId]) {
        oldEl.remove();
      }
    }
  }

  function reconcilePager(curRegion, nextRegion) {
    var curPager = curRegion.querySelector(".pager");
    var nextPager = nextRegion.querySelector(".pager");
    if (curPager && nextPager) {
      if (curPager.outerHTML !== nextPager.outerHTML) {
        curPager.replaceWith(document.importNode(nextPager, true));
      }
    } else if (curPager && !nextPager) {
      curPager.remove();
    } else if (!curPager && nextPager) {
      curRegion.appendChild(document.importNode(nextPager, true));
    }
  }

  function reconcileHomeUnblock(nextDoc) {
    var curRegion = document.querySelector('[data-live-region="home-unblock"]');
    var nextRegion = nextDoc.querySelector('[data-live-region="home-unblock"]');
    if (!curRegion || !nextRegion) {
      return;
    }
    var curStrip = curRegion.querySelector(".inline-unblock-strip");
    var nextStrip = nextRegion.querySelector(".inline-unblock-strip");
    var addedNew = false;

    if (!nextStrip && !nextRegion.querySelector("[data-su-card]")) {
      if (!hasUnsavedFormState(curRegion) && !curRegion.contains(document.activeElement)) {
        curRegion.replaceChildren();
      }
      return;
    }
    if (!curStrip && nextStrip) {
      curStrip = document.createElement("section");
      curStrip.className = "inline-unblock-strip";
      curStrip.setAttribute("aria-label", nextStrip.getAttribute("aria-label") || "Needs 5-second unblock");
      curRegion.insertBefore(curStrip, curRegion.firstChild);
    }
    if (curStrip && nextStrip) {
      var curCards = curStrip.querySelectorAll("[data-su-card]");
      var nextCards = nextStrip.querySelectorAll("[data-su-card]");
      var nextIds = {};
      for (var i = 0; i < nextCards.length; i += 1) {
        var cardId = nextCards[i].getAttribute("data-su-card");
        if (!cardId) {
          continue;
        }
        nextIds[cardId] = true;
        var existingAnywhere = document.querySelector('[data-su-card="' + cardId + '"]');
        var hiddenWrapNow = curRegion.querySelector("div[hidden]");
        if (existingAnywhere) {
          if (hiddenWrapNow && hiddenWrapNow.contains(existingAnywhere)) {
            // Promote a previously hidden card into the visible strip instead of skipping and deleting it.
            var promoMore = curStrip.querySelector(".su-more-count");
            if (promoMore) {
              curStrip.insertBefore(existingAnywhere, promoMore);
            } else {
              curStrip.appendChild(existingAnywhere);
            }
          } else if (
            curStrip.contains(existingAnywhere) &&
            !hasUnsavedFormState(existingAnywhere) &&
            !existingAnywhere.contains(document.activeElement)
          ) {
            var curLarger = existingAnywhere.querySelector(".su-larger-download-banner");
            var nextLarger = nextCards[i].querySelector(".su-larger-download-banner");
            if (curLarger && nextLarger && curLarger.outerHTML !== nextLarger.outerHTML) {
              curLarger.replaceWith(document.importNode(nextLarger, true));
            } else if (curLarger && !nextLarger) {
              curLarger.remove();
            } else if (!curLarger && nextLarger) {
              var formNode = existingAnywhere.querySelector("form[data-su-form]");
              if (formNode) {
                existingAnywhere.insertBefore(document.importNode(nextLarger, true), formNode);
              } else {
                existingAnywhere.appendChild(document.importNode(nextLarger, true));
              }
            }
          }
          continue;
        }
        var imported = document.importNode(nextCards[i], true);
        var moreLink = curStrip.querySelector(".su-more-count");
        if (moreLink) {
          curStrip.insertBefore(imported, moreLink);
        } else {
          curStrip.appendChild(imported);
        }
        addedNew = true;
      }
      for (var j = 0; j < curCards.length; j += 1) {
        var oldCard = curCards[j];
        var oldId = oldCard.getAttribute("data-su-card");
        if (!oldId || nextIds[oldId]) {
          continue;
        }
        if (hasUnsavedFormState(oldCard) || oldCard.contains(document.activeElement)) {
          continue;
        }
        oldCard.remove();
      }
      var curMore = curStrip.querySelector(".su-more-count");
      var nextMore = nextStrip.querySelector(".su-more-count");
      if (curMore && nextMore) {
        if (curMore.outerHTML !== nextMore.outerHTML) {
          curMore.replaceWith(document.importNode(nextMore, true));
        }
      } else if (curMore && !nextMore) {
        curMore.remove();
      } else if (!curMore && nextMore) {
        curStrip.appendChild(document.importNode(nextMore, true));
      }
      if (!curStrip.querySelector("[data-su-card]") && !curStrip.querySelector(".su-more-count")) {
        curStrip.remove();
      }
    }
    var nextHiddenWrap = nextRegion.querySelector("div[hidden]");
    var curHiddenWrap = curRegion.querySelector("div[hidden]");
    if (nextHiddenWrap) {
      if (!curHiddenWrap) {
        curHiddenWrap = document.createElement("div");
        curHiddenWrap.hidden = true;
        curRegion.appendChild(curHiddenWrap);
      }
      var hiddenNextCards = nextHiddenWrap.querySelectorAll("[data-su-card]");
      var hiddenNextIds = {};
      for (var h = 0; h < hiddenNextCards.length; h += 1) {
        var hId = hiddenNextCards[h].getAttribute("data-su-card");
        if (!hId) {
          continue;
        }
        hiddenNextIds[hId] = true;
        if (document.querySelector('[data-su-card="' + hId + '"]')) {
          continue;
        }
        curHiddenWrap.appendChild(document.importNode(hiddenNextCards[h], true));
        addedNew = true;
      }
      var hiddenCurCards = curHiddenWrap.querySelectorAll("[data-su-card]");
      for (var hc = 0; hc < hiddenCurCards.length; hc += 1) {
        var hcId = hiddenCurCards[hc].getAttribute("data-su-card");
        if (hcId && !hiddenNextIds[hcId] && !hasUnsavedFormState(hiddenCurCards[hc])) {
          hiddenCurCards[hc].remove();
        }
      }
    } else if (curHiddenWrap && !hasUnsavedFormState(curHiddenWrap)) {
      curHiddenWrap.remove();
    }
    if (addedNew) {
      ensureSmartUnblock(curRegion);
    }
  }

  function updateBentoCard(existing, nextCard) {
    if (existing.outerHTML === nextCard.outerHTML) {
      return;
    }
    existing.className = nextCard.className;
    var curTitle = existing.querySelector(".bento-title-link");
    var nextTitle = nextCard.querySelector(".bento-title-link");
    var curHead = existing.querySelector(".bento-head");
    var nextHead = nextCard.querySelector(".bento-head");
    if (curHead && nextHead && curHead.outerHTML !== nextHead.outerHTML) {
      curHead.replaceWith(document.importNode(nextHead, true));
    }
    if (curTitle && nextTitle) {
      if (curTitle.textContent !== nextTitle.textContent) {
        curTitle.textContent = nextTitle.textContent;
      }
      var nextHref = nextTitle.getAttribute("href");
      if (nextHref && curTitle.getAttribute("href") !== nextHref) {
        curTitle.setAttribute("href", nextHref);
      }
    }
    var curBody = existing.querySelector(".bento-body");
    var nextBody = nextCard.querySelector(".bento-body");
    if (curBody && nextBody && curBody.textContent !== nextBody.textContent) {
      curBody.textContent = nextBody.textContent;
    }
    var curFoot = existing.querySelector(".bento-foot");
    var nextFoot = nextCard.querySelector(".bento-foot");
    if (curFoot && nextFoot && curFoot.outerHTML !== nextFoot.outerHTML) {
      curFoot.replaceWith(document.importNode(nextFoot, true));
    }
  }

  function reconcileHomeItems(nextDoc) {
    var curRegion = document.querySelector('[data-live-region="home-items"]');
    var nextRegion = nextDoc.querySelector('[data-live-region="home-items"]');
    if (!curRegion || !nextRegion) {
      return;
    }
    var curGrid = curRegion.querySelector(".bento-grid");
    var nextGrid = nextRegion.querySelector(".bento-grid");
    var curEmpty = curRegion.querySelector(".empty");
    var nextEmpty = nextRegion.querySelector(".empty");
    if (curGrid && nextGrid) {
      var focusKey = captureFocusKey(curGrid);
      reconcileKeyedList(curGrid, nextGrid, "article.bento-card[data-item-id]", "data-item-id", updateBentoCard);
      restoreFocusKey(curGrid, focusKey);
    } else if (!curGrid && nextGrid) {
      if (curEmpty) {
        curEmpty.replaceWith(document.importNode(nextGrid, true));
      } else {
        curRegion.appendChild(document.importNode(nextGrid, true));
      }
    } else if (curGrid && !nextGrid && nextEmpty) {
      curGrid.replaceWith(document.importNode(nextEmpty, true));
    } else if (curEmpty && nextEmpty && curEmpty.outerHTML !== nextEmpty.outerHTML) {
      curEmpty.replaceWith(document.importNode(nextEmpty, true));
    }
    reconcilePager(curRegion, nextRegion);
  }

  function reconcileInboxItems(nextDoc) {
    var curRegion = document.querySelector('[data-live-region="inbox-items"]');
    var nextRegion = nextDoc.querySelector('[data-live-region="inbox-items"]');
    if (!curRegion || !nextRegion) {
      return;
    }
    var curList = curRegion.querySelector(".source-list");
    var nextList = nextRegion.querySelector(".source-list");
    var curEmpty = curRegion.querySelector(".empty");
    var nextEmpty = nextRegion.querySelector(".empty");
    if (curList && nextList) {
      var focusKey = captureFocusKey(curList);
      reconcileKeyedList(
        curList,
        nextList,
        "article.source-row[data-item-id]",
        "data-item-id",
        function (existing, nextEl) {
          if (existing.outerHTML === nextEl.outerHTML) {
            return;
          }
          var rowFocus = captureFocusKey(existing);
          replaceChildrenFrom(existing, nextEl);
          restoreFocusKey(existing, rowFocus);
        }
      );
      restoreFocusKey(curList, focusKey);
    } else if (!curList && nextList) {
      if (curEmpty) {
        curEmpty.replaceWith(document.importNode(nextList, true));
      } else {
        curRegion.appendChild(document.importNode(nextList, true));
      }
    } else if (curList && !nextList && nextEmpty) {
      curList.replaceWith(document.importNode(nextEmpty, true));
    }
    reconcilePager(curRegion, nextRegion);
  }

  function syncJobActionForms(curControls, nextControls) {
    if (!curControls || !nextControls) {
      return;
    }
    var curForms = curControls.querySelectorAll('form[action$="/retry"], form[action$="/process-now"]');
    for (var i = 0; i < curForms.length; i += 1) {
      var action = curForms[i].getAttribute("action");
      if (!nextControls.querySelector('form[action="' + action + '"]')) {
        curForms[i].remove();
      }
    }
    var nextForms = nextControls.querySelectorAll('form[action$="/retry"], form[action$="/process-now"]');
    for (var j = 0; j < nextForms.length; j += 1) {
      var nextAction = nextForms[j].getAttribute("action");
      if (!curControls.querySelector('form[action="' + nextAction + '"]')) {
        curControls.appendChild(document.importNode(nextForms[j], true));
      }
    }
  }

  function reconcileBacklogJobs(nextDoc) {
    var curRegion = document.querySelector('[data-live-region="backlog-jobs"]');
    var nextRegion = nextDoc.querySelector('[data-live-region="backlog-jobs"]');
    if (!curRegion || !nextRegion) {
      return;
    }
    var curCounts = curRegion.querySelector("[data-backlog-counts]");
    var nextCounts = nextRegion.querySelector("[data-backlog-counts]");
    if (curCounts && nextCounts && curCounts.textContent !== nextCounts.textContent) {
      curCounts.textContent = nextCounts.textContent;
    }
    var curEmpty = curRegion.querySelector("p.meta");
    var nextEmpty = nextRegion.querySelector("p.meta");
    var curMap = {};
    var curJobs = curRegion.querySelectorAll("article.pu-job[data-job-id]");
    for (var i = 0; i < curJobs.length; i += 1) {
      curMap[curJobs[i].getAttribute("data-job-id")] = curJobs[i];
    }
    var nextJobs = nextRegion.querySelectorAll("article.pu-job[data-job-id]");
    if (nextJobs.length > 0 && curEmpty && curEmpty.textContent.indexOf("No queued") !== -1) {
      curEmpty.remove();
    } else if (nextJobs.length === 0 && !curEmpty && nextEmpty) {
      curRegion.appendChild(document.importNode(nextEmpty, true));
    }
    var activeBefore = document.activeElement;
    var activeFocusInRegion = (activeBefore && curRegion.contains(activeBefore)) ? activeBefore : null;
    var selStart = null;
    var selEnd = null;
    if (activeFocusInRegion && typeof activeFocusInRegion.selectionStart === "number") {
      try {
        selStart = activeFocusInRegion.selectionStart;
        selEnd = activeFocusInRegion.selectionEnd;
      } catch (_err) {
        selStart = null;
        selEnd = null;
      }
    }
    var nextIds = {};
    var anchor = curCounts || curRegion.querySelector("h2");
    for (var j = 0; j < nextJobs.length; j += 1) {
      var nextJob = nextJobs[j];
      var jid = nextJob.getAttribute("data-job-id");
      nextIds[jid] = true;
      var existing = curMap[jid];
      if (existing) {
        var curMeta = existing.querySelector(".pu-job-meta");
        var nextMeta = nextJob.querySelector(".pu-job-meta");
        if (curMeta && nextMeta && curMeta.outerHTML !== nextMeta.outerHTML) {
          var metaFocus = captureFocusKey(curMeta);
          replaceChildrenFrom(curMeta, nextMeta);
          restoreFocusKey(curMeta, metaFocus);
        }
        syncJobActionForms(existing.querySelector(".pu-controls"), nextJob.querySelector(".pu-controls"));
      } else {
        existing = document.importNode(nextJob, true);
      }
      var expected = anchor ? anchor.nextElementSibling : curRegion.firstElementChild;
      if (expected !== existing) {
        curRegion.insertBefore(existing, expected);
      }
      anchor = existing;
    }
    if (activeFocusInRegion && curRegion.contains(activeFocusInRegion) && document.activeElement !== activeFocusInRegion) {
      try {
        activeFocusInRegion.focus({ preventScroll: true });
        if (selStart !== null && typeof activeFocusInRegion.setSelectionRange === "function") {
          activeFocusInRegion.setSelectionRange(selStart, selEnd);
        }
      } catch (_err) {
        activeFocusInRegion.focus();
      }
    }
    for (var k = 0; k < curJobs.length; k += 1) {
      var oldJob = curJobs[k];
      var oldId = oldJob.getAttribute("data-job-id");
      if (oldId && !nextIds[oldId] && !hasUnsavedFormState(oldJob) && !oldJob.contains(document.activeElement)) {
        oldJob.remove();
      }
    }
    reconcilePager(curRegion, nextRegion);
  }

  function reconcileItemPage(nextDoc) {
    if (nextDoc.title && document.title !== nextDoc.title) {
      document.title = nextDoc.title;
    }
    var curMobTitle = document.querySelector(".mob-header-title");
    var nextMobTitle = nextDoc.querySelector(".mob-header-title");
    if (curMobTitle && nextMobTitle && curMobTitle.textContent !== nextMobTitle.textContent) {
      curMobTitle.textContent = nextMobTitle.textContent;
    }
    reconcileRegionSimple("item-header", nextDoc);
    reconcileRegionSimple("item-content", nextDoc);
    reconcileRegionSimple("item-notes", nextDoc);
    reconcileRegionSimple("item-relationships", nextDoc);
    reconcileRegionSimple("item-side", nextDoc, { skipIfDirty: true });
    reconcileRegionSimple("item-ratings", nextDoc, { skipIfDirty: true });
    var recoveryChanged = reconcileRegionSimple("item-recovery", nextDoc, { skipIfDirty: true });
    if (recoveryChanged) {
      var recoveryEl = document.querySelector('[data-live-region="item-recovery"]');
      ensureSmartUnblock(recoveryEl);
    }
  }

  function applyDocumentUpdate(nextDoc) {
    deferredDocUpdate = false;
    var mainEl = document.getElementById("content");
    preserveScrollAnchor(mainEl, function () {
      reconcileSidebarTopics(nextDoc);
      if (liveRoute === "home") {
        var curSetup = document.getElementById("first-run-setup-card");
        if (curSetup && !nextDoc.getElementById("first-run-setup-card")) {
          curSetup.remove();
        }
        reconcileRegionSimple("home-reading", nextDoc);
        reconcileHomeUnblock(nextDoc);
        reconcileRegionSimple("home-revisits", nextDoc);
        reconcileHomeItems(nextDoc);
        reconcileRegionSimple("home-topics", nextDoc);
      } else if (liveRoute === "inbox") {
        reconcileRegionSimple("inbox-pause", nextDoc);
        reconcileInboxItems(nextDoc);
      } else if (liveRoute === "backlog") {
        reconcileRegionSimple("backlog-activity", nextDoc);
        reconcileRegionSimple("backlog-consumption", nextDoc);
        reconcileRegionSimple("backlog-summary", nextDoc);
        reconcileBacklogJobs(nextDoc);
      } else if (liveRoute === "item") {
        reconcileItemPage(nextDoc);
      } else if (liveRoute === "library") {
        reconcileRegionSimple("library-breadcrumb", nextDoc);
        reconcileRegionSimple("library-count", nextDoc);
        reconcileRegionSimple("library-map-link", nextDoc);
        reconcileRegionSimple("library-tree", nextDoc);
        reconcileRegionSimple("library-mob-folders", nextDoc);
        reconcileRegionSimple("library-results", nextDoc, { skipIfDirty: true });
        reconcileHomeItems(nextDoc);
      } else if (liveRoute === "engine") {
        reconcileRegionSimple("engine-chatgpt-accounting", nextDoc);
        reconcileRegionSimple("engine-agy-accounting", nextDoc);
        reconcileRegionSimple("engine-ledger", nextDoc);
        reconcileRegionSimple("engine-cap", nextDoc);
      }
    });
  }

  function isAuthLostResponse(response) {
    return response.status === 401 || response.status === 403 || response.redirected;
  }

  async function refreshDocument(signal) {
    if (!liveRoute) {
      return true;
    }
    var response = await fetch(window.location.pathname + window.location.search, {
      signal: signal,
      credentials: "same-origin",
      cache: "no-store",
      headers: { "X-Holocron-Live": "1" },
    });
    if (isAuthLostResponse(response)) {
      handleSessionLoss();
      return false;
    }
    if (!response.ok) {
      throw new Error("Page refresh unavailable");
    }
    var ct = response.headers.get("Content-Type") || "";
    if (ct.indexOf("text/html") === -1) {
      handleSessionLoss();
      return false;
    }
    var htmlText = await response.text();
    if (signal.aborted || sessionLost) {
      return false;
    }
    var nextDoc = new DOMParser().parseFromString(htmlText, "text/html");
    if (!nextDoc.getElementById("app-layout") || !nextDoc.getElementById("content")) {
      handleSessionLoss();
      return false;
    }
    applyDocumentUpdate(nextDoc);
    return true;
  }

  async function pollLiveState(forceDocumentRefresh) {
    if (sessionLost || document.hidden || !canUseLiveFetch()) {
      return;
    }
    if (!liveRoute && !engineSummary) {
      return;
    }
    if (liveRequest) {
      liveRequest.abort();
      liveRequest = null;
    }
    var request = new AbortController();
    liveRequest = request;
    var statusUrl = "/engine/status" + (liveItemId ? ("?item=" + encodeURIComponent(liveItemId)) : "");
    var nextDelay = IDLE_INTERVALS_MS[0];
    var pauseForInactivity = false;

    try {
      var response = await fetch(statusUrl, {
        signal: request.signal,
        credentials: "same-origin",
        cache: "no-store",
        headers: { Accept: "application/json", "X-Holocron-Live": "1" },
      });
      if (isAuthLostResponse(response)) {
        handleSessionLoss();
        return;
      }
      if (!response.ok) {
        throw new Error("Status unavailable");
      }
      var ct = response.headers.get("Content-Type") || "";
      if (ct.indexOf("application/json") === -1) {
        handleSessionLoss();
        return;
      }
      var status = await response.json();
      if (request.signal.aborted || sessionLost) {
        return;
      }
      var recoveredFromError = errorStep > 0;
      errorStep = 0;
      if (recoveredFromError) {
        idleStep = 0;
      }
      setStaleVisible(false);
      applyEngineStatus(status);

      var nextVersion = status.state_version || "";
      var changed = Boolean(nextVersion && nextVersion !== currentVersion);
      if (liveRoute && (changed || forceDocumentRefresh || deferredDocUpdate)) {
        var ok = await refreshDocument(request.signal);
        if (!ok || request.signal.aborted || sessionLost) {
          return;
        }
      }

      var readerPending = Boolean(
        window.__holocronReaderLive &&
        typeof window.__holocronReaderLive.hasPendingUpdate === "function" &&
        window.__holocronReaderLive.hasPendingUpdate()
      );
      if (
        (changed || forceDocumentRefresh || readerPending) &&
        window.__holocronReaderLive &&
        typeof window.__holocronReaderLive.getOpenItemId === "function" &&
        window.__holocronReaderLive.getOpenItemId()
      ) {
        var readerOk = await window.__holocronReaderLive.refresh();
        if (!readerOk) {
          throw new Error("Reader refresh unavailable");
        }
      }

      if (nextVersion) {
        currentVersion = nextVersion;
      }

      if (status.active_work) {
        idleStep = 0;
        nextDelay = ACTIVE_INTERVAL_MS;
      } else if (changed || forceDocumentRefresh) {
        idleStep = 0;
        nextDelay = IDLE_INTERVALS_MS[0];
      } else {
        if (!engineSummary && (Date.now() - lastActivityAt) >= INACTIVITY_PAUSE_MS) {
          pauseForInactivity = true;
        } else {
          idleStep = Math.min(idleStep + 1, IDLE_INTERVALS_MS.length - 1);
          nextDelay = nextIdleDelay();
        }
      }
    } catch (_error) {
      if (!request.signal.aborted && !sessionLost) {
        setStaleVisible(true);
        nextDelay = nextErrorDelay();
        errorStep = Math.min(errorStep + 1, 8);
      }
    } finally {
      if (liveRequest === request) {
        liveRequest = null;
        if (!sessionLost && !pauseForInactivity) {
          scheduleNextPoll(nextDelay);
        }
      }
    }
  }

  function startEngineRefresh() {
    if (sessionLost) {
      return;
    }
    idleStep = 0;
    errorStep = 0;
    lastActivityAt = Date.now();
    if (liveTimer !== null) {
      clearTimeout(liveTimer);
      liveTimer = null;
    }
    if (canUseLiveFetch()) {
      pollLiveState(false);
    }
  }

  function stopEngineRefresh() {
    if (!liveRoute && !engineSummary) {
      stopLiveSync();
    }
  }

  if (retryBtn) {
    retryBtn.addEventListener("click", function () {
      if (sessionLost) {
        return;
      }
      idleStep = 0;
      errorStep = 0;
      lastActivityAt = Date.now();
      pollLiveState(false);
    });
  }

  document.addEventListener("visibilitychange", function () {
    if (sessionLost) {
      return;
    }
    if (document.hidden) {
      stopLiveSync();
      return;
    }
    if (liveRoute || engineSummary) {
      idleStep = 0;
      errorStep = 0;
      lastActivityAt = Date.now();
      pollLiveState(false);
    }
  });

  window.addEventListener("online", function () {
    if (sessionLost || document.hidden) {
      return;
    }
    errorStep = 0;
    idleStep = 0;
    lastActivityAt = Date.now();
    if (liveRoute || engineSummary) {
      pollLiveState(false);
    }
  });

  window.addEventListener("offline", function () {
    if (sessionLost || document.hidden) {
      return;
    }
    // Probe immediately rather than assuming localhost is unreachable when
    // navigator.onLine drops on systems with only loopback interfaces.
    if (liveRoute || engineSummary) {
      pollLiveState(false);
    }
  });

  ["pointerdown", "keydown", "focus"].forEach(function (eventName) {
    window.addEventListener(eventName, markUserActivity, { passive: true });
  });

  if (liveRoute && !document.hidden) {
    var initialDelay = document.querySelector('[data-holo-mark="desktop"].spin')
      ? ACTIVE_INTERVAL_MS
      : IDLE_INTERVALS_MS[0];
    scheduleNextPoll(initialDelay);
  } else if (engineSummary && !document.hidden) {
    startEngineRefresh();
  }

  if (advancedBtn && captureSheet) {
    advancedBtn.addEventListener("click", function () {
      if (isCaptureOpen()) {
        closeCaptureSheet();
      } else {
        openCaptureSheet(dropUrl ? dropUrl.value : "");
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
    if (moreMenu && !moreMenu.hidden && !event.target.closest("#wp-more")) {
      closeMoreMenu(false);
    }
    if (mobMoreSheet && !mobMoreSheet.hidden && !event.target.closest("#wp-mob-more-sheet") && !event.target.closest("#wp-mob-more-toggle")) {
      closeMobMore(false);
    }
    if (capturePopover && !capturePopover.hidden && !event.target.closest("#wp-cap-wrap")) {
      hideCapturePopover();
    }
  });

  function isSingleHttpUrl(raw) {
    var trimmed = (raw || "").trim();
    if (!trimmed || /\s/.test(trimmed)) {
      return false;
    }
    return /^https?:\/\/[^\s]+$/i.test(trimmed);
  }

  function showCaptureNotice(label, linkHref, linkText) {
    if (!capturePopover) {
      return;
    }
    clearEl(capturePopover);
    var row = document.createElement("div");
    row.className = "wp-cap-notice";
    var msg = document.createElement("span");
    var strong = document.createElement("strong");
    strong.textContent = label;
    msg.appendChild(strong);
    row.appendChild(msg);

    var actions = document.createElement("span");
    actions.className = "wp-cap-notice-actions";
    if (linkHref && linkHref.charAt(0) === "/") {
      var a = document.createElement("a");
      a.href = linkHref;
      a.textContent = linkText || "Open page";
      actions.appendChild(a);
    }
    var dismiss = document.createElement("button");
    dismiss.type = "button";
    dismiss.className = "btn ghost sm";
    dismiss.textContent = "Dismiss";
    dismiss.addEventListener("click", hideCapturePopover);
    actions.appendChild(dismiss);
    row.appendChild(actions);

    capturePopover.appendChild(row);
    capturePopover.hidden = false;
  }

  var searchTimer = null;
  var searchAbort = null;

  function renderSearchHits(query, items) {
    if (!capturePopover) {
      return;
    }
    clearEl(capturePopover);
    var head = document.createElement("div");
    head.className = "wp-search-head";
    head.textContent = items.length ? "Library matches" : "No matching sources";
    capturePopover.appendChild(head);

    var list = document.createElement("div");
    list.className = "wp-search-list";
    for (var i = 0; i < items.length; i += 1) {
      var it = items[i];
      if (!it || typeof it.url !== "string" || it.url.charAt(0) !== "/") {
        continue;
      }
      var link = document.createElement("a");
      link.className = "wp-search-item";
      link.href = it.url;
      var titleEl = document.createElement("span");
      titleEl.textContent = it.title || it.url;
      var metaEl = document.createElement("span");
      metaEl.className = "wp-search-meta";
      metaEl.textContent = it.topic ? (it.topic + " · " + (it.status_label || "")) : (it.status_label || "");
      link.appendChild(titleEl);
      link.appendChild(metaEl);
      list.appendChild(link);
    }
    var allLink = document.createElement("a");
    allLink.className = "wp-search-item";
    allLink.href = "/library?q=" + encodeURIComponent(query);
    var allText = document.createElement("span");
    allText.textContent = "Search all in Library →";
    allLink.appendChild(allText);
    list.appendChild(allLink);

    capturePopover.appendChild(list);
    capturePopover.hidden = false;
  }

  function canUseConnect() {
    return Boolean(layout && layout.dataset.allowConnect === "1");
  }

  function containsHttpUrl(raw) {
    return /\bhttps?:\/\/\S+/i.test(raw || "");
  }

  if (dropUrl) {
    dropUrl.addEventListener("input", function () {
      if (searchTimer !== null) {
        clearTimeout(searchTimer);
        searchTimer = null;
      }
      if (searchAbort) {
        searchAbort.abort();
        searchAbort = null;
      }
      var val = dropUrl.value;
      var trimmed = val.trim();
      if (!trimmed || isSingleHttpUrl(trimmed)) {
        hideCapturePopover();
        return;
      }
      if (val.indexOf("\n") !== -1) {
        openCaptureSheet(val);
        return;
      }
      if (containsHttpUrl(val)) {
        hideCapturePopover();
        return;
      }
      if (!canUseConnect()) {
        hideCapturePopover();
        return;
      }
      searchTimer = setTimeout(function () {
        searchTimer = null;
        if (typeof window.fetch !== "function") {
          return;
        }
        var controller = typeof AbortController === "function" ? new AbortController() : null;
        searchAbort = controller;
        window.fetch("/search.json?q=" + encodeURIComponent(trimmed), {
          headers: { Accept: "application/json", "X-Holocron-Live": "1" },
          credentials: "same-origin",
          signal: controller ? controller.signal : undefined,
        }).then(function (resp) {
          if (resp.status === 401 || resp.status === 403 || resp.redirected) {
            handleSessionLoss();
            return null;
          }
          if (!resp.ok) {
            return null;
          }
          return resp.json();
        }).then(function (data) {
          if (!sessionLost && data && dropUrl.value.trim() === trimmed) {
            renderSearchHits(trimmed, Array.isArray(data.items) ? data.items : []);
          }
        }).catch(function () {
          // Ignore aborted or offline search requests.
        }).finally(function () {
          if (searchAbort === controller) {
            searchAbort = null;
          }
        });
      }, 180);
    });

    dropUrl.addEventListener("paste", function (event) {
      var text = (event.clipboardData && event.clipboardData.getData("text/plain")) || "";
      if (text.indexOf("\n") !== -1 && text.trim().length > 0) {
        event.preventDefault();
        openCaptureSheet(text);
      }
    });
  }

  // maxlength silently clips pasted text and counts UTF-16 code units. Match
  // Python's character counts and leave the original paste available to edit.
  document.querySelectorAll('form[action="/capture"], form[action="/capture/text"], form[action="/capture/post"]').forEach(function (form) {
    if (form === captureForm) {
      form.addEventListener("submit", function (event) {
        var raw = dropUrl ? dropUrl.value : "";
        var trimmed = raw.trim();
        if (!trimmed) {
          event.preventDefault();
          return;
        }
        if (raw.indexOf("\n") !== -1 || !isSingleHttpUrl(trimmed)) {
          event.preventDefault();
          openCaptureSheet(raw);
          return;
        }
        if (Array.from(trimmed).length > 2048) {
          event.preventDefault();
          showCaptureNotice("URL must be 2,048 characters or fewer.");
          return;
        }
        if (!canUseConnect() || typeof window.fetch !== "function" || !capturePopover) {
          return;
        }
        event.preventDefault();
        var body = new URLSearchParams();
        var csrfInput = form.elements.namedItem("csrf_token");
        if (csrfInput && csrfInput.value) {
          body.set("csrf_token", csrfInput.value);
        }
        body.set("intent", "review");
        body.set("url", trimmed);
        window.fetch("/capture", {
          method: "POST",
          headers: {
            "Content-Type": "application/x-www-form-urlencoded",
            Accept: "application/json",
            "X-Holocron-Live": "1",
          },
          credentials: "same-origin",
          body: body.toString(),
        }).then(function (resp) {
          if (resp.status === 401 || resp.status === 403 || resp.redirected) {
            handleSessionLoss();
            return null;
          }
          return resp.json().then(function (data) {
            return { ok: resp.ok, status: resp.status, data: data };
          });
        }).then(function (res) {
          if (!res || sessionLost) {
            return;
          }
          if (!res.ok) {
            showCaptureNotice((res.data && res.data.error) || "Could not capture URL.");
            return;
          }
          if (res.data && res.data.outcome === "duplicate") {
            showCaptureNotice("Already saved", res.data.url, "Open page");
          } else if (res.data && res.data.outcome === "saved") {
            if (dropUrl && dropUrl.value.trim() === trimmed) {
              dropUrl.value = "";
            }
            showCaptureNotice("Saved & queued", res.data.url, "Open page");
            if (liveRoute && !document.hidden) {
              pollLiveState(false);
            }
          }
        }).catch(function () {
          if (!sessionLost) {
            showCaptureNotice("Connection lost — try again.");
          }
        });
      });
      return;
    }
    var alert = document.createElement("p");
    alert.className = "warning capture-error";
    alert.setAttribute("role", "alert");
    alert.hidden = true;
    form.appendChild(alert);
    form.addEventListener("input", function () { alert.hidden = true; });
    form.addEventListener("submit", function (event) {
      function reject(message, field) {
        event.preventDefault();
        alert.textContent = message;
        alert.hidden = false;
        field.focus();
        alert.scrollIntoView({ block: "nearest" });
      }
      var fields = form.elements;
      var limits = {note: 4096, source_text: 40000, title: 300, attribution: 200, permalink: 2048};
      if (fields.source_text) limits.url = 2048;
      for (var name in limits) {
        var field = fields.namedItem(name);
        if (field && Array.from(field.value).length > limits[name]) {
          var label = {note: "Private note", source_text: "Source text", title: "Title",
                       attribution: "Attribution", permalink: "Post permalink", url: "Reference URL"}[name];
          return reject(label + " must be " + limits[name].toLocaleString("en-US") + " characters or fewer.", field);
        }
      }
      if (fields.intent && fields.intent.value === "links") {
        var count = form.querySelectorAll('input[name="link"]:checked').length;
        if (!count || count > 100) {
          return reject("Choose between 1 and 100 links.", form.querySelector('input[name="link"]'));
        }
      }
      if (fields.intent && fields.intent.value === "review") {
        var lines = fields.url.value.trim().split(/\n/).map(function (line) { return line.trim(); }).filter(Boolean);
        // The server classifies ambiguous lines and previews invalid entries alongside valid ones.
        if (Array.from(fields.url.value).length > 40000 &&
            !lines.every(function (line) { return /^https?:\/\/\S+$/i.test(line); })) {
          return reject("Source text must be 40,000 characters or fewer.", fields.url);
        }
        if (lines.length === 1 && /^https?:\/\/\S+$/i.test(lines[0]) && Array.from(lines[0]).length > 2048) {
          return reject("Each URL must be 2,048 characters or fewer.", fields.url);
        }
      }
    });
  });

  document.addEventListener("keydown", function (event) {
    if (event.isComposing) {
      return;
    }
    if (event.key === "Tab" && isCaptureOpen() && captureSheet) {
      var focusables = captureSheet.querySelectorAll('a[href], button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])');
      if (focusables.length > 0) {
        var first = focusables[0];
        var last = focusables[focusables.length - 1];
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }
      return;
    }
    if (event.key === "Escape") {
      if (isCaptureOpen()) {
        event.preventDefault();
        closeCaptureSheet();
        return;
      }
      if (moreMenu && !moreMenu.hidden) {
        event.preventDefault();
        closeMoreMenu(true);
        return;
      }
      if (mobMoreSheet && !mobMoreSheet.hidden) {
        event.preventDefault();
        closeMobMore(true);
        return;
      }
      if (capturePopover && !capturePopover.hidden) {
        event.preventDefault();
        hideCapturePopover();
        return;
      }
    }
  });
})();
