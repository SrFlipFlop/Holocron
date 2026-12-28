(function () {
  "use strict";

  var MAX_TEXT_CHARS = 40000;
  var MAX_NOTE_CHARS = 4096;
  var MAX_BATCH_URLS = 100;
  var URL_TOKEN_RE = /https?:\/\/[^\s<>"'`]+/gi;
  var TRAILING_PUNCT = ".,;:!?'\"`>\u2026\u201d\u2019";
  var PAIRED_CLOSERS = { ")": "(", "]": "[", "}": "{" };
  var SHORTENER_HOSTS = {
    "lnkd.in": true,
    "t.co": true,
    "bit.ly": true,
    "tinyurl.com": true,
    "ow.ly": true,
    "buff.ly": true,
    "dlvr.it": true,
    "ift.tt": true,
    "rb.gy": true,
    "shorturl.at": true,
    "goo.gl": true
  };

  function hasConnectSrc() {
    return Boolean(
      document.querySelector(
        'script[src="/assets/workspace-reader.js"], script[src="/assets/smart-unblock.js"], script[src="/assets/recovery-draft.js"]'
      )
    );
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

  function getCsrfToken() {
    var input = document.querySelector('form[method="post"] input[name="csrf_token"], input[name="csrf_token"]');
    return input ? input.value : "";
  }

  function appendCsrf(form) {
    var token = getCsrfToken();
    if (!token) {
      return;
    }
    var hidden = document.createElement("input");
    hidden.type = "hidden";
    hidden.name = "csrf_token";
    hidden.value = token;
    form.appendChild(hidden);
  }

  function isPrivateIp(host) {
    var h = host.toLowerCase();
    if (h === "localhost" || h.endsWith(".localhost") || h.endsWith(".local")) {
      return true;
    }
    if (h === "0.0.0.0" || h === "::1" || h === "[::1]") {
      return true;
    }
    var ipv4 = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(h);
    if (ipv4) {
      var a = Number(ipv4[1]);
      var b = Number(ipv4[2]);
      if (a === 10 || a === 127 || a === 0) return true;
      if (a === 169 && b === 254) return true;
      if (a === 192 && b === 168) return true;
      if (a === 172 && b >= 16 && b <= 31) return true;
      if (a === 100 && b >= 64 && b <= 127) return true;
    }
    return false;
  }

  function parsePublicUrl(raw) {
    if (!raw || raw.length > 2048 || /[\s\x00-\x1f\x7f]/.test(raw)) {
      return null;
    }
    try {
      var u = new URL(raw);
      if (u.protocol !== "http:" && u.protocol !== "https:") return null;
      if (u.username || u.password) return null;
      var host = (u.hostname || "").toLowerCase().replace(/\.+$/, "");
      if (!host || isPrivateIp(host)) return null;
      if (host.indexOf(":") === -1 && (host.indexOf(".") === -1 || host.split(".").some(function (p) { return !p; }))) {
        return null;
      }
      if (u.port === "0") return null;
      u.hash = "";
      return u.toString();
    } catch (_err) {
      return null;
    }
  }

  function trimUrlToken(token) {
    if (!token) return "";
    var counts = { "(": 0, ")": 0, "[": 0, "]": 0, "{": 0, "}": 0 };
    for (var i = 0; i < token.length; i += 1) {
      var c = token.charAt(i);
      if (counts[c] !== undefined) counts[c] += 1;
    }
    var end = token.length;
    while (end > 0) {
      var last = token.charAt(end - 1);
      if (TRAILING_PUNCT.indexOf(last) !== -1) {
        end -= 1;
        continue;
      }
      var opener = PAIRED_CLOSERS[last];
      if (opener && counts[last] > counts[opener]) {
        counts[last] -= 1;
        end -= 1;
        continue;
      }
      break;
    }
    return token.slice(0, end);
  }

  function isSocialPermalink(urlStr) {
    try {
      var u = new URL(urlStr);
      var host = (u.hostname || "").toLowerCase().replace(/\.+$/, "");
      var path = (u.pathname || "").toLowerCase();
      if (host === "linkedin.com" || host === "www.linkedin.com") {
        return path.indexOf("/posts/") === 0 || path.indexOf("/feed/update/") === 0;
      }
      if (
        host === "x.com" || host === "www.x.com" || host === "mobile.x.com" ||
        host === "twitter.com" || host === "www.twitter.com" || host === "mobile.twitter.com"
      ) {
        return /^\/[^/]+\/status\/\d+/.test(path);
      }
      return false;
    } catch (_err) {
      return false;
    }
  }

  function platformName(urlStr) {
    try {
      var host = (new URL(urlStr).hostname || "").toLowerCase().replace(/\.+$/, "");
      if (host.indexOf("linkedin") !== -1 || host === "lnkd.in") return "LinkedIn";
      if (host === "x.com" || host.endsWith(".x.com") || host === "twitter.com" || host.endsWith(".twitter.com")) {
        return "X";
      }
    } catch (_err) {
      // Ignore invalid URL.
    }
    return "Social";
  }

  function extractEmbeddedUrls(text) {
    var found = [];
    var seen = {};
    URL_TOKEN_RE.lastIndex = 0;
    var match;
    while ((match = URL_TOKEN_RE.exec(text)) !== null) {
      var cleaned = trimUrlToken(match[0]);
      var canon = parsePublicUrl(cleaned);
      if (!canon || seen[canon]) continue;
      seen[canon] = true;
      var host = "";
      try {
        host = new URL(canon).hostname.toLowerCase().replace(/\.+$/, "");
      } catch (_err) {
        host = "";
      }
      found.push({
        raw: cleaned,
        canonical: canon,
        host: host,
        is_social_permalink: isSocialPermalink(canon),
        is_shortener: Boolean(SHORTENER_HOSTS[host]),
        existing_item_id: null,
        existing_title: ""
      });
    }
    return found;
  }

  function looksLikeUrlAttempt(line) {
    if (/\s/.test(line)) return false;
    var low = line.toLowerCase();
    return (
      low.indexOf("http://") === 0 ||
      low.indexOf("https://") === 0 ||
      low.indexOf("ftp://") === 0 ||
      low.indexOf("file://") === 0 ||
      low.indexOf("javascript:") === 0 ||
      low.indexOf("data:") === 0 ||
      low.indexOf("www.") === 0 ||
      low.indexOf("://") !== -1
    );
  }

  function classifyLocal(rawText, noteText) {
    var charCount = rawText.length;
    var noteLen = (noteText || "").length;
    var noteTooLong = noteLen > MAX_NOTE_CHARS;
    if (charCount > MAX_TEXT_CHARS) {
      return {
        kind: "too_long",
        char_count: charCount,
        max_chars: MAX_TEXT_CHARS,
        note_char_count: noteLen,
        max_note_chars: MAX_NOTE_CHARS,
        note_too_long: noteTooLong,
        error: "Submitted input is " + charCount.toLocaleString() + " characters, exceeding the " +
          MAX_TEXT_CHARS.toLocaleString() + "-character limit. Nothing was clipped or saved.",
        lines: [],
        counts: { new: 0, duplicate: 0, invalid: 0, total: 0 },
        embedded_urls: [],
        suggested_title: "",
        suggested_reference_url: "",
        suggested_platform: ""
      };
    }

    var rawLines = rawText
      .replace(/\r\n/g, "\n")
      .replace(/\r/g, "\n")
      .split("\n")
      .map(function (l) { return l.trim(); })
      .filter(function (l) { return l.length > 0; });

    if (!rawLines.length) {
      return {
        kind: "empty",
        char_count: charCount,
        max_chars: MAX_TEXT_CHARS,
        note_char_count: noteLen,
        max_note_chars: MAX_NOTE_CHARS,
        note_too_long: noteTooLong,
        error: "Enter a public HTTP or HTTPS URL (one per line, up to 2048 characters each).",
        lines: [],
        counts: { new: 0, duplicate: 0, invalid: 0, total: 0 },
        embedded_urls: [],
        suggested_title: "",
        suggested_reference_url: "",
        suggested_platform: ""
      };
    }

    var lines = [];
    var seen = {};
    var validCount = 0;
    var invalidCount = 0;
    var dupCount = 0;
    var newCount = 0;
    for (var i = 0; i < rawLines.length; i += 1) {
      var line = rawLines[i];
      var canon = parsePublicUrl(line);
      if (canon) {
        validCount += 1;
        if (seen[canon]) {
          dupCount += 1;
          lines.push({ ordinal: i + 1, raw: line, canonical: canon, status: "duplicate_in_batch", existing_item_id: null, existing_title: "", error: "Duplicate of an earlier line in this batch." });
        } else {
          newCount += 1;
          lines.push({ ordinal: i + 1, raw: line, canonical: canon, status: "new", existing_item_id: null, existing_title: "", error: "" });
        }
        seen[canon] = true;
      } else {
        invalidCount += 1;
        lines.push({ ordinal: i + 1, raw: line, canonical: null, status: "invalid", existing_item_id: null, existing_title: "", error: "Enter a public HTTP or HTTPS URL (up to 2048 characters)." });
      }
    }

    var embedded = extractEmbeddedUrls(rawText);
    var firstPermalink = "";
    var firstPlatform = "";
    for (var j = 0; j < embedded.length; j += 1) {
      if (embedded[j].is_social_permalink) {
        firstPermalink = embedded[j].canonical;
        firstPlatform = platformName(firstPermalink);
        break;
      }
    }

    var kind;
    var error = "";
    if (rawLines.length > MAX_BATCH_URLS && (validCount > 0 || rawLines.every(looksLikeUrlAttempt))) {
      kind = "too_many_lines";
      error = "Submitted " + rawLines.length + " lines, exceeding the " + MAX_BATCH_URLS + "-URL batch limit. Nothing was clipped or saved.";
    } else if (validCount === 1 && invalidCount === 0) {
      kind = "single_url";
    } else if (validCount > 1 && invalidCount === 0) {
      kind = "url_batch";
    } else if (validCount > 0 && invalidCount > 0) {
      kind = "mixed_batch";
    } else if (rawLines.length === 1 && !/\s/.test(rawLines[0]) && embedded.length === 0) {
      kind = "invalid_single";
      error = lines[0].error;
    } else if (embedded.length > 0) {
      kind = "prose_with_urls";
      error = "Choose whether to save the detected link(s) or the pasted source text.";
    } else if (rawLines.some(function (l) { return /\s/.test(l); }) && !rawLines.every(looksLikeUrlAttempt)) {
      kind = "prose_plain";
    } else {
      kind = "all_invalid";
      error = "No source items were saved. Enter one public HTTP or HTTPS URL per line.";
    }

    if (noteTooLong) {
      var noteErr = "Private note is " + noteLen.toLocaleString() + " characters, exceeding the " + MAX_NOTE_CHARS.toLocaleString() + "-character limit.";
      error = error ? error + " " + noteErr : noteErr;
    }

    return {
      kind: kind,
      char_count: charCount,
      max_chars: MAX_TEXT_CHARS,
      note_char_count: noteLen,
      max_note_chars: MAX_NOTE_CHARS,
      note_too_long: noteTooLong,
      error: error,
      lines: lines,
      counts: { new: newCount, duplicate: dupCount, invalid: invalidCount, total: rawLines.length },
      embedded_urls: embedded,
      suggested_title: rawLines[0].slice(0, 120),
      suggested_reference_url: firstPermalink,
      suggested_platform: firstPlatform
    };
  }

  function updateMeter(meter, textVal, noteVal) {
    if (!meter) return;
    var tLen = (textVal || "").length;
    var nLen = (noteVal || "").length;
    var overText = tLen > MAX_TEXT_CHARS;
    var overNote = nLen > MAX_NOTE_CHARS;
    if (!tLen && !nLen) {
      meter.textContent = "";
      meter.className = "capture-char-meter";
      return;
    }
    var parts = [tLen.toLocaleString() + " / " + MAX_TEXT_CHARS.toLocaleString() + " chars"];
    if (nLen > 0) {
      parts.push("note " + nLen.toLocaleString() + " / " + MAX_NOTE_CHARS.toLocaleString());
    }
    if (overText || overNote) {
      parts.push("Over limit — nothing will be clipped or saved.");
      meter.className = "capture-char-meter warning";
    } else {
      meter.className = "capture-char-meter muted";
    }
    meter.textContent = parts.join(" · ");
  }

  var captureSheet = document.getElementById("capture-sheet");
  var captureCard = captureSheet ? captureSheet.querySelector(".modal-card") : null;
  var baseForm = captureSheet ? captureSheet.querySelector('form[action="/capture"]') : null;
  var titleEl = document.getElementById("capture-sheet-title");
  var subtitleEl = captureCard ? captureCard.querySelector(".modal-head .muted") : null;
  var mobileUrl = document.getElementById("mobile-capture-url");
  var mobileNote = document.getElementById("mobile-capture-note");
  var dropUrl = document.getElementById("drop-url");
  var inboxUrl = document.getElementById("url");
  var inboxNote = document.getElementById("note");
  var inboxMeter = document.getElementById("inbox-char-meter");

  var previewContainer = null;
  if (captureCard && baseForm) {
    previewContainer = el("div", "capture-preview-container");
    previewContainer.id = "capture-sheet-preview";
    previewContainer.hidden = true;
    captureCard.appendChild(previewContainer);
  }

  var sheetState = {
    originalInput: "",
    privateNote: "",
    sourceForm: null,
    title: "",
    attribution: "",
    referenceUrl: "",
    coverage: "excerpt",
    socialMode: "article_only",
    selectedArticleUrl: "",
    postPermalink: ""
  };

  function showBaseSheet() {
    if (!previewContainer || !baseForm) return;
    clear(previewContainer);
    previewContainer.hidden = true;
    baseForm.hidden = false;
    if (titleEl) titleEl.textContent = "Send to Holocron";
    if (subtitleEl) subtitleEl.textContent = "Paste URL(s), a batch, or source text — saved durably in your archive";
  }

  function openSheet() {
    if (!captureSheet) return;
    var engineDrawer = document.getElementById("engine-drawer");
    if (engineDrawer && !engineDrawer.hidden) {
      engineDrawer.hidden = true;
    }
    captureSheet.hidden = false;
    document.body.classList.add("sheet-open");
    var fab = document.getElementById("mob-capture-fab");
    if (fab) fab.setAttribute("aria-expanded", "true");
  }

  function closeSheet() {
    if (!captureSheet || captureSheet.hidden) return;
    captureSheet.hidden = true;
    showBaseSheet();
    var engineDrawer = document.getElementById("engine-drawer");
    if (!engineDrawer || engineDrawer.hidden) {
      document.body.classList.remove("sheet-open");
    }
    var fab = document.getElementById("mob-capture-fab");
    if (fab) fab.setAttribute("aria-expanded", "false");
  }

  function buildCharLimitBanner(preview, onBack) {
    var box = el("div", "capture-preview-box");
    var alert = el("div", "capture-outcome capture-outcome-error");
    alert.setAttribute("role", "alert");
    alert.appendChild(el("p", "capture-outcome-lead", preview.error || "No source items were saved."));
    alert.appendChild(
      el(
        "p",
        "meta",
        "Text: " + preview.char_count.toLocaleString() + " / " + preview.max_chars.toLocaleString() +
          " chars · Note: " + preview.note_char_count.toLocaleString() + " / " + preview.max_note_chars.toLocaleString() +
          " chars. Nothing was clipped or queued."
      )
    );
    box.appendChild(alert);

    var taLabel = el("label", "", "Your input (preserved without clipping)");
    taLabel.setAttribute("for", "sheet-error-text");
    var ta = el("textarea", "field-input sheet-textarea");
    ta.id = "sheet-error-text";
    ta.rows = 4;
    ta.value = sheetState.originalInput;
    box.appendChild(taLabel);
    box.appendChild(ta);

    var noteLabel = el("label", "", "Private note (separate — never sent to AI)");
    noteLabel.setAttribute("for", "sheet-error-note");
    var noteInput = el("textarea", "field-input");
    noteInput.id = "sheet-error-note";
    noteInput.rows = 2;
    noteInput.value = sheetState.privateNote;
    box.appendChild(noteLabel);
    box.appendChild(noteInput);

    var actions = el("div", "modal-actions");
    var cancelBtn = el("button", "btn ghost", "Cancel");
    cancelBtn.type = "button";
    cancelBtn.addEventListener("click", closeSheet);
    var retryBtn = el("button", "btn primary", "Preview again");
    retryBtn.type = "button";
    retryBtn.addEventListener("click", function () {
      sheetState.originalInput = ta.value;
      sheetState.privateNote = noteInput.value;
      if (onBack) onBack(ta.value, noteInput.value);
    });
    actions.appendChild(cancelBtn);
    actions.appendChild(retryBtn);
    box.appendChild(actions);
    return box;
  }

  function buildBatchPreviewView(preview) {
    var box = el("div", "capture-preview-box");
    var counts = preview.counts || { new: 0, duplicate: 0, invalid: 0 };
    var summary = el("p", "capture-outcome-counts");
    summary.appendChild(el("strong", "", counts.new + " new · " + counts.duplicate + " duplicate · " + counts.invalid + " invalid"));
    box.appendChild(summary);

    var list = el("ol", "capture-outcome-list");
    for (var i = 0; i < preview.lines.length; i += 1) {
      var entry = preview.lines[i];
      var li = el("li", "");
      if (entry.status === "new") {
        li.appendChild(el("span", "pill ready", "New"));
      } else if (entry.status === "duplicate") {
        li.appendChild(el("span", "pill neutral", "Already saved"));
      } else if (entry.status === "duplicate_in_batch") {
        li.appendChild(el("span", "pill neutral", "Duplicate in batch"));
      } else {
        li.appendChild(el("span", "pill blocked", "Invalid"));
      }
      li.appendChild(document.createTextNode(" "));
      li.appendChild(el("span", "capture-outcome-url", entry.raw));
      if (entry.existing_item_id) {
        li.appendChild(document.createTextNode(" · "));
        var link = el("a", "", entry.existing_title || ("Item #" + entry.existing_item_id));
        link.href = "/items/" + String(entry.existing_item_id);
        li.appendChild(link);
      }
      if (entry.error && entry.status === "invalid") {
        li.appendChild(el("div", "warning", entry.error));
      }
      list.appendChild(li);
    }
    box.appendChild(list);

    var form = document.createElement("form");
    form.method = "post";
    form.action = "/capture";
    appendCsrf(form);

    var urlLabel = el("label", "", "Edit lines before saving (one public HTTP or HTTPS URL per line)");
    urlLabel.setAttribute("for", "sheet-batch-url");
    var urlTa = el("textarea", "field-input sheet-textarea");
    urlTa.id = "sheet-batch-url";
    urlTa.name = "url";
    urlTa.rows = Math.min(6, Math.max(2, preview.lines.length));
    urlTa.required = true;
    urlTa.value = sheetState.originalInput;
    form.appendChild(urlLabel);
    form.appendChild(urlTa);

    var noteLabel = el("label", "", "Private note (separate — never sent for analysis)");
    noteLabel.setAttribute("for", "sheet-batch-note");
    var noteTa = el("textarea", "field-input");
    noteTa.id = "sheet-batch-note";
    noteTa.name = "note";
    noteTa.rows = 2;
    noteTa.value = sheetState.privateNote;
    form.appendChild(noteLabel);
    form.appendChild(noteTa);

    var meter = el("div", "capture-char-meter");
    updateMeter(meter, urlTa.value, noteTa.value);
    form.appendChild(meter);

    var actions = el("div", "modal-actions");
    var cancelBtn = el("button", "btn ghost", "Cancel");
    cancelBtn.type = "button";
    cancelBtn.addEventListener("click", closeSheet);
    actions.appendChild(cancelBtn);

    if (counts.invalid > 0 && (counts.new + counts.duplicate) > 0) {
      var skipBtn = el("button", "btn", "Skip invalid & save " + (counts.new + counts.duplicate));
      skipBtn.type = "button";
      skipBtn.addEventListener("click", function () {
        var validLines = preview.lines.filter(function (l) { return l.status !== "invalid"; }).map(function (l) { return l.raw; });
        urlTa.value = validLines.join("\n");
        if (typeof form.requestSubmit === "function") form.requestSubmit();
        else form.submit();
      });
      actions.appendChild(skipBtn);
    }

    var saveBtn = el("button", "btn primary", "Save batch");
    saveBtn.type = "submit";
    actions.appendChild(saveBtn);
    form.appendChild(actions);

    function syncLimits() {
      sheetState.originalInput = urlTa.value;
      sheetState.privateNote = noteTa.value;
      updateMeter(meter, urlTa.value, noteTa.value);
      saveBtn.disabled = urlTa.value.length > MAX_TEXT_CHARS || noteTa.value.length > MAX_NOTE_CHARS;
    }
    urlTa.addEventListener("input", syncLimits);
    noteTa.addEventListener("input", syncLimits);
    syncLimits();

    box.appendChild(form);
    return box;
  }

  function buildSourceTextForm(preview) {
    var form = document.createElement("form");
    form.method = "post";
    form.action = "/capture/text";
    appendCsrf(form);

    form.appendChild(
      el(
        "p",
        "meta",
        "This text will be retained with owner-supplied provenance and sent to your configured analysis model when analysis runs. Private notes stay separate and are never sent for analysis."
      )
    );

    var titleLabel = el("label", "", "Title or heading (optional)");
    titleLabel.setAttribute("for", "sheet-text-title");
    var titleInput = el("input", "field-input");
    titleInput.id = "sheet-text-title";
    titleInput.name = "title";
    titleInput.type = "text";
    titleInput.maxLength = 300;
    titleInput.value = sheetState.title || preview.suggested_title || "";
    form.appendChild(titleLabel);
    form.appendChild(titleInput);

    var attrLabel = el("label", "", "Author or source attribution (optional)");
    attrLabel.setAttribute("for", "sheet-text-attribution");
    var attrInput = el("input", "field-input");
    attrInput.id = "sheet-text-attribution";
    attrInput.name = "attribution";
    attrInput.type = "text";
    attrInput.maxLength = 200;
    attrInput.value = sheetState.attribution || "";
    attrInput.placeholder = "Author name or platform";
    form.appendChild(attrLabel);
    form.appendChild(attrInput);

    var refLabel = el("label", "", "Reference URL (optional)");
    refLabel.setAttribute("for", "sheet-text-url");
    var refInput = el("input", "field-input");
    refInput.id = "sheet-text-url";
    refInput.name = "url";
    refInput.type = "url";
    refInput.maxLength = 2048;
    refInput.value = sheetState.referenceUrl || preview.suggested_reference_url || "";
    refInput.placeholder = "https://social.example/post";
    form.appendChild(refLabel);
    form.appendChild(refInput);

    var covLabel = el("label", "", "Coverage of pasted text");
    covLabel.setAttribute("for", "sheet-text-coverage");
    var covSelect = el("select", "field-input");
    covSelect.id = "sheet-text-coverage";
    covSelect.name = "coverage";
    var covOpts = [
      ["full", "full — complete standalone post or source"],
      ["excerpt", "excerpt — partial text or selected passages"],
      ["abstract-only", "abstract-only — abstract only"]
    ];
    for (var i = 0; i < covOpts.length; i += 1) {
      var opt = document.createElement("option");
      opt.value = covOpts[i][0];
      opt.textContent = covOpts[i][1];
      if (opt.value === sheetState.coverage) opt.selected = true;
      covSelect.appendChild(opt);
    }
    form.appendChild(covLabel);
    form.appendChild(covSelect);

    var srcLabel = el("label", "", "Source text to retain and analyze (sent to model)");
    srcLabel.setAttribute("for", "sheet-text-source");
    var srcTa = el("textarea", "field-input sheet-textarea");
    srcTa.id = "sheet-text-source";
    srcTa.name = "source_text";
    srcTa.rows = 5;
    srcTa.required = true;
    srcTa.value = sheetState.originalInput;
    form.appendChild(srcLabel);
    form.appendChild(srcTa);

    var noteLabel = el("label", "", "Private note (separate — never sent for analysis)");
    noteLabel.setAttribute("for", "sheet-text-note");
    var noteTa = el("textarea", "field-input");
    noteTa.id = "sheet-text-note";
    noteTa.name = "note";
    noteTa.rows = 2;
    noteTa.value = sheetState.privateNote;
    form.appendChild(noteLabel);
    form.appendChild(noteTa);

    var meter = el("div", "capture-char-meter");
    form.appendChild(meter);

    var actions = el("div", "modal-actions");
    var cancelBtn = el("button", "btn ghost", "Cancel");
    cancelBtn.type = "button";
    cancelBtn.addEventListener("click", closeSheet);
    actions.appendChild(cancelBtn);

    var submitBtn = el("button", "btn primary", "Save source text for analysis");
    submitBtn.type = "submit";
    actions.appendChild(submitBtn);
    form.appendChild(actions);

    function syncFields() {
      sheetState.title = titleInput.value;
      sheetState.attribution = attrInput.value;
      sheetState.referenceUrl = refInput.value;
      sheetState.coverage = covSelect.value;
      sheetState.originalInput = srcTa.value;
      sheetState.privateNote = noteTa.value;
      updateMeter(meter, srcTa.value, noteTa.value);
      submitBtn.disabled = srcTa.value.length > MAX_TEXT_CHARS || noteTa.value.length > MAX_NOTE_CHARS || srcTa.value.trim().length < 20;
    }
    titleInput.addEventListener("input", syncFields);
    attrInput.addEventListener("input", syncFields);
    refInput.addEventListener("input", syncFields);
    covSelect.addEventListener("change", syncFields);
    srcTa.addEventListener("input", syncFields);
    noteTa.addEventListener("input", syncFields);
    syncFields();

    return form;
  }

  function buildSocialPostForm(preview) {
    var form = document.createElement("form");
    form.method = "post";
    form.action = "/capture/social";
    appendCsrf(form);

    var embedded = preview.embedded_urls || [];
    var outbound = embedded.filter(function (u) { return !u.is_social_permalink; });
    var linkChoices = outbound;

    if (!sheetState.selectedArticleUrl && linkChoices.length) {
      sheetState.selectedArticleUrl = linkChoices[0].canonical;
    }
    if (!sheetState.postPermalink && preview.suggested_reference_url) {
      sheetState.postPermalink = preview.suggested_reference_url;
    }
    if (!linkChoices.length && preview.suggested_reference_url && sheetState.socialMode === "article_only") {
      sheetState.socialMode = "post_only";
    }

    var modeInput = document.createElement("input");
    modeInput.type = "hidden";
    modeInput.name = "mode";
    modeInput.value = sheetState.socialMode || "article_only";
    form.appendChild(modeInput);

    var platformInput = document.createElement("input");
    platformInput.type = "hidden";
    platformInput.name = "platform";
    platformInput.value = preview.suggested_platform || "Social";
    form.appendChild(platformInput);

    var scopeBox = el("div", "capture-scope-preview");
    scopeBox.setAttribute("role", "status");
    scopeBox.setAttribute("aria-live", "polite");
    form.appendChild(scopeBox);

    var destFieldset = el("fieldset", "capture-fieldset");
    destFieldset.appendChild(el("legend", "", "Outbound destination link"));
    var destList = el("ul", "capture-link-list");
    var destRadios = [];
    for (var i = 0; i < linkChoices.length; i += 1) {
      var u = linkChoices[i];
      var li = el("li", "");
      var label = el("label", "capture-link-choice");
      var rb = document.createElement("input");
      rb.type = "radio";
      rb.name = "selected_url";
      rb.value = u.canonical;
      rb.checked = sheetState.selectedArticleUrl === u.canonical;
      (function (canon, radio) {
        radio.addEventListener("change", function () {
          if (radio.checked) {
            sheetState.selectedArticleUrl = canon;
            syncSocial();
          }
        });
      })(u.canonical, rb);
      label.appendChild(rb);
      label.appendChild(document.createTextNode(" "));
      label.appendChild(el("code", "", u.canonical));
      if (u.is_social_permalink) {
        label.appendChild(document.createTextNode(" "));
        label.appendChild(el("span", "pill neutral", "Social post permalink"));
      }
      if (u.is_shortener) {
        label.appendChild(document.createTextNode(" "));
        label.appendChild(el("span", "pill neutral", "Shortened link"));
      }
      if (u.existing_item_id) {
        label.appendChild(document.createTextNode(" "));
        var a = el("a", "pill ready", "Already saved #" + u.existing_item_id);
        a.href = "/items/" + String(u.existing_item_id);
        label.appendChild(a);
      }
      li.appendChild(label);
      destList.appendChild(li);
      destRadios.push(rb);
    }
    if (!linkChoices.length) {
      destFieldset.appendChild(
        el(
          "p",
          "meta",
          "No outbound article link was detected separate from the post permalink. Choose Post itself only to analyze this post."
        )
      );
    }
    destFieldset.appendChild(destList);
    form.appendChild(destFieldset);

    var permLabel = el("label", "", "Post permalink (optional — kept distinct from outbound article links)");
    permLabel.setAttribute("for", "sheet-social-permalink");
    var permInput = el("input", "field-input");
    permInput.id = "sheet-social-permalink";
    permInput.name = "post_permalink";
    permInput.type = "url";
    permInput.maxLength = 2048;
    permInput.value = sheetState.postPermalink || "";
    permInput.placeholder = "https://www.linkedin.com/posts/… or https://x.com/…";
    form.appendChild(permLabel);
    form.appendChild(permInput);

    var titleLabel = el("label", "", "Title or heading (optional)");
    titleLabel.setAttribute("for", "sheet-social-title");
    var titleInput = el("input", "field-input");
    titleInput.id = "sheet-social-title";
    titleInput.name = "title";
    titleInput.type = "text";
    titleInput.maxLength = 300;
    titleInput.value = sheetState.title || preview.suggested_title || "";
    form.appendChild(titleLabel);
    form.appendChild(titleInput);

    var attrLabel = el("label", "", "Author or attribution (optional)");
    attrLabel.setAttribute("for", "sheet-social-attribution");
    var attrInput = el("input", "field-input");
    attrInput.id = "sheet-social-attribution";
    attrInput.name = "attribution";
    attrInput.type = "text";
    attrInput.maxLength = 200;
    attrInput.value = sheetState.attribution || "";
    attrInput.placeholder = "Author name or platform";
    form.appendChild(attrLabel);
    form.appendChild(attrInput);

    var covLabel = el("label", "", "Coverage of pasted post");
    covLabel.setAttribute("for", "sheet-social-coverage");
    var covSelect = el("select", "field-input");
    covSelect.id = "sheet-social-coverage";
    covSelect.name = "coverage";
    var covOpts = [
      ["full", "full — complete standalone post"],
      ["excerpt", "excerpt — partial text or selected passages"],
      ["abstract-only", "abstract-only — abstract only"]
    ];
    for (var c = 0; c < covOpts.length; c += 1) {
      var opt = document.createElement("option");
      opt.value = covOpts[c][0];
      opt.textContent = covOpts[c][1];
      if (opt.value === sheetState.coverage) opt.selected = true;
      covSelect.appendChild(opt);
    }
    form.appendChild(covLabel);
    form.appendChild(covSelect);

    var srcLabel = el("label", "", "Pasted post text (preserved across modes without clipping)");
    srcLabel.setAttribute("for", "sheet-social-source");
    var srcTa = el("textarea", "field-input sheet-textarea");
    srcTa.id = "sheet-social-source";
    srcTa.name = "source_text";
    srcTa.rows = 4;
    srcTa.required = true;
    srcTa.value = sheetState.originalInput;
    form.appendChild(srcLabel);
    form.appendChild(srcTa);

    var noteLabel = el("label", "", "Private note (separate — never sent for analysis)");
    noteLabel.setAttribute("for", "sheet-social-note");
    var noteTa = el("textarea", "field-input");
    noteTa.id = "sheet-social-note";
    noteTa.name = "note";
    noteTa.rows = 2;
    noteTa.value = sheetState.privateNote;
    form.appendChild(noteLabel);
    form.appendChild(noteTa);

    var meter = el("div", "capture-char-meter");
    form.appendChild(meter);

    var actions = el("div", "modal-actions");
    var cancelBtn = el("button", "btn ghost", "Cancel");
    cancelBtn.type = "button";
    cancelBtn.addEventListener("click", closeSheet);
    var submitBtn = el("button", "btn primary", "Confirm capture scope");
    submitBtn.type = "submit";
    actions.appendChild(cancelBtn);
    actions.appendChild(submitBtn);
    form.appendChild(actions);

    function syncSocial() {
      var mode = sheetState.socialMode || "article_only";
      modeInput.value = mode;
      sheetState.postPermalink = permInput.value;
      sheetState.title = titleInput.value;
      sheetState.attribution = attrInput.value;
      sheetState.coverage = covSelect.value;
      sheetState.originalInput = srcTa.value;
      sheetState.privateNote = noteTa.value;
      updateMeter(meter, srcTa.value, noteTa.value);

      var needArticle = mode === "article_only" || mode === "both";
      var needPostText = mode === "post_only" || mode === "both";
      destFieldset.hidden = !needArticle;
      var articleTarget = sheetState.selectedArticleUrl || "(choose a link above)";

      if (mode === "article_only") {
        scopeBox.textContent =
          "Scope: Linked article only — queues " + articleTarget +
          " for acquisition & analysis. The pasted post is retained only as discovery context and is NOT analyzed. Private notes stay separate.";
        submitBtn.textContent = "Save linked article only";
      } else if (mode === "post_only") {
        scopeBox.textContent =
          "Scope: Post itself only — retains and analyzes ONLY this pasted post (" + covSelect.value +
          " coverage). Outbound links are NOT fetched or read. Private notes stay separate.";
        submitBtn.textContent = "Save post itself only";
      } else {
        scopeBox.textContent =
          "Scope: Both (separate items) — retains the pasted post (" + covSelect.value +
          " coverage) AND queues " + articleTarget +
          " as two distinct source items with separate evidence and citations. Private notes stay separate.";
        submitBtn.textContent = "Save both separately";
      }

      var overLimit = srcTa.value.length > MAX_TEXT_CHARS || noteTa.value.length > MAX_NOTE_CHARS;
      var tooShort = needPostText ? srcTa.value.trim().length < 20 : srcTa.value.trim().length === 0;
      var missingLink = needArticle && !sheetState.selectedArticleUrl;
      submitBtn.disabled = overLimit || tooShort || missingLink;
    }

    permInput.addEventListener("input", syncSocial);
    titleInput.addEventListener("input", syncSocial);
    attrInput.addEventListener("input", syncSocial);
    covSelect.addEventListener("change", syncSocial);
    srcTa.addEventListener("input", syncSocial);
    noteTa.addEventListener("input", syncSocial);
    syncSocial();

    return form;
  }

  function renderPreview(preview) {
    if (!captureSheet || !previewContainer || !baseForm) return;
    clear(previewContainer);
    baseForm.hidden = true;
    previewContainer.hidden = false;

    if (preview.kind === "too_long" || preview.kind === "too_many_lines" || preview.kind === "empty" || preview.note_too_long) {
      if (titleEl) titleEl.textContent = "Check input before saving";
      if (subtitleEl) subtitleEl.textContent = "Nothing was clipped or saved.";
      previewContainer.appendChild(buildCharLimitBanner(preview, function (txt, note) {
        triggerPreview(txt, note, sheetState.sourceForm);
      }));
    } else if (preview.kind === "url_batch" || preview.kind === "mixed_batch") {
      if (titleEl) titleEl.textContent = "Batch preview";
      if (subtitleEl) subtitleEl.textContent = "Review duplicates and invalid lines before saving — nothing queued yet.";
      previewContainer.appendChild(buildBatchPreviewView(preview));
    } else if (preview.kind === "prose_with_urls") {
      if (titleEl) titleEl.textContent = "Choose capture scope";
      if (subtitleEl) subtitleEl.textContent = "Distinguish the pasted post from the article it links to before saving.";

      var tabs = el("div", "capture-mode-tabs");
      tabs.setAttribute("role", "tablist");
      var modeDefs = [
        { key: "article_only", label: "Linked article only" },
        { key: "post_only", label: "Post itself only" },
        { key: "both", label: "Both (separate)" }
      ];
      for (var m = 0; m < modeDefs.length; m += 1) {
        (function (def) {
          var isSel = (sheetState.socialMode || "article_only") === def.key;
          var btn = el("button", "btn sm" + (isSel ? " primary" : ""), def.label);
          btn.type = "button";
          btn.setAttribute("role", "tab");
          btn.setAttribute("aria-selected", isSel ? "true" : "false");
          btn.addEventListener("click", function () {
            sheetState.socialMode = def.key;
            renderPreview(preview);
          });
          tabs.appendChild(btn);
        })(modeDefs[m]);
      }
      previewContainer.appendChild(tabs);
      previewContainer.appendChild(buildSocialPostForm(preview));
    } else if (preview.kind === "prose_plain") {
      if (titleEl) titleEl.textContent = "Review pasted source text";
      if (subtitleEl) subtitleEl.textContent = "Confirm title, attribution, and coverage before saving.";
      previewContainer.appendChild(buildSourceTextForm(preview));
    } else {
      if (titleEl) titleEl.textContent = "No source items were saved";
      if (subtitleEl) subtitleEl.textContent = "Use one public HTTP or HTTPS URL per line, or switch to Paste source text.";
      previewContainer.appendChild(buildCharLimitBanner(preview, function (txt, note) {
        triggerPreview(txt, note, sheetState.sourceForm);
      }));
    }
    openSheet();
    var firstControl = previewContainer.querySelector("button, textarea, input, select");
    if (firstControl && typeof firstControl.focus === "function") {
      firstControl.focus();
    }
  }

  function fetchPreviewJson(rawText, noteText, callback) {
    var body = new URLSearchParams();
    body.set("csrf_token", getCsrfToken());
    body.set("url", rawText);
    body.set("note", noteText);
    fetch("/capture/preview", {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json"
      },
      body: body.toString()
    }).then(function (resp) {
      if (!resp.ok) {
        return null;
      }
      return resp.json();
    }).then(function (data) {
      callback(data);
    }).catch(function () {
      callback(null);
    });
  }

  function triggerPreview(rawText, noteText, sourceForm) {
    sheetState.originalInput = rawText;
    sheetState.privateNote = noteText || "";
    sheetState.sourceForm = sourceForm || null;
    sheetState.title = "";
    sheetState.attribution = "";
    sheetState.referenceUrl = "";
    sheetState.coverage = "excerpt";
    sheetState.socialMode = "article_only";
    sheetState.selectedArticleUrl = "";
    sheetState.postPermalink = "";

    var local = classifyLocal(rawText, sheetState.privateNote);
    if (hasConnectSrc() && (local.kind === "url_batch" || local.kind === "mixed_batch" || local.kind === "prose_with_urls")) {
      fetchPreviewJson(rawText, sheetState.privateNote, function (serverData) {
        renderPreview(serverData || local);
      });
      return;
    }
    renderPreview(local);
  }

  function interceptForm(form, urlField, noteField, allowServerBatchPreview) {
    if (!form || !urlField) return;
    var bypassOnce = false;
    form.addEventListener("submit", function (event) {
      if (bypassOnce) {
        bypassOnce = false;
        return;
      }
      var submitter = event.submitter;
      if (submitter && submitter.getAttribute("formaction") === "/capture/preview") {
        return;
      }
      var rawText = urlField.value || "";
      var noteText = noteField ? (noteField.value || "") : "";
      var local = classifyLocal(rawText, noteText);
      if (local.kind === "single_url" && !local.note_too_long) {
        return;
      }
      if ((local.kind === "url_batch" || local.kind === "mixed_batch") && !hasConnectSrc() && allowServerBatchPreview) {
        event.preventDefault();
        var previewBtn = form.querySelector('button[formaction="/capture/preview"]');
        if (!previewBtn) {
          previewBtn = document.createElement("button");
          previewBtn.type = "submit";
          previewBtn.setAttribute("formaction", "/capture/preview");
          previewBtn.hidden = true;
          form.appendChild(previewBtn);
        }
        bypassOnce = true;
        if (typeof form.requestSubmit === "function") {
          form.requestSubmit(previewBtn);
        } else {
          form.action = "/capture/preview";
          form.submit();
        }
        return;
      }
      event.preventDefault();
      triggerPreview(rawText, noteText, form);
    });
  }

  function adjustDropHeight() {
    if (!dropUrl) return;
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
      if (!form) return;
      if (dropUrl.value.trim()) {
        if (typeof form.requestSubmit === "function") form.requestSubmit();
        else form.submit();
      } else if (typeof form.reportValidity === "function") {
        form.reportValidity();
      }
    });
    interceptForm(dropUrl.form, dropUrl, null, true);
  }

  if (baseForm && mobileUrl) {
    function syncMobileMeter() {
      var m = document.getElementById("mobile-char-meter");
      updateMeter(m, mobileUrl.value, mobileNote ? mobileNote.value : "");
    }
    mobileUrl.addEventListener("input", syncMobileMeter);
    if (mobileNote) mobileNote.addEventListener("input", syncMobileMeter);
    interceptForm(baseForm, mobileUrl, mobileNote, true);
  }

  if (inboxUrl && inboxUrl.form) {
    function syncInboxMeter() {
      updateMeter(inboxMeter, inboxUrl.value, inboxNote ? inboxNote.value : "");
    }
    inboxUrl.addEventListener("input", syncInboxMeter);
    if (inboxNote) inboxNote.addEventListener("input", syncInboxMeter);
    syncInboxMeter();
    interceptForm(inboxUrl.form, inboxUrl, inboxNote, true);
  }

  if (captureSheet) {
    captureSheet.addEventListener("click", function (event) {
      if (event.target === captureSheet) {
        showBaseSheet();
        return;
      }
      var closeTarget = event.target && typeof event.target.closest === "function"
        ? event.target.closest("[data-close-capture]")
        : null;
      if (closeTarget) {
        showBaseSheet();
      }
    });
  }

  document.addEventListener("keydown", function (event) {
    if (event.isComposing) return;
    if (event.key === "Escape" && captureSheet && !captureSheet.hidden) {
      showBaseSheet();
    }
  });
})();
