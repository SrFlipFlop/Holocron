(function () {
  "use strict";

  var DEBOUNCE_MS = 300;
  var KEEPALIVE_MAX_BYTES = 60000;
  var SINGLE_URL_RE = /^https?:\/\/\S+$/i;
  var META_FIELDS = ["title", "attribution", "coverage", "note"];

  function parseSmartInput(raw) {
    if (typeof raw !== "string") {
      return { kind: "empty", target_url: "", source_text: "" };
    }
    var normalized = raw.replace(/\r\n/g, "\n").replace(/\r/g, "\n");
    var lines = normalized.split("\n");
    var firstIdx = -1;
    for (var i = 0; i < lines.length; i += 1) {
      if (lines[i].trim() !== "") {
        firstIdx = i;
        break;
      }
    }
    if (firstIdx === -1) {
      return { kind: "empty", target_url: "", source_text: "" };
    }
    var first = lines[firstIdx].trim();
    var rest = lines.slice(firstIdx + 1).join("\n").trim();
    if (SINGLE_URL_RE.test(first)) {
      if (!rest) {
        return { kind: "url", target_url: first, source_text: "" };
      }
      return { kind: "url_and_text", target_url: first, source_text: rest };
    }
    return { kind: "text", target_url: "", source_text: normalized.trim() };
  }

  function composeSmartInput(targetUrl, sourceText) {
    var u = typeof targetUrl === "string" ? targetUrl.trim() : "";
    var t = typeof sourceText === "string" ? sourceText.trim() : "";
    if (u && t) {
      return u + "\n" + t;
    }
    return u || t;
  }

  function detectLabel(parsed) {
    if (parsed.kind === "url") {
      return "Detected: Direct article URL \u00b7 links and queues acquisition";
    }
    if (parsed.kind === "url_and_text") {
      return "Detected: Article URL + pasted text (" + parsed.source_text.length + " chars)";
    }
    if (parsed.kind === "text") {
      return "Detected: Pasted text (" + parsed.source_text.length + " chars) \u00b7 kept on this source";
    }
    return "Paste a direct URL, URL + text, or copied post text \u2014 auto-detected & autosaved";
  }

  function makeClientToken() {
    if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
      return crypto.randomUUID();
    }
    return "tab-" + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2);
  }

  function initSmartForm(form) {
    if (!form || (typeof form.getAttribute === "function" && form.getAttribute("data-su-bound") === "1")) {
      return null;
    }
    if (typeof form.setAttribute === "function") {
      form.setAttribute("data-su-bound", "1");
    }
    var draftUrl = form.getAttribute("data-draft-url") || "";
    var itemId = form.getAttribute("data-item-id") || "";
    if (!draftUrl) {
      return null;
    }

    var card = typeof form.closest === "function" ? form.closest("[data-su-card]") : null;
    var statusEl = card ? card.querySelector("[data-su-status]") : form.querySelector("[data-su-status]");
    var detectEl = form.querySelector("[data-su-detect]") || (card ? card.querySelector("[data-su-detect]") : null);
    var smartInput = form.querySelector("[data-su-input]") || form.elements.namedItem("smart_input");
    if (!smartInput) {
      return null;
    }

    var storageKey = itemId ? ("holocron:recovery-draft:" + itemId) : "";
    var serverRevision = parseInt(form.getAttribute("data-draft-revision") || "0", 10);
    if (isNaN(serverRevision) || serverRevision < 0) {
      serverRevision = 0;
    }
    var serverClientToken = form.getAttribute("data-draft-client-token") || "";
    var serverClientSeq = parseInt(form.getAttribute("data-draft-client-seq") || "0", 10);
    if (isNaN(serverClientSeq) || serverClientSeq < 0) {
      serverClientSeq = 0;
    }
    var clientToken = makeClientToken();
    var initialDirty = form.getAttribute("data-draft-dirty") === "1";
    var clientSeq = 0;
    var dirty = initialDirty;
    var saving = false;
    var pendingFlush = false;
    var submitPending = false;
    var debounceTimer = null;
    var requestSeq = 0;
    var discardedThrough = 0;
    var latestEditSeq = initialDirty ? 1 : 0;

    function syncDirtyAttr() {
      if (typeof form.setAttribute === "function") {
        form.setAttribute("data-su-dirty", (dirty || saving) ? "1" : "0");
      }
    }
    syncDirtyAttr();

    function readFields() {
      var parsed = parseSmartInput(smartInput.value);
      var out = {
        target_url: parsed.target_url,
        source_text: parsed.source_text,
        title: "",
        attribution: "",
        coverage: "excerpt",
        note: ""
      };
      for (var i = 0; i < META_FIELDS.length; i += 1) {
        var name = META_FIELDS[i];
        var el = form.elements.namedItem(name);
        if (el && typeof el.value === "string") {
          out[name] = el.value;
        }
      }
      return out;
    }

    function updateDetection() {
      var parsed = parseSmartInput(smartInput.value);
      form.setAttribute("data-detected-mode", parsed.kind);
      if (detectEl) {
        detectEl.textContent = detectLabel(parsed);
      }
      if (smartInput.classList && typeof smartInput.classList.toggle === "function") {
        smartInput.classList.toggle("expanded", parsed.kind !== "empty");
      }
      return parsed;
    }

    function setStatus(state, message) {
      if (!statusEl) {
        return;
      }
      statusEl.setAttribute("data-draft-state", state);
      statusEl.textContent = message;
      if (state === "error") {
        statusEl.className = "su-draft-status su-draft-error";
        statusEl.setAttribute("role", "alert");
        statusEl.setAttribute("aria-live", "assertive");
      } else if (state === "saved") {
        statusEl.className = "su-draft-status su-draft-ok";
        statusEl.setAttribute("role", "status");
        statusEl.setAttribute("aria-live", "polite");
      } else {
        statusEl.className = "su-draft-status";
        statusEl.setAttribute("role", "status");
        statusEl.setAttribute("aria-live", "polite");
      }
    }

    function writeLocalBackup() {
      if (!storageKey || typeof window.localStorage === "undefined") {
        return;
      }
      try {
        window.localStorage.setItem(
          storageKey,
          JSON.stringify({
            serverRevision: serverRevision,
            clientToken: clientToken,
            clientSeq: clientSeq + 1,
            fields: readFields()
          })
        );
      } catch (_err) {
        // Ignore storage restrictions.
      }
    }

    function clearLocalBackup() {
      if (!storageKey || typeof window.localStorage === "undefined") {
        return;
      }
      try {
        window.localStorage.removeItem(storageKey);
      } catch (_err) {
        // Ignore storage restrictions.
      }
    }

    function readLocalBackup() {
      if (!storageKey || typeof window.localStorage === "undefined") {
        return null;
      }
      try {
        var raw = window.localStorage.getItem(storageKey);
        if (!raw) {
          return null;
        }
        var parsed = JSON.parse(raw);
        if (!parsed || typeof parsed !== "object" || typeof parsed.fields !== "object") {
          clearLocalBackup();
          return null;
        }
        return parsed;
      } catch (_err) {
        return null;
      }
    }

    function updateHiddenTokens(revision, confirmToken) {
      if (typeof revision === "number" && revision > serverRevision) {
        serverRevision = revision;
        form.setAttribute("data-draft-revision", String(revision));
        var revInput = form.querySelector('input[name="draft_revision"]');
        if (revInput) {
          revInput.value = String(revision);
        }
      }
      if (typeof confirmToken === "string" && confirmToken) {
        var tokenInput = form.querySelector('input[name="confirm_token"]');
        if (tokenInput) {
          tokenInput.value = confirmToken;
        }
      }
    }

    function encodePayload(seqNumber) {
      var fields = readFields();
      var params = new URLSearchParams();
      var csrf = form.querySelector('input[name="csrf_token"]');
      if (csrf) {
        params.set("csrf_token", csrf.value);
      }
      params.set("draft_revision", String(serverRevision));
      params.set("client_token", clientToken);
      params.set("client_seq", String(seqNumber));
      params.set("target_url", fields.target_url);
      params.set("source_text", fields.source_text);
      params.set("title", fields.title);
      params.set("attribution", fields.attribution);
      params.set("coverage", fields.coverage || "excerpt");
      params.set("note", fields.note);
      return params.toString();
    }

    function saveDraft(options) {
      var keepalive = Boolean(options && options.keepalive);
      if (debounceTimer !== null) {
        window.clearTimeout(debounceTimer);
        debounceTimer = null;
      }
      if (!dirty && !(options && options.force)) {
        return;
      }
      if (saving && !keepalive) {
        pendingFlush = true;
        return;
      }
      writeLocalBackup();
      clientSeq += 1;
      var seqSnapshot = clientSeq;
      var reqId = requestSeq + 1;
      requestSeq = reqId;
      var editSnapshot = latestEditSeq;
      var body = encodePayload(seqSnapshot);
      var canKeepalive = keepalive && body.length <= KEEPALIVE_MAX_BYTES;
      saving = true;
      dirty = false;
      syncDirtyAttr();
      setStatus("saving", "Saving draft\u2026");

      fetch(draftUrl, {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/x-www-form-urlencoded",
          "Accept": "application/json",
          "X-Holocron-Live": "1"
        },
        body: body,
        keepalive: canKeepalive
      })
        .then(function (response) {
          if (response.status === 401 || response.status === 403 || response.redirected) {
            clearLocalBackup();
            dirty = false;
            saving = false;
            submitPending = false;
            syncDirtyAttr();
            if (typeof window.__holocronHandleSessionLoss === "function") {
              window.__holocronHandleSessionLoss();
            }
            return null;
          }
          return response.text().then(function (text) {
            var parsed = null;
            try {
              parsed = text ? JSON.parse(text) : null;
            } catch (_parseErr) {
              parsed = null;
            }
            if (!response.ok || !parsed || !parsed.saved) {
              var reason =
                (parsed && parsed.error) ||
                ("Server returned HTTP " + response.status);
              var err = new Error(reason);
              err.stale = Boolean(parsed && parsed.stale);
              err.serverRevision = parsed && typeof parsed.revision === "number" ? parsed.revision : null;
              throw err;
            }
            return parsed;
          });
        })
        .then(function (parsed) {
          if (!parsed || reqId <= discardedThrough) return;
          saving = false;
          syncDirtyAttr();
          updateHiddenTokens(parsed.revision, parsed.confirm_token);
          if (reqId < requestSeq || latestEditSeq > editSnapshot) {
            if (pendingFlush || dirty) {
              pendingFlush = false;
              saveDraft({ force: true });
            }
            return;
          }
          clearLocalBackup();
          setStatus("saved", "Draft saved");
          if (submitPending && !dirty) {
            submitPending = false;
            form.requestSubmit();
          }
          if (pendingFlush) {
            pendingFlush = false;
            if (dirty) {
              saveDraft({ force: true });
            }
          }
        })
        .catch(function (err) {
          if (reqId <= discardedThrough) return;
          saving = false;
          if (err && err.stale && reqId < requestSeq) {
            syncDirtyAttr();
            return;
          }
          submitPending = false;
          dirty = true;
          syncDirtyAttr();
          if (err && err.stale && typeof err.serverRevision === "number") {
            clearLocalBackup();
          }
          var detail = (err && err.message) ? err.message : "Network or server error";
          setStatus("error", "Draft not saved: " + detail);
        });
    }

    function scheduleSave(immediate) {
      submitPending = false;
      dirty = true;
      syncDirtyAttr();
      latestEditSeq += 1;
      writeLocalBackup();
      if (debounceTimer !== null) {
        window.clearTimeout(debounceTimer);
        debounceTimer = null;
      }
      if (immediate) {
        saveDraft({ force: true });
        return;
      }
      setStatus("saving", "Saving draft\u2026");
      debounceTimer = window.setTimeout(function () {
        debounceTimer = null;
        saveDraft({ force: true });
      }, DEBOUNCE_MS);
    }

    updateDetection();
    if (initialDirty) {
      writeLocalBackup();
    }

    var backup = initialDirty ? null : readLocalBackup();
    if (backup) {
      var sameRevision = backup.serverRevision === serverRevision;
      var newerSameSession = (
        Boolean(serverClientToken) &&
        backup.clientToken === serverClientToken &&
        typeof backup.clientSeq === "number" &&
        backup.clientSeq > serverClientSeq
      );
      if (sameRevision || newerSameSession) {
        var restoredAny = false;
        var backupSmart = composeSmartInput(backup.fields.target_url, backup.fields.source_text);
        // Let the guided editor restore separate fields when combining them changes the URL.
        if (parseSmartInput(backupSmart).target_url !== (backup.fields.target_url || "").trim()) {
          var guide = form.querySelector(".su-guide-link");
          guide.textContent = "Continue guided recovery to keep the URL and pasted text separate";
          form.replaceWith(guide);
          return null;
        }
        if (smartInput.value !== backupSmart) {
          smartInput.value = backupSmart;
          restoredAny = true;
        }
        for (var k = 0; k < META_FIELDS.length; k += 1) {
          var fname = META_FIELDS[k];
          var fEl = form.elements.namedItem(fname);
          if (fEl && typeof backup.fields[fname] === "string" && fEl.value !== backup.fields[fname]) {
            fEl.value = backup.fields[fname];
            restoredAny = true;
          }
        }
        updateDetection();
        if (restoredAny) {
          dirty = true;
          syncDirtyAttr();
          latestEditSeq += 1;
          saveDraft({ force: true });
        } else {
          clearLocalBackup();
        }
      } else {
        clearLocalBackup();
      }
    }

    smartInput.addEventListener("input", function () {
      updateDetection();
      scheduleSave(false);
    });
    smartInput.addEventListener("change", function () {
      updateDetection();
      scheduleSave(true);
    });
    smartInput.addEventListener("blur", function () {
      if (dirty) {
        saveDraft({ force: true });
      }
    });
    smartInput.addEventListener("keydown", function (event) {
      if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
        event.preventDefault();
        if (typeof form.requestSubmit === "function") {
          form.requestSubmit();
        } else {
          form.submit();
        }
      }
    });

    for (var m = 0; m < META_FIELDS.length; m += 1) {
      var metaEl = form.elements.namedItem(META_FIELDS[m]);
      if (!metaEl) {
        continue;
      }
      metaEl.addEventListener("input", function () {
        scheduleSave(false);
      });
      metaEl.addEventListener("change", function () {
        scheduleSave(true);
      });
      metaEl.addEventListener("blur", function () {
        if (dirty) {
          saveDraft({ force: true });
        }
      });
    }

    form.addEventListener("submit", function (event) {
      if (saving || dirty) {
        event.preventDefault();
        submitPending = true;
        if (dirty) saveDraft();
        return;
      }
      clearLocalBackup();
    });

    if (itemId && typeof document.querySelector === "function") {
      var discardForm = document.querySelector('[data-su-discard="' + itemId + '"]');
      if (discardForm) {
        discardForm.addEventListener("submit", function () {
          // Ignore outstanding replies even if navigation is delayed.
          discardedThrough = requestSeq;
          dirty = false;
          saving = false;
          syncDirtyAttr();
          pendingFlush = false;
          submitPending = false;
          if (debounceTimer !== null) {
            window.clearTimeout(debounceTimer);
            debounceTimer = null;
          }
          clearLocalBackup();
        });
      }
    }

    return {
      flush: function (keepalive) {
        if (dirty) {
          saveDraft({ keepalive: Boolean(keepalive), force: true });
        }
      }
    };
  }

  function initLargerDownloadForm(largerForm) {
    if (!largerForm || (typeof largerForm.getAttribute === "function" && largerForm.getAttribute("data-larger-bound") === "1")) {
      return;
    }
    if (typeof largerForm.setAttribute === "function") {
      largerForm.setAttribute("data-larger-bound", "1");
    }
    var submitted = false;
    var submitBtn = typeof largerForm.querySelector === "function"
      ? largerForm.querySelector('button[type="submit"]')
      : null;
    var originalLabel = submitBtn ? submitBtn.textContent : "";
    largerForm.addEventListener("submit", function (event) {
      if (submitted) {
        event.preventDefault();
        return;
      }
      submitted = true;
      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent = "Queueing retry…";
      }
    });
    if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
      window.addEventListener("pageshow", function (event) {
        if (event && event.persisted) {
          submitted = false;
          if (submitBtn) {
            submitBtn.disabled = false;
            submitBtn.textContent = originalLabel;
          }
        }
      });
    }
  }

  var controllers = [];
  var listenersInstalled = false;

  function installGlobalListeners() {
    if (listenersInstalled) {
      return;
    }
    listenersInstalled = true;
    document.addEventListener("visibilitychange", function () {
      if (document.visibilityState === "hidden") {
        for (var j = 0; j < controllers.length; j += 1) {
          controllers[j].flush(true);
        }
      }
    });
    window.addEventListener("pagehide", function () {
      for (var j = 0; j < controllers.length; j += 1) {
        controllers[j].flush(true);
      }
    });
  }

  function initAll(root) {
    var scope = root && typeof root.querySelectorAll === "function" ? root : document;
    var forms = typeof scope.querySelectorAll === "function"
      ? scope.querySelectorAll("[data-su-form]")
      : [];
    var largerForms = typeof scope.querySelectorAll === "function"
      ? scope.querySelectorAll("[data-larger-download-form]")
      : [];
    for (var lf = 0; lf < largerForms.length; lf += 1) {
      initLargerDownloadForm(largerForms[lf]);
    }
    var added = 0;
    for (var i = 0; i < forms.length; i += 1) {
      var ctrl = initSmartForm(forms[i]);
      if (ctrl) {
        controllers.push(ctrl);
        added += 1;
      }
    }
    if (added > 0) {
      installGlobalListeners();
    }
  }

  window.__holocronInitSmartUnblock = initAll;
  initAll(document);
})();
