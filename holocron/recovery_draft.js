(function () {
  "use strict";

  var form = document.getElementById("guided-recovery-form");
  var statusEl = document.getElementById("draft-status");
  if (!form || !statusEl) {
    return;
  }
  var draftUrl = form.getAttribute("data-draft-url");
  var itemId = form.getAttribute("data-item-id") || "";
  if (!draftUrl) {
    return;
  }

  var FIELD_NAMES = ["target_url", "title", "attribution", "coverage", "source_text", "note"];
  var DEBOUNCE_MS = 300;
  var KEEPALIVE_MAX_BYTES = 60000;
  var STORAGE_KEY = itemId ? ("holocron:recovery-draft:" + itemId) : "";

  var serverRevision = parseInt(form.getAttribute("data-draft-revision") || "0", 10);
  if (isNaN(serverRevision) || serverRevision < 0) {
    serverRevision = 0;
  }
  var serverClientToken = form.getAttribute("data-draft-client-token") || "";
  var serverClientSeq = parseInt(form.getAttribute("data-draft-client-seq") || "0", 10);
  if (isNaN(serverClientSeq) || serverClientSeq < 0) {
    serverClientSeq = 0;
  }
  var clientToken = (
    typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID()
      : ("tab-" + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2))
  );
  var initialDirty = form.getAttribute("data-draft-dirty") === "1";
  var clientSeq = 0;
  var dirty = initialDirty;
  var saving = false;
  var pendingFlush = false;
  var pendingSubmit = null;
  var debounceTimer = null;
  var requestSeq = 0;
  var latestEditSeq = initialDirty ? 1 : 0;

  function readFields() {
    var out = {};
    for (var i = 0; i < FIELD_NAMES.length; i += 1) {
      var name = FIELD_NAMES[i];
      var el = form.elements.namedItem(name);
      out[name] = (el && typeof el.value === "string") ? el.value : "";
    }
    return out;
  }

  function writeLocalBackup() {
    if (!STORAGE_KEY || typeof window.localStorage === "undefined") {
      return false;
    }
    try {
      window.localStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({
          serverRevision: serverRevision,
          clientToken: clientToken,
          clientSeq: clientSeq + 1,
          fields: readFields()
        })
      );
      return true;
    } catch (_err) {
      return false;
    }
  }

  function clearLocalBackup() {
    if (!STORAGE_KEY || typeof window.localStorage === "undefined") {
      return;
    }
    try {
      window.localStorage.removeItem(STORAGE_KEY);
    } catch (_err) {
      // Ignore storage restrictions.
    }
  }

  function readLocalBackup() {
    if (!STORAGE_KEY || typeof window.localStorage === "undefined") {
      return null;
    }
    try {
      var raw = window.localStorage.getItem(STORAGE_KEY);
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

  function updateRevisionField(rev) {
    serverRevision = rev;
    form.setAttribute("data-draft-revision", String(rev));
    var revInput = form.querySelector('input[name="draft_revision"]');
    if (revInput) {
      revInput.value = String(rev);
    }
  }

  function setStatus(state, message) {
    statusEl.setAttribute("data-draft-state", state);
    statusEl.textContent = message;
    if (state === "error") {
      statusEl.className = "hr-draft-status hr-draft-error";
      statusEl.setAttribute("role", "alert");
      statusEl.setAttribute("aria-live", "assertive");
    } else {
      statusEl.className = "hr-draft-status hr-draft-ok";
      statusEl.setAttribute("role", "status");
      statusEl.setAttribute("aria-live", "polite");
    }
  }

  function encodePayload(seqNumber) {
    var params = new URLSearchParams();
    var csrf = form.querySelector('input[name="csrf_token"]');
    if (csrf) {
      params.set("csrf_token", csrf.value);
    }
    params.set("draft_revision", String(serverRevision));
    params.set("client_token", clientToken);
    params.set("client_seq", String(seqNumber));
    for (var i = 0; i < FIELD_NAMES.length; i += 1) {
      var name = FIELD_NAMES[i];
      var el = form.elements.namedItem(name);
      if (el && typeof el.value === "string") {
        params.set(name, el.value);
      }
    }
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

    // Always stash a synchronous same-origin backup before unload/keepalive flushes
    // so drafts exceeding the browser 64 KiB keepalive limit survive immediate navigation.
    if (keepalive) {
      writeLocalBackup();
    }

    clientSeq += 1;
    var seqNumber = clientSeq;
    var body = encodePayload(seqNumber);
    var reqId = ++requestSeq;
    var editSnapshot = latestEditSeq;
    dirty = false;
    saving = true;
    setStatus("saving", "Saving draft locally\u2026");

    var fetchOpts = {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json"
      },
      body: body
    };
    if (keepalive && body.length <= KEEPALIVE_MAX_BYTES) {
      fetchOpts.keepalive = true;
    }

    fetch(draftUrl, fetchOpts)
      .then(function (response) {
        return response.text().then(function (raw) {
          var parsed = null;
          try {
            parsed = raw ? JSON.parse(raw) : null;
          } catch (_err) {
            parsed = null;
          }
          if (!response.ok || !parsed || parsed.saved !== true) {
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
        saving = false;
        if (typeof parsed.revision === "number" && parsed.revision > serverRevision) {
          updateRevisionField(parsed.revision);
        }
        if (reqId < requestSeq || latestEditSeq > editSnapshot) {
          if (pendingFlush || dirty) {
            pendingFlush = false;
            saveDraft({ force: true });
          }
          return;
        }
        clearLocalBackup();
        var when = parsed.updated_at ? " at " + parsed.updated_at : "";
        setStatus(
          "saved",
          "Draft saved locally" + when + ". No analysis runs until you confirm."
        );
        if (pendingSubmit && !dirty) {
          var submitter = pendingSubmit.submitter;
          pendingSubmit = null;
          form.requestSubmit(submitter || undefined);
        }
        if (pendingFlush) {
          pendingFlush = false;
          if (dirty) {
            saveDraft({ force: true });
          }
        }
      })
      .catch(function (err) {
        saving = false;
        if (err && err.stale && reqId < requestSeq) {
          // An older request lost to a newer request from this session; ignore stale error.
          return;
        }
        pendingSubmit = null;
        dirty = true;
        if (err && err.stale && typeof err.serverRevision === "number") {
          clearLocalBackup();
        }
        var detail = (err && err.message) ? err.message : "Network or server error";
        setStatus(
          "error",
          "Draft not saved: " + detail + ". Your latest edits are not saved on the server yet."
        );
      });
  }

  function scheduleSave(immediate) {
    pendingSubmit = null;
    dirty = true;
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
    setStatus("saving", "Saving draft locally\u2026");
    debounceTimer = window.setTimeout(function () {
      debounceTimer = null;
      saveDraft({ force: true });
    }, DEBOUNCE_MS);
  }

  // If the server re-rendered unsaved edits after a failed submit/save, immediately
  // stash a local backup so navigating away does not lose those unsaved edits.
  if (initialDirty) {
    writeLocalBackup();
  }

  // Restore any large/interrupted unload backup that matches this server revision
  // or is a strictly newer unsaved edit from the same tab session.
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
      for (var k = 0; k < FIELD_NAMES.length; k += 1) {
        var fname = FIELD_NAMES[k];
        var fEl = form.elements.namedItem(fname);
        if (fEl && typeof backup.fields[fname] === "string" && fEl.value !== backup.fields[fname]) {
          fEl.value = backup.fields[fname];
          restoredAny = true;
        }
      }
      if (restoredAny) {
        dirty = true;
        latestEditSeq += 1;
        setStatus("saving", "Restoring unsaved local edits\u2026");
        saveDraft({ force: true });
      } else {
        clearLocalBackup();
      }
    } else {
      // Server moved ahead via a newer save, discard, or confirmation; drop stale backup.
      clearLocalBackup();
    }
  }

  for (var i = 0; i < FIELD_NAMES.length; i += 1) {
    var field = form.elements.namedItem(FIELD_NAMES[i]);
    if (!field) {
      continue;
    }
    field.addEventListener("input", function () {
      scheduleSave(false);
    });
    field.addEventListener("change", function () {
      scheduleSave(true);
    });
    field.addEventListener("blur", function () {
      if (dirty) {
        saveDraft({ force: true });
      }
    });
  }

  form.addEventListener("submit", function (event) {
    // Blur may have started a save. Reuse its revision and the clicked
    // button's formaction, unless a subsequent edit cancels the submission.
    if (saving && typeof form.requestSubmit === "function") {
      event.preventDefault();
      pendingSubmit = { submitter: event.submitter };
      return;
    }
    // A native POST already includes every field. Don't race it with a
    // debounced or pagehide save, including after a failed autosave.
    window.clearTimeout(debounceTimer);
    dirty = false;
    clearLocalBackup();
  });
  var discardForm = document.getElementById("guided-recovery-discard-form");
  if (discardForm) {
    discardForm.addEventListener("submit", function () {
      clearLocalBackup();
    });
  }

  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "hidden" && dirty) {
      saveDraft({ keepalive: true, force: true });
    }
  });

  window.addEventListener("pagehide", function () {
    if (dirty) {
      saveDraft({ keepalive: true, force: true });
    }
  });
})();
