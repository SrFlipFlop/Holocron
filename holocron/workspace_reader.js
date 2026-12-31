(function () {
  "use strict";

  var WIDTH_KEY = "holocron:reader-width";
  var DEFAULT_WIDTH = 640;
  var MIN_WIDTH = 380;
  var MAX_RATIO = 0.94;
  var TWO_COL_WIDTH = 820;
  var DESKTOP_QUERY = "(min-width: 861px)";

  var overlay = document.getElementById("reader-overlay");
  var sheet = document.getElementById("reader-sheet");
  var resizer = document.getElementById("sheet-resizer");
  var fullLink = document.getElementById("reader-full-link");
  var bodyEl = document.getElementById("reader-body");

  if (!overlay || !sheet || !bodyEl) {
    return;
  }

  var state = {
    width: readWidth(),
    activeTab: "brief",
    activeData: null,
    activeItemId: null,
    lastPayloadJson: null,
    pendingDeferred: false,
    requestSeq: 0,
    trigger: null,
  };

  function isDesktop() {
    if (typeof window.matchMedia === "function") {
      return window.matchMedia(DESKTOP_QUERY).matches;
    }
    return window.innerWidth > 860;
  }

  function maxWidthPx() {
    return Math.max(MIN_WIDTH, Math.floor(window.innerWidth * MAX_RATIO));
  }

  function clampWidth(value) {
    var num = Number(value);
    if (!Number.isFinite(num)) {
      return DEFAULT_WIDTH;
    }
    return Math.round(Math.max(MIN_WIDTH, Math.min(maxWidthPx(), num)));
  }

  function readWidth() {
    try {
      var raw = window.localStorage.getItem(WIDTH_KEY);
      if (raw !== null && raw !== "") {
        var parsed = Number(raw);
        if (Number.isFinite(parsed) && parsed >= MIN_WIDTH) {
          return Math.round(parsed);
        }
      }
    } catch (_err) {
      // Ignore storage restrictions.
    }
    return DEFAULT_WIDTH;
  }

  function writeWidth(value) {
    try {
      window.localStorage.setItem(WIDTH_KEY, String(Math.round(value)));
    } catch (_err) {
      // Ignore storage restrictions.
    }
  }

  function applyWidth(value) {
    var clamped = clampWidth(value);
    state.width = clamped;
    if (isDesktop()) {
      sheet.style.setProperty("--sheet-width", clamped + "px");
      sheet.classList.toggle("two-col", clamped >= TWO_COL_WIDTH);
    } else {
      sheet.style.removeProperty("--sheet-width");
      sheet.classList.remove("two-col");
    }
    if (resizer) {
      resizer.setAttribute("aria-valuemin", String(MIN_WIDTH));
      resizer.setAttribute("aria-valuemax", String(maxWidthPx()));
      resizer.setAttribute("aria-valuenow", String(clamped));
    }
  }

  function isSafeHttpUrl(url) {
    return typeof url === "string" && /^https?:\/\//i.test(url);
  }

  function isSafeLocalUrl(url) {
    return typeof url === "string" && url.charAt(0) === "/" && url.charAt(1) !== "/";
  }

  function clear(node) {
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) {
      node.className = className;
    }
    if (text !== undefined && text !== null) {
      node.textContent = String(text);
    }
    return node;
  }

  function makePill(kind, label, withDot) {
    var pill = el("span", "pill " + kind);
    if (withDot) {
      var dot = el("span", "dot " + kind);
      dot.setAttribute("aria-hidden", "true");
      pill.appendChild(dot);
    }
    pill.appendChild(document.createTextNode(label));
    return pill;
  }

  function buildNotesSection(notes) {
    if (!notes || !notes.length) {
      return null;
    }
    var card = el("section", "note-card");
    card.setAttribute("aria-label", "Personal notes");
    card.appendChild(el("div", "note-card-label", "Your private note · never sent to AI"));
    for (var i = 0; i < notes.length; i += 1) {
      var entry = notes[i];
      var p = el("p", "note-card-text", entry.text || "");
      if (entry.origin_id && entry.origin_label) {
        p.appendChild(document.createTextNode(" "));
        var small = el("small", "muted", "(from ");
        var link = el("a", "", entry.origin_label);
        link.href = "/items/" + String(entry.origin_id);
        small.appendChild(link);
        small.appendChild(document.createTextNode(")"));
        p.appendChild(small);
      }
      card.appendChild(p);
    }
    return card;
  }

  function buildMetaRow(data) {
    var row = el("div", "reader-meta-row");
    row.appendChild(makePill(data.status || "working", data.status_label || "", true));
    if (data.topic) {
      if (isSafeLocalUrl(data.topic_url)) {
        var topicLink = el("a", "pill neutral reader-topic-link", data.topic);
        topicLink.href = data.topic_url;
        row.appendChild(topicLink);
      } else {
        row.appendChild(makePill("neutral", data.topic, false));
      }
    }
    if (data.coverage_label) {
      row.appendChild(makePill("neutral reader-coverage", data.coverage_label, false));
    }
    if (data.provenance === "owner-supplied") {
      row.appendChild(makePill("neutral", "Owner-supplied", false));
    }
    var metaParts = [];
    if (data.host) {
      metaParts.push(data.host);
    }
    if (data.read_time && data.status === "ready") {
      metaParts.push(data.read_time + " read");
    }
    if (metaParts.length) {
      row.appendChild(el("span", "muted", metaParts.join(" · ")));
    }
    if (isSafeHttpUrl(data.original_url)) {
      var orig = el("a", "btn ghost sm reader-original-link", "Open original ↗");
      orig.href = data.original_url;
      orig.target = "_blank";
      orig.rel = "noopener noreferrer";
      row.appendChild(orig);
    }
    return row;
  }

  function buildRetainedPassages(data) {
    var wrap = el("div", "reader-passages");
    if (!data.passages || !data.passages.length) {
      wrap.appendChild(el("p", "muted", "No retained readable passages are stored for this item yet."));
      return wrap;
    }
    for (var i = 0; i < data.passages.length; i += 1) {
      var passage = data.passages[i];
      var p = el("p", "reader-passage", passage.text || "");
      if (isSafeLocalUrl(passage.url)) {
        p.appendChild(document.createTextNode(" "));
        var a = el("a", "reader-passage-link", "Exact passage");
        a.href = passage.url;
        p.appendChild(a);
      }
      wrap.appendChild(p);
    }
    return wrap;
  }

  function buildTabContent(data, tabKey) {
    var panel = el("div", "digest-card reader-tabpanel");
    panel.id = "reader-tabpanel-" + tabKey;
    panel.setAttribute("role", "tabpanel");
    panel.setAttribute("aria-labelledby", "reader-tab-" + tabKey);

    if (tabKey === "brief") {
      panel.appendChild(el("div", "reader-panel-label", "In brief"));
      if (data.is_partial && data.coverage_note) {
        panel.appendChild(el("p", "muted reader-coverage-note", data.coverage_note));
      }
      panel.appendChild(el("p", "reader-summary-text", data.brief_summary || "No brief summary generated yet."));
      if (data.explanation_depth) {
        panel.appendChild(el("p", "muted reader-depth", "Depth: " + data.explanation_depth));
      }
    } else if (tabKey === "full") {
      panel.appendChild(el("div", "reader-panel-label", "Detailed explanation"));
      if (data.is_partial && data.coverage_note) {
        panel.appendChild(el("p", "muted reader-coverage-note", data.coverage_note));
      }
      panel.appendChild(el("p", "reader-detailed", data.detailed_summary || "No detailed explanation available."));
    } else {
      var label = "Retained text";
      if (data.coverage_label) {
        label += " · " + data.coverage_label;
      }
      panel.appendChild(el("div", "reader-panel-label", label));
      if (data.is_partial && data.coverage_note) {
        panel.appendChild(el("p", "muted reader-coverage-note", data.coverage_note));
      } else if (data.coverage_label) {
        panel.appendChild(
          el(
            "p",
            "muted reader-coverage-note",
            "Coverage: " + data.coverage_label + ". Explanations apply only to retained material."
          )
        );
      }
      panel.appendChild(buildRetainedPassages(data));
    }
    return panel;
  }

  function buildReadyView(data) {
    var layout = el("div", "reader-layout");
    var primary = el("div", "reader-primary");
    var secondary = el("div", "reader-secondary");

    var tabDefs = [
      { key: "brief", label: "Brief" },
      { key: "full", label: "Fuller" },
      { key: "original", label: "Retained Text" },
    ];
    var tabs = el("div", "seg-tabs");
    tabs.setAttribute("role", "tablist");
    tabs.setAttribute("aria-label", "Reading views");

    var panelHost = el("div", "reader-panel-host");

    function activateTab(nextKey) {
      state.activeTab = nextKey;
      var buttons = tabs.querySelectorAll("[data-rtab]");
      for (var i = 0; i < buttons.length; i += 1) {
        var btn = buttons[i];
        var isActive = btn.getAttribute("data-rtab") === nextKey;
        btn.classList.toggle("active", isActive);
        btn.setAttribute("aria-selected", isActive ? "true" : "false");
        btn.tabIndex = isActive ? 0 : -1;
      }
      clear(panelHost);
      panelHost.appendChild(buildTabContent(data, nextKey));
    }

    for (var t = 0; t < tabDefs.length; t += 1) {
      (function (def) {
        var btn = el("button", state.activeTab === def.key ? "active" : "", def.label);
        btn.type = "button";
        btn.id = "reader-tab-" + def.key;
        btn.setAttribute("role", "tab");
        btn.setAttribute("data-rtab", def.key);
        btn.setAttribute("aria-controls", "reader-tabpanel-" + def.key);
        btn.setAttribute("aria-selected", state.activeTab === def.key ? "true" : "false");
        btn.tabIndex = state.activeTab === def.key ? 0 : -1;
        btn.addEventListener("click", function () {
          activateTab(def.key);
        });
        tabs.appendChild(btn);
      })(tabDefs[t]);
    }

    tabs.addEventListener("keydown", function (event) {
      var index = Array.prototype.indexOf.call(tabs.children, event.target);
      if (index < 0) return;
      var count = tabDefs.length;
      switch (event.key) {
        case "ArrowRight": index = (index + 1) % count; break;
        case "ArrowLeft": index = (index + count - 1) % count; break;
        case "Home": index = 0; break;
        case "End": index = count - 1; break;
        default: return;
      }
      event.preventDefault();
      activateTab(tabDefs[index].key);
      tabs.children[index].focus();
    });
    primary.appendChild(tabs);
    primary.appendChild(panelHost);
    activateTab(state.activeTab);

    var notesSection = buildNotesSection(data.personal_notes);
    if (notesSection) {
      primary.appendChild(notesSection);
    }

    secondary.appendChild(el("div", "reader-section-label", "Key takeaways & evidence"));
    if (data.takeaways && data.takeaways.length) {
      for (var k = 0; k < data.takeaways.length; k += 1) {
        var tk = data.takeaways[k];
        var kind = String(tk.kind || "claim").toLowerCase();
        var item = el("div", "takeaway-item");
        item.appendChild(el("div", "takeaway-kind " + kind, tk.kind_label || kind));
        item.appendChild(el("div", "takeaway-text", tk.text || ""));
        if (tk.passage_text) {
          var q = el("blockquote", "takeaway-quote", tk.passage_text);
          if (isSafeLocalUrl(tk.passage_url)) {
            q.appendChild(document.createTextNode(" "));
            var qLink = el("a", "reader-passage-link", "Source passage");
            qLink.href = tk.passage_url;
            q.appendChild(qLink);
          }
          item.appendChild(q);
        }
        secondary.appendChild(item);
      }
    } else {
      secondary.appendChild(el("p", "muted", "No takeaways recorded for this source yet."));
    }

    if (data.claims && data.claims.length) {
      secondary.appendChild(el("div", "reader-section-label reader-claims-heading", "Supporting passages"));
      for (var c = 0; c < data.claims.length; c += 1) {
        var claim = data.claims[c];
        var cItem = el("div", "takeaway-item reader-claim-item");
        cItem.appendChild(el("div", "takeaway-text", claim.text || ""));
        if (claim.passage_text && isSafeLocalUrl(claim.passage_url)) {
          var cq = el("blockquote", "takeaway-quote", claim.passage_text);
          cq.appendChild(document.createTextNode(" "));
          var cLink = el("a", "reader-passage-link", "Exact passage");
          cLink.href = claim.passage_url;
          cq.appendChild(cLink);
          cItem.appendChild(cq);
        } else {
          cItem.appendChild(el("p", "warning reader-missing-passage", "Unsupported: passage missing"));
        }
        secondary.appendChild(cItem);
      }
    }

    if (isSafeLocalUrl(data.proposal_url)) {
      var propWrap = el("div", "reader-footer-links");
      var propLink = el("a", "btn sm", "Review proposal →");
      propLink.href = data.proposal_url;
      propWrap.appendChild(propLink);
      secondary.appendChild(propWrap);
    }

    layout.appendChild(primary);
    layout.appendChild(secondary);
    return layout;
  }

  var borrowedCard = null;
  var cardSlot = null;

  function restoreCard() {
    if (borrowedCard) {
      cardSlot.replaceWith(borrowedCard);
      borrowedCard = cardSlot = null;
    }
  }

  function buildNonReadyView(data) {
    var wrap = el("div", "reader-single");
    var card = el("div", data.status === "blocked" ? "digest-card reader-blocked-card" : "digest-card");
    var unblock = document.getElementById("smart-unblock-" + data.id);
    if (data.status === "blocked" && unblock) {
      cardSlot = document.createElement("div");
      cardSlot.style.height = unblock.offsetHeight + "px";
      unblock.replaceWith(cardSlot);
      borrowedCard = card = unblock;
    } else if (data.status === "blocked") {
      card.appendChild(el("div", "reader-panel-label reader-gold-label", "Needs 5s fix"));
      card.appendChild(el("p", "reader-summary-text", data.blocker_summary || "Open this item to finish acquisition."));
      var actions = el("div", "reader-action-row");
      if (isSafeHttpUrl(data.original_url)) {
        var openOrig = el("a", "btn sm", "Open original ↗");
        openOrig.href = data.original_url;
        openOrig.target = "_blank";
        openOrig.rel = "noopener noreferrer";
        actions.appendChild(openOrig);
      }
      if (isSafeLocalUrl(data.recover_url)) {
        var rec = el(
          "a",
          "btn primary sm",
          data.has_recovery_draft ? "Continue recovery draft →" : "Open guided recovery →"
        );
        rec.href = data.recover_url;
        actions.appendChild(rec);
      }
      card.appendChild(actions);
    } else if (data.status === "resolved") {
      card.appendChild(el("div", "reader-panel-label", "Resolved"));
      var msg = el("p", "reader-summary-text", "This capture is linked to a direct source item.");
      card.appendChild(msg);
      if (data.resolved_target && isSafeLocalUrl(data.resolved_target.url)) {
        var targetLink = el("a", "btn primary sm", data.resolved_target.title || "Open direct source →");
        targetLink.href = data.resolved_target.url;
        card.appendChild(targetLink);
      }
    } else {
      card.appendChild(el("div", "reader-panel-label", data.status === "working" ? "Working in background" : data.status_label));
      card.appendChild(el("p", "reader-summary-text", data.working_summary || "Waiting for analysis in the background…"));
    }
    wrap.appendChild(card);

    if (data.passages && data.passages.length) {
      var retCard = el("div", "digest-card");
      retCard.appendChild(el("div", "reader-panel-label", "Retained text" + (data.coverage_label ? " · " + data.coverage_label : "")));
      if (data.is_partial && data.coverage_note) {
        retCard.appendChild(el("p", "muted reader-coverage-note", data.coverage_note));
      }
      retCard.appendChild(buildRetainedPassages(data));
      wrap.appendChild(retCard);
    }

    var notesSection = buildNotesSection(data.personal_notes);
    if (notesSection) {
      wrap.appendChild(notesSection);
    }
    return wrap;
  }

  function hasActiveBorrowedDraft() {
    if (!borrowedCard || !bodyEl.contains(borrowedCard)) {
      return false;
    }
    if (borrowedCard.querySelector('[data-su-form][data-su-dirty="1"]')) {
      return true;
    }
    if (borrowedCard.contains(document.activeElement)) {
      return true;
    }
    var inputs = borrowedCard.querySelectorAll("input, textarea, select");
    for (var i = 0; i < inputs.length; i += 1) {
      var input = inputs[i];
      if (input.type === "hidden") {
        continue;
      }
      if (input.tagName.toLowerCase() === "select") {
        for (var j = 0; j < input.options.length; j += 1) {
          if (input.options[j].selected !== input.options[j].defaultSelected) {
            return true;
          }
        }
      } else if (input.type === "checkbox" || input.type === "radio") {
        if (input.checked !== input.defaultChecked) {
          return true;
        }
      } else if (input.value !== input.defaultValue) {
        return true;
      }
    }
    return false;
  }

  function handleAuthFailure(resp) {
    if (resp.status === 401 || resp.status === 403) {
      if (typeof window.__holocronHandleSessionLoss === "function") {
        window.__holocronHandleSessionLoss();
      }
      return true;
    }
    return false;
  }

  function captureReaderFocus() {
    var activeEl = document.activeElement;
    if (!activeEl || !bodyEl.contains(activeEl) || typeof activeEl.getAttribute !== "function") {
      return null;
    }
    var tabKey = activeEl.getAttribute("data-rtab");
    if (tabKey) {
      return { kind: "tab", value: tabKey };
    }
    if (activeEl.id) {
      return { kind: "id", value: activeEl.id };
    }
    var href = activeEl.getAttribute("href");
    if (href) {
      return { kind: "href", value: href };
    }
    return null;
  }

  function restoreReaderFocus(key) {
    if (!key) {
      return;
    }
    var target = null;
    if (key.kind === "tab") {
      target = bodyEl.querySelector('[data-rtab="' + key.value + '"]');
    } else if (key.kind === "id") {
      target = document.getElementById(key.value);
    } else if (key.kind === "href") {
      var links = bodyEl.querySelectorAll("a[href]");
      for (var i = 0; i < links.length; i += 1) {
        if (links[i].getAttribute("href") === key.value) {
          target = links[i];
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

  function renderPayload(data, options) {
    var preservePosition = Boolean(options && options.preservePosition);
    function removeStaleBanner(bannerEl) {
      bannerEl.remove();
      var summaryEl = unblockCard.querySelector(".su-summary");
      if (summaryEl) {
        summaryEl.textContent = data.blocker_summary || "Source status changed. Reload for details.";
      }
    }
    // An older page may still offer personal host approval or a larger retry after status changed.
    var unblockCard = document.getElementById("smart-unblock-" + data.id);
    var banner = unblockCard && unblockCard.querySelector(".su-approve-banner:not(.su-larger-download-banner)");
    var hostInput = banner && banner.querySelector('input[name="host"]');
    if (hostInput && hostInput.value !== data.approvable_host) {
      removeStaleBanner(banner);
    }
    var largerBanner = unblockCard && unblockCard.querySelector(".su-larger-download-banner");
    if (largerBanner && (!data.larger_download || !data.larger_download.eligible) && largerBanner.querySelector("form[data-larger-download-form]")) {
      removeStaleBanner(largerBanner);
    }
    if (preservePosition && hasActiveBorrowedDraft()) {
      state.pendingDeferred = true;
      return;
    }
    state.pendingDeferred = false;
    var savedPostStates = {};
    if (preservePosition) {
      bodyEl.querySelectorAll("details[data-post-key]").forEach(function (node) {
        savedPostStates[node.getAttribute("data-post-key")] = node.open;
      });
    }
    state.lastPayloadJson = JSON.stringify(data);
    state.activeData = data;
    var savedScroll = preservePosition ? sheet.scrollTop : 0;
    var focusKey = preservePosition ? captureReaderFocus() : null;
    if (preservePosition && borrowedCard && bodyEl.contains(borrowedCard)) {
      restoreCard();
    }
    clear(bodyEl);
    bodyEl.appendChild(buildMetaRow(data));
    (data.pasted_posts || []).forEach(function (post, idx) {
      var details = el("details", "reader-panel");
      var postKey = post.permalink || (post.label + ":" + idx);
      details.setAttribute("data-post-key", postKey);
      if (preservePosition && Object.prototype.hasOwnProperty.call(savedPostStates, postKey)) {
        details.open = Boolean(savedPostStates[postKey]);
      }
      details.appendChild(el("summary", "", post.label));
      details.appendChild(el("p", "muted", [post.title, post.attribution, post.permalink].filter(Boolean).join(" · ")));
      details.appendChild(el("blockquote", "", post.commentary));
      if (post.related_id) {
        var related = el("a", "", "Open related source item");
        related.href = "/items/" + post.related_id;
        details.appendChild(related);
      }
      bodyEl.appendChild(details);
    });
    (data.discovery_contexts || []).forEach(function (dctx, idx) {
      var dDetails = el("details", "reader-panel");
      var dKey = "discovery:" + (dctx.origin_id || idx);
      dDetails.setAttribute("data-post-key", dKey);
      if (preservePosition && Object.prototype.hasOwnProperty.call(savedPostStates, dKey)) {
        dDetails.open = Boolean(savedPostStates[dKey]);
      }
      var isIntermediary = dctx.context_kind === "intermediary";
      var summaryLabel = isIntermediary
        ? "Discovery context · Intermediary · " + (dctx.title || dctx.platform || "Summary page")
        : "Discovery context · " + (dctx.author ? dctx.author + " on " + dctx.platform : (dctx.platform || "Social post"));
      dDetails.appendChild(el("summary", "", summaryLabel));
      var metaParts = [dctx.platform, dctx.observed_at ? "Observed " + dctx.observed_at.slice(0, 10) : ""].filter(Boolean);
      if (metaParts.length) {
        dDetails.appendChild(el("p", "muted", metaParts.join(" · ")));
      }
      dDetails.appendChild(
        el(
          "p",
          "muted",
          isIntermediary
            ? "Attributed to the intermediary page — separate from underlying source claims."
            : "Attributed to the social post — separate from underlying source claims."
        )
      );
      if (isSafeHttpUrl(dctx.origin_url)) {
        var origLink = el("a", "", dctx.origin_url);
        origLink.href = dctx.origin_url;
        origLink.target = "_blank";
        origLink.rel = "noopener noreferrer";
        var linkWrap = el("p", "");
        linkWrap.appendChild(origLink);
        dDetails.appendChild(linkWrap);
      }
      if (dctx.excerpt) {
        dDetails.appendChild(el("blockquote", "", dctx.excerpt));
      }
      var itemRef = el("a", "", "Open discovery encounter →");
      itemRef.href = "/items/" + dctx.origin_id;
      dDetails.appendChild(itemRef);
      bodyEl.appendChild(dDetails);
    });
    if (data.primary_source_suggestion && isSafeHttpUrl(data.primary_source_suggestion.url)) {
      var psBox = el("div", "digest-card");
      psBox.appendChild(el("div", "reader-panel-label", "Original source detected"));
      psBox.appendChild(
        el(
          "p",
          "reader-summary-text",
          "This page appears to summarize " + data.primary_source_suggestion.url +
            " (confidence: " + (data.primary_source_suggestion.confidence || "medium") + "). " +
            (data.primary_source_suggestion.reason || "")
        )
      );
      var openItemLink = el("a", "btn primary sm", "Open item to follow original source →");
      openItemLink.href = data.item_url || ("/items/" + data.id);
      psBox.appendChild(openItemLink);
      bodyEl.appendChild(psBox);
    }
    var titleEl = el("h2", "reader-title", data.title || "Source item");
    titleEl.id = "reader-title";
    bodyEl.appendChild(titleEl);
    if (data.publisher || data.published_at || data.observed_at) {
      var byParts = [];
      if (data.publisher) {
        byParts.push(data.publisher);
      }
      if (data.published_at) {
        byParts.push(data.published_at);
      }
      if (data.observed_at) {
        byParts.push("Observed " + data.observed_at.slice(0, 10));
      }
      bodyEl.appendChild(el("p", "muted reader-byline", byParts.join(" · ")));
    }
    if (data.status === "ready") {
      bodyEl.appendChild(buildReadyView(data));
    } else {
      bodyEl.appendChild(buildNonReadyView(data));
    }
    if (preservePosition) {
      sheet.scrollTop = savedScroll;
      restoreReaderFocus(focusKey);
    } else {
      sheet.scrollTop = 0;
    }
  }

  function renderError(itemId, message) {
    clear(bodyEl);
    var titleEl = el("h2", "reader-title", "Could not load reader");
    titleEl.id = "reader-title";
    bodyEl.appendChild(titleEl);
    var card = el("div", "digest-card");
    card.appendChild(el("p", "reader-summary-text", message));
    var fallback = el("a", "btn primary sm", "Open standalone page →");
    fallback.href = "/items/" + String(itemId);
    card.appendChild(fallback);
    bodyEl.appendChild(card);
  }

  function openReader(itemId, trigger) {
    restoreCard();
    state.trigger = trigger || document.activeElement;
    state.activeTab = "brief";
    state.activeItemId = String(itemId);
    state.lastPayloadJson = null;
    state.pendingDeferred = false;
    state.requestSeq += 1;
    var seq = state.requestSeq;
    applyWidth(state.width);

    if (fullLink) {
      fullLink.href = "/items/" + String(itemId);
    }

    clear(bodyEl);
    var loadingTitle = el("h2", "reader-title", "Loading source…");
    loadingTitle.id = "reader-title";
    bodyEl.appendChild(loadingTitle);
    bodyEl.appendChild(el("p", "muted", "Reading retained content and takeaways."));

    overlay.hidden = false;
    document.body.classList.add("reader-open");

    var closeBtn = overlay.querySelector("[data-close-reader]");
    if (closeBtn && typeof closeBtn.focus === "function") {
      closeBtn.focus({ preventScroll: true });
    }

    fetch("/items/" + encodeURIComponent(String(itemId)) + "/reader", {
      credentials: "same-origin",
      cache: "no-store",
      headers: { Accept: "application/json", "X-Holocron-Live": "1" },
    })
      .then(function (resp) {
        if (handleAuthFailure(resp)) {
          return null;
        }
        if (!resp.ok) {
          throw new Error("HTTP " + resp.status);
        }
        return resp.json();
      })
      .then(function (data) {
        if (!data || seq !== state.requestSeq || overlay.hidden) {
          return;
        }
        renderPayload(data);
      })
      .catch(function () {
        if (seq !== state.requestSeq || overlay.hidden) {
          return;
        }
        renderError(itemId, "Unable to load this item inline. Open the standalone page instead.");
      });
  }

  function closeReader() {
    if (overlay.hidden) {
      return;
    }
    state.requestSeq += 1;
    state.activeItemId = null;
    state.lastPayloadJson = null;
    state.pendingDeferred = false;
    restoreCard();
    overlay.hidden = true;
    document.body.classList.remove("reader-open");
    document.body.classList.remove("resizing-sheet");
    if (state.trigger && typeof state.trigger.focus === "function") {
      try {
        state.trigger.focus({ preventScroll: true });
      } catch (_err) {
        state.trigger.focus();
      }
    }
    state.trigger = null;
  }

  function refreshOpenReader() {
    if (overlay.hidden || !state.activeItemId) {
      return Promise.resolve(true);
    }
    var itemId = state.activeItemId;
    var seq = state.requestSeq;
    return fetch("/items/" + encodeURIComponent(String(itemId)) + "/reader", {
      credentials: "same-origin",
      cache: "no-store",
      headers: { Accept: "application/json", "X-Holocron-Live": "1" },
    })
      .then(function (resp) {
        if (handleAuthFailure(resp)) {
          return { ok: true, data: null };
        }
        if (!resp.ok) {
          return { ok: false, data: null };
        }
        return resp.json().then(function (data) {
          return { ok: true, data: data };
        });
      })
      .then(function (result) {
        if (!result.ok) {
          return false;
        }
        var data = result.data;
        if (!data || seq !== state.requestSeq || overlay.hidden || state.activeItemId !== itemId) {
          return true;
        }
        var serialized = JSON.stringify(data);
        if (serialized === state.lastPayloadJson) {
          state.pendingDeferred = false;
          return true;
        }
        renderPayload(data, { preservePosition: true });
        return true;
      })
      .catch(function () {
        return false;
      });
  }

  function clearForSessionLoss() {
    state.requestSeq += 1;
    borrowedCard = null;
    cardSlot = null;
    clear(bodyEl);
    state.activeData = null;
    state.activeItemId = null;
    state.lastPayloadJson = null;
    state.pendingDeferred = false;
    state.trigger = null;
    overlay.hidden = true;
    document.body.classList.remove("reader-open");
    document.body.classList.remove("resizing-sheet");
  }

  window.__holocronReaderLive = {
    getOpenItemId: function () {
      return (!overlay.hidden && state.activeItemId) ? state.activeItemId : null;
    },
    hasPendingUpdate: function () {
      return Boolean(!overlay.hidden && state.activeItemId && state.pendingDeferred);
    },
    refresh: refreshOpenReader,
    clearForSessionLoss: clearForSessionLoss,
  };

  // Drag-resize on desktop left edge.
  var drag = null;
  if (resizer) {
    resizer.addEventListener("pointerdown", function (event) {
      if (event.button !== 0 || !isDesktop()) {
        return;
      }
      event.preventDefault();
      var currentRect = sheet.getBoundingClientRect();
      drag = {
        startX: event.clientX,
        startWidth: currentRect.width || state.width,
        moved: false,
      };
      try {
        resizer.setPointerCapture(event.pointerId);
      } catch (_err) {
        // Ignore if pointer capture is unavailable.
      }
      document.body.classList.add("resizing-sheet");
    });

    resizer.addEventListener("dblclick", function (event) {
      if (!isDesktop()) {
        return;
      }
      event.preventDefault();
      applyWidth(DEFAULT_WIDTH);
      writeWidth(DEFAULT_WIDTH);
    });

    resizer.addEventListener("keydown", function (event) {
      if (!isDesktop()) {
        return;
      }
      if (event.key === "ArrowLeft") {
        event.preventDefault();
        applyWidth(state.width + 40);
        writeWidth(state.width);
      } else if (event.key === "ArrowRight") {
        event.preventDefault();
        applyWidth(state.width - 40);
        writeWidth(state.width);
      } else if (event.key === "Home" || event.key === "0") {
        event.preventDefault();
        applyWidth(DEFAULT_WIDTH);
        writeWidth(DEFAULT_WIDTH);
      }
    });
  }

  window.addEventListener("pointermove", function (event) {
    if (!drag) {
      return;
    }
    var nextWidth = drag.startWidth + (drag.startX - event.clientX);
    drag.moved = true;
    applyWidth(nextWidth);
  });

  function finishDrag() {
    if (!drag) {
      return;
    }
    var moved = drag.moved;
    drag = null;
    document.body.classList.remove("resizing-sheet");
    if (moved) {
      writeWidth(state.width);
    }
  }

  window.addEventListener("pointerup", finishDrag);
  window.addEventListener("pointercancel", finishDrag);
  window.addEventListener("resize", function () {
    applyWidth(state.width);
  });

  overlay.addEventListener("click", function (event) {
    if (event.target === overlay) {
      closeReader();
      return;
    }
    var closeTarget = event.target && typeof event.target.closest === "function"
      ? event.target.closest("[data-close-reader]")
      : null;
    if (closeTarget) {
      event.preventDefault();
      closeReader();
    }
  });

  document.addEventListener("click", function (event) {
    if (event.defaultPrevented || event.button !== 0) {
      return;
    }
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) {
      return;
    }
    var target = event.target;
    if (!target || typeof target.closest !== "function") {
      return;
    }
    var card = target.closest(".bento-card[data-item-id]");
    if (!card) {
      return;
    }
    var link = target.closest("a");
    if (link && !link.hasAttribute("data-open-reader")) {
      return;
    }
    var rawId = card.getAttribute("data-item-id");
    if (!rawId || !/^\d+$/.test(rawId)) {
      return;
    }
    event.preventDefault();
    var trigger = card.querySelector("[data-open-reader]") || card;
    openReader(rawId, trigger);
  });

  document.addEventListener("keydown", function (event) {
    if (event.isComposing) {
      return;
    }
    if (event.key === "Escape" && !overlay.hidden) {
      event.preventDefault();
      closeReader();
    }
  });

  applyWidth(state.width);
})();
