(function () {
  "use strict";

  var form = document.getElementById("guided-recovery-form");
  var statusEl = document.getElementById("draft-status");
  if (!form || !statusEl) {
    return;
  }
  var draftUrl = form.getAttribute("data-draft-url");
  if (!draftUrl) {
    return;
  }

  var FIELD_NAMES = ["target_url", "title", "attribution", "coverage", "source_text", "note"];
  var DEBOUNCE_MS = 300;
  var dirty = false;
  var saving = false;
  var pendingFlush = false;
  var debounceTimer = null;
  var requestSeq = 0;
  var latestEditSeq = 0;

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

  function encodePayload() {
    var params = new URLSearchParams();
    var csrf = form.querySelector('input[name="csrf_token"]');
    if (csrf) {
      params.set("csrf_token", csrf.value);
    }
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
    var body = encodePayload();
    var seq = ++requestSeq;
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
    if (keepalive && body.length <= 60000) {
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
            throw new Error(reason);
          }
          return parsed;
        });
      })
      .then(function (parsed) {
        saving = false;
        if (seq < requestSeq || latestEditSeq > editSnapshot) {
          if (pendingFlush || dirty) {
            pendingFlush = false;
            saveDraft({ force: true });
          }
          return;
        }
        var when = parsed.updated_at ? " at " + parsed.updated_at : "";
        setStatus(
          "saved",
          "Draft saved locally" + when + ". No analysis runs until you confirm."
        );
        if (pendingFlush) {
          pendingFlush = false;
          if (dirty) {
            saveDraft({ force: true });
          }
        }
      })
      .catch(function (err) {
        saving = false;
        dirty = true;
        var detail = (err && err.message) ? err.message : "Network or server error";
        setStatus(
          "error",
          "Draft not saved: " + detail + ". Your latest edits are not saved on the server yet."
        );
      });
  }

  function scheduleSave(immediate) {
    dirty = true;
    latestEditSeq += 1;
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
