/* Shared Round 3 components (used by R3-A Wiki Prism & R3-B Clean Desk).
 * Addresses all Round 2 owner feedback:
 * 1. Natural 2-button Capture / Advanced bar (silent focus, search-only dropdown, smart paste)
 * 2. Complete Needs Fix recovery cards & full workbench (original link always visible)
 * 3. Upgraded Knowledge Map (quadrants, Bezier edges, focus dimming, pill labels, rich Inspector)
 * 4. Engine live-zone helper so background ticks never disturb provider inputs
 */
(function () {
  "use strict";

  const { escapeHtml: esc, analyzeCaptureInput, formatBytes } = window.HolocronEngine;
  const { PROVIDERS, DEPTH_PROFILES, CAPTURE_PRESETS } = window.HolocronData;

  const SAMPLE_SOCIAL_UNBLOCK = [
    "New note from Dr. Claire Moreau on sparse verifier distillation:",
    "Full paper: https://research.example/sparse-verifier-distillation-2026",
    "Takeaway from our lab test: distilling two disjoint verifiers preserves 91% of abstention recall at 30% of inference latency.",
  ].join("\n");

  function statusGroup(status) {
    if (status === "ready") return "ready";
    if (status === "needs_fix") return "needs_fix";
    return "working";
  }

  function statusLabel(status) {
    if (status === "ready") return "Ready";
    if (status === "needs_fix") return "Needs fix";
    if (status === "waiting_for_inference") return "Waiting";
    return status ? status.replace(/_/g, " ") : "Unknown";
  }

  function statusColor(status) {
    if (status === "ready") return "#34d399";
    if (status === "needs_fix") return "#e6c068";
    return "#5ad2f4";
  }

  function truncate(text, max) {
    const s = String(text || "");
    return s.length > max ? s.slice(0, max - 1) + "…" : s;
  }

  function isLikelyUrl(raw) {
    return /^https?:\/\/[^\s<>"')\]}>]+$/i.test(String(raw || "").trim());
  }

  function isSocialOrMultiPaste(text) {
    const s = String(text || "").trim();
    if (!s) return false;
    if (s.includes("\n")) return true;
    const links = s.match(/https?:\/\/[^\s<>"')\]}>]+/gi) || [];
    if (links.length > 0 && s.length > links[0].length + 12) return true;
    return false;
  }

  /* ------------------------------------------------------------------------
   * 1. NATURAL 2-BUTTON CAPTURE / ADVANCED BAR
   * --------------------------------------------------------------------- */
  function renderCaptureBar(ui, store) {
    const total = store.getCounts().total;
    return `
      <div class="r3-cap-wrap" data-r3-cap-wrap>
        <div class="r3-cap-bar">
          <span class="r3-cap-glyph" aria-hidden="true">◈</span>
          <input
            class="r3-cap-input"
            type="text"
            data-r3-cap-input
            value="${esc(ui.capQuick || "")}"
            placeholder="Paste a URL to capture, or search ${total.toLocaleString()} items… (/)"
            aria-label="Paste URL to capture or search library"
          />
          <div class="r3-cap-actions">
            <button type="button" class="r3-cap-btn-primary" data-r3-cap-submit title="Capture pasted URL immediately">Capture</button>
            <button type="button" class="r3-cap-btn-adv ${ui.advOpen ? "is-open" : ""}" data-r3-cap-adv-toggle aria-expanded="${ui.advOpen ? "true" : "false"}">Advanced</button>
          </div>
        </div>
        <div class="r3-cap-overlay" data-r3-cap-overlay>${renderCaptureOverlay(ui, store)}</div>
      </div>
    `;
  }

  function renderCaptureOverlay(ui, store) {
    // 1. Duplicate 1-line inline notice (from quick single-URL Capture)
    if (ui.capDupItemId && !ui.advOpen) {
      const dup = store.getItem(ui.capDupItemId);
      if (dup) {
        return `
          <div class="r3-cap-popover" role="status">
            <div class="r3-cap-dup-bar">
              <span>Already saved: <strong>${esc(dup.title)}</strong></span>
              <div style="display:flex;gap:6px">
                <button type="button" class="r2-btn primary sm" data-r3-dup-open="${dup.id}">Open page</button>
                <button type="button" class="r2-btn ghost sm" data-r3-dup-dismiss>Dismiss</button>
              </div>
            </div>
          </div>
        `;
      }
    }

    // 2. Explicit Advanced Popover (batch, social post w/ links, prose, presets, private note)
    if (ui.advOpen) {
      const raw = String(ui.advRaw || "");
      const check = analyzeCaptureInput(raw, store.getState().items);
      const advPresets = CAPTURE_PRESETS.filter((p) => p.id !== "single");

      let preview = "";
      if (!raw.trim()) {
        preview = `
          <div class="r2-omni-kicker">Quick presets for complex captures</div>
          <div class="r2-omni-presets">
            ${advPresets.map((pr) => `<button type="button" class="r2-chip" data-r3-preset="${pr.id}"><strong>${esc(pr.label)}</strong> <span>· ${esc(pr.hint)}</span></button>`).join("")}
          </div>
          <div class="r2-omni-hint">Use this drawer for multiline URL batches, LinkedIn/X posts with underlying links, or pasted article excerpts. For a single URL, just paste it in the top bar and click <strong>Capture</strong>.</div>
        `;
      } else if (check.kind === "single_url") {
        preview = `
          <div class="r2-omni-row">
            <span>${check.duplicate ? `Already saved: <strong>${esc(check.duplicate.title)}</strong>` : `Single URL ready: <code>${esc(check.url)}</code>`}</span>
            <button type="button" class="r2-btn primary sm" data-r3-adv-submit="single">${check.duplicate ? "Open page" : "Save & queue"}</button>
          </div>
        `;
      } else if (check.kind === "batch") {
        preview = `
          <div class="r2-omni-row" style="margin-bottom:8px">
            <span class="r2-mono">${check.validCount} valid · ${check.duplicateCount} duplicate · ${check.invalidCount} invalid</span>
            <button type="button" class="r2-btn primary sm" data-r3-adv-submit="batch" ${check.validCount === 0 ? "disabled" : ""}>Queue ${check.validCount} valid</button>
          </div>
          <div class="r2-batch-list">
            ${check.lines.map((l) => `
              <div class="r2-batch-line">
                <code>${esc(l.raw)}</code>
                <span class="is-${l.status}">${esc(l.reason)}</span>
              </div>
            `).join("")}
          </div>
          ${check.invalidCount ? `<div class="r2-omni-hint">Invalid lines stay editable after submitting valid links.</div>` : ""}
        `;
      } else if (check.kind === "social_post_with_links") {
        if (!ui.advDestUrl || !check.links.includes(ui.advDestUrl)) ui.advDestUrl = check.links[0];
        preview = `
          <div class="r2-omni-kicker is-gold">Social post with ${check.links.length} detected link${check.links.length === 1 ? "" : "s"} — choose evidence scope</div>
          <div class="r2-omni-scopes">
            ${[
              ["article", "Article only", "Keep post as discovery context"],
              ["post", "Post only", "Analyze supplied words only"],
              ["both", "Both items", "Separate provenance & citations"],
            ].map(([k, title, sub]) => `
              <button type="button" class="r2-scope-btn ${ui.advScope === k ? "is-active" : ""}" data-r3-adv-scope="${k}">
                <strong>${title}</strong><span>${sub}</span>
              </button>
            `).join("")}
          </div>
          <div class="r2-omni-fields">
            ${ui.advScope !== "post" ? `
              <select class="r2-select" data-r3-adv-field="advDestUrl">
                ${check.links.map((u) => `<option value="${esc(u)}" ${u === ui.advDestUrl ? "selected" : ""}>${esc(u)}</option>`).join("")}
              </select>
            ` : ""}
            <select class="r2-select" style="width:auto" data-r3-adv-field="advCoverage">
              <option value="full" ${ui.advCoverage === "full" ? "selected" : ""}>full coverage</option>
              <option value="excerpt" ${ui.advCoverage === "excerpt" ? "selected" : ""}>excerpt only</option>
              <option value="abstract-only" ${ui.advCoverage === "abstract-only" ? "selected" : ""}>abstract-only</option>
            </select>
            <input class="r2-input" style="max-width:170px" data-r3-adv-field="advAttribution" value="${esc(ui.advAttribution || "")}" placeholder="Author (optional)" />
            <button type="button" class="r2-btn primary sm" data-r3-adv-submit="social">Confirm &amp; save</button>
          </div>
        `;
      } else if (check.kind === "plain_prose") {
        preview = `
          <div class="r2-omni-kicker">Owner-supplied source text (${check.charCount.toLocaleString()} chars)</div>
          <div class="r2-omni-fields">
            <input class="r2-input" data-r3-adv-field="advTitle" value="${esc(ui.advTitle || "")}" placeholder="Title (optional)" />
            <input class="r2-input" style="max-width:170px" data-r3-adv-field="advAttribution" value="${esc(ui.advAttribution || "")}" placeholder="Author (optional)" />
            <select class="r2-select" style="width:auto" data-r3-adv-field="advCoverage">
              <option value="full" ${ui.advCoverage === "full" ? "selected" : ""}>full</option>
              <option value="excerpt" ${ui.advCoverage === "excerpt" ? "selected" : ""}>excerpt</option>
              <option value="abstract-only" ${ui.advCoverage === "abstract-only" ? "selected" : ""}>abstract-only</option>
            </select>
            <button type="button" class="r2-btn primary sm" data-r3-adv-submit="prose">Retain text</button>
          </div>
        `;
      } else if (check.kind === "oversize_text") {
        preview = `<div class="r2-warn-line">Exceeds ${check.maxChars.toLocaleString()} characters (${check.charCount.toLocaleString()} entered). Nothing was clipped or saved.</div>`;
      } else {
        preview = `<div class="r2-omni-hint">Enter at least 20 characters of source text, or paste one or more http(s) URLs.</div>`;
      }

      return `
        <div class="r3-cap-popover is-adv" role="dialog" aria-label="Advanced capture">
          <div class="r3-cap-adv-head">
            <span class="r3-cap-adv-title">Advanced Capture — Batch, Social Post &amp; Excerpts</span>
            <button type="button" class="r2-btn ghost sm" data-r3-adv-close>Close (Esc)</button>
          </div>
          <textarea class="r2-textarea" rows="${raw.includes("\n") ? 5 : 3}" data-r3-adv-ta placeholder="Paste multiple URLs (one per line), a LinkedIn/X post with links, or an article excerpt…">${esc(raw)}</textarea>
          <div class="r2-omni-body">${preview}</div>
          <div class="r2-omni-foot">
            <input class="r2-input r2-note-input" data-r3-adv-note value="${esc(ui.advNote || "")}" placeholder="Private note (local only — never sent to inference)" />
            <div style="display:flex;gap:6px">
              ${raw.trim() ? `<button type="button" class="r2-btn ghost sm" data-r3-adv-clear>Clear</button>` : ""}
              <button type="button" class="r2-btn ghost sm" data-r3-adv-close>Done</button>
            </div>
          </div>
        </div>
      `;
    }

    // 3. Compact search-only dropdown (plain typing in top bar — zero capture clutter!)
    const q = String(ui.capQuick || "").trim();
    if (ui.capSearchOpen && q && !isLikelyUrl(q)) {
      const hits = store.searchLibrary(q, { sort: "rating" });
      return `
        <div class="r3-cap-popover" role="listbox" aria-label="Search results">
          <div class="r3-cap-search-head">
            <span>${hits.length.toLocaleString()} match${hits.length === 1 ? "" : "es"} in library</span>
            <button type="button" class="r2-btn ghost sm" style="padding:2px 6px;font-size:10.5px" data-r3-search-in-lib>Filter in Library →</button>
          </div>
          <div class="r2-search-hits">
            ${hits.slice(0, 7).map((h) => `
              <button type="button" class="r2-hit-row" data-r3-search-open="${h.id}">
                <div>
                  <strong>${esc(h.title)}</strong>
                  <span>${esc(h.domain)} · ${esc(h.topics[0] || "")} · ${esc(h.coverage === "none" ? statusLabel(h.status) : h.coverage)}</span>
                </div>
                <span class="r2-mono">${h.rating ? h.rating.overall.toFixed(1) : "—"}</span>
              </button>
            `).join("") || `<div class="r2-omni-hint">No matches for “${esc(q)}”. Press <strong>Advanced</strong> to paste source text.</div>`}
          </div>
        </div>
      `;
    }

    return "";
  }

  function updateCaptureOverlay(root, ui, store, cbs) {
    const overlay = root.querySelector("[data-r3-cap-overlay]");
    if (!overlay) return;
    overlay.innerHTML = renderCaptureOverlay(ui, store);
    const advBtn = root.querySelector("[data-r3-cap-adv-toggle]");
    if (advBtn) {
      advBtn.classList.toggle("is-open", Boolean(ui.advOpen));
      advBtn.setAttribute("aria-expanded", ui.advOpen ? "true" : "false");
    }
    bindCaptureOverlayEvents(overlay, root, ui, store, cbs);
  }

  function handleQuickCaptureSubmit(root, ui, store, cbs) {
    const val = String(ui.capQuick || "").trim();
    if (!val) {
      const inp = root.querySelector("[data-r3-cap-input]");
      if (inp) inp.focus();
      return;
    }
    if (isLikelyUrl(val)) {
      const check = analyzeCaptureInput(val, store.getState().items);
      if (check.kind === "single_url" && check.duplicate) {
        ui.capDupItemId = check.duplicate.id;
        ui.capSearchOpen = false;
        ui.advOpen = false;
        updateCaptureOverlay(root, ui, store, cbs);
        return;
      }
      const res = store.submitSingleUrl(val, "");
      if (res.ok) {
        ui.capQuick = "";
        ui.capDupItemId = null;
        ui.capSearchOpen = false;
        const inp = root.querySelector("[data-r3-cap-input]");
        if (inp) inp.value = "";
        updateCaptureOverlay(root, ui, store, cbs);
        if (cbs.onCaptured) cbs.onCaptured(res.item);
      }
      return;
    }
    if (isSocialOrMultiPaste(val)) {
      ui.advOpen = true;
      ui.advRaw = val;
      ui.capQuick = "";
      ui.capSearchOpen = false;
      const inp = root.querySelector("[data-r3-cap-input]");
      if (inp) inp.value = "";
      updateCaptureOverlay(root, ui, store, cbs);
      return;
    }
    // Plain query — open filtered Library view
    ui.capSearchOpen = false;
    updateCaptureOverlay(root, ui, store, cbs);
    if (cbs.filterLibrary) cbs.filterLibrary(val);
  }

  function bindCaptureOverlayEvents(overlay, root, ui, store, cbs) {
    const dupDismiss = overlay.querySelector("[data-r3-dup-dismiss]");
    if (dupDismiss) dupDismiss.addEventListener("click", () => {
      ui.capDupItemId = null;
      updateCaptureOverlay(root, ui, store, cbs);
    });
    const dupOpen = overlay.querySelector("[data-r3-dup-open]");
    if (dupOpen) dupOpen.addEventListener("click", () => {
      const id = dupOpen.dataset.r3DupOpen;
      ui.capDupItemId = null;
      ui.capQuick = "";
      cbs.openItem(id);
    });

    const inLib = overlay.querySelector("[data-r3-search-in-lib]");
    if (inLib) inLib.addEventListener("click", () => {
      const q = String(ui.capQuick || "").trim();
      ui.capSearchOpen = false;
      updateCaptureOverlay(root, ui, store, cbs);
      if (cbs.filterLibrary) cbs.filterLibrary(q);
    });
    overlay.querySelectorAll("[data-r3-search-open]").forEach((btn) => {
      btn.addEventListener("click", () => {
        ui.capSearchOpen = false;
        cbs.openItem(btn.dataset.r3SearchOpen);
      });
    });

    overlay.querySelectorAll("[data-r3-adv-close]").forEach((btn) => {
      btn.addEventListener("click", () => {
        ui.advOpen = false;
        updateCaptureOverlay(root, ui, store, cbs);
      });
    });
    const advClear = overlay.querySelector("[data-r3-adv-clear]");
    if (advClear) advClear.addEventListener("click", () => {
      ui.advRaw = "";
      updateCaptureOverlay(root, ui, store, cbs);
      const ta = overlay.querySelector("[data-r3-adv-ta]");
      if (ta) ta.focus();
    });
    overlay.querySelectorAll("[data-r3-preset]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const pr = CAPTURE_PRESETS.find((x) => x.id === btn.dataset.r3Preset);
        if (pr) {
          ui.advRaw = pr.value;
          updateCaptureOverlay(root, ui, store, cbs);
        }
      });
    });
    const ta = overlay.querySelector("[data-r3-adv-ta]");
    if (ta) {
      ta.addEventListener("input", () => {
        const pos = ta.selectionStart;
        ui.advRaw = ta.value;
        updateCaptureOverlay(root, ui, store, cbs);
        const next = root.querySelector("[data-r3-adv-ta]");
        if (next) { next.focus(); next.setSelectionRange(pos, pos); }
      });
    }
    const note = overlay.querySelector("[data-r3-adv-note]");
    if (note) note.addEventListener("input", () => { ui.advNote = note.value; });
    overlay.querySelectorAll("[data-r3-adv-scope]").forEach((btn) => {
      btn.addEventListener("click", () => {
        ui.advScope = btn.dataset.r3AdvScope;
        updateCaptureOverlay(root, ui, store, cbs);
      });
    });
    overlay.querySelectorAll("[data-r3-adv-field]").forEach((el) => {
      el.addEventListener("change", () => { ui[el.dataset.r3AdvField] = el.value; });
      el.addEventListener("input", () => { ui[el.dataset.r3AdvField] = el.value; });
    });
    overlay.querySelectorAll("[data-r3-adv-submit]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const mode = btn.dataset.r3AdvSubmit;
        if (mode === "single") {
          const check = analyzeCaptureInput(ui.advRaw, store.getState().items);
          if (check.duplicate) {
            ui.advOpen = false;
            cbs.openItem(check.duplicate.id);
            return;
          }
          const r = store.submitSingleUrl(ui.advRaw, ui.advNote);
          if (r.ok) {
            ui.advRaw = ""; ui.advNote = ""; ui.advOpen = false;
            updateCaptureOverlay(root, ui, store, cbs);
            if (cbs.onCaptured) cbs.onCaptured(r.item);
          }
        } else if (mode === "batch") {
          const r = store.submitBatch(ui.advRaw, ui.advNote);
          if (r.ok) {
            ui.advRaw = r.rejected.map((l) => l.raw).join("\n");
            if (!ui.advRaw) ui.advOpen = false;
            updateCaptureOverlay(root, ui, store, cbs);
            if (cbs.onCaptured) cbs.onCaptured();
          }
        } else if (mode === "social") {
          const r = store.submitSocialPost({
            text: ui.advRaw,
            scope: ui.advScope,
            destinationUrl: ui.advDestUrl,
            attribution: ui.advAttribution,
            coverage: ui.advCoverage,
            privateNote: ui.advNote,
          });
          if (r.ok) {
            ui.advRaw = ""; ui.advNote = ""; ui.advOpen = false;
            updateCaptureOverlay(root, ui, store, cbs);
            if (cbs.onCaptured) cbs.onCaptured();
          }
        } else if (mode === "prose") {
          const r = store.submitPastedText({
            text: ui.advRaw,
            title: ui.advTitle,
            attribution: ui.advAttribution,
            coverage: ui.advCoverage,
            privateNote: ui.advNote,
          });
          if (r.ok) {
            ui.advRaw = ""; ui.advNote = ""; ui.advOpen = false;
            updateCaptureOverlay(root, ui, store, cbs);
            if (cbs.onCaptured) cbs.onCaptured();
          }
        }
      });
    });
  }

  function bindCaptureEvents(root, ui, store, cbs) {
    const inp = root.querySelector("[data-r3-cap-input]");
    if (inp) {
      // Focusing empty input intentionally opens NOTHING.
      inp.addEventListener("input", () => {
        ui.capQuick = inp.value;
        ui.capDupItemId = null;
        if (ui.advOpen) ui.advOpen = false;
        const trimmed = inp.value.trim();
        ui.capSearchOpen = Boolean(trimmed) && !isLikelyUrl(trimmed);
        updateCaptureOverlay(root, ui, store, cbs);
      });
      inp.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          handleQuickCaptureSubmit(root, ui, store, cbs);
        } else if (e.key === "Escape") {
          ui.capSearchOpen = false;
          ui.capDupItemId = null;
          ui.advOpen = false;
          updateCaptureOverlay(root, ui, store, cbs);
          inp.blur();
        }
      });
      inp.addEventListener("paste", (e) => {
        const text = e.clipboardData ? e.clipboardData.getData("text") : "";
        if (text && isSocialOrMultiPaste(text)) {
          e.preventDefault();
          ui.advOpen = true;
          ui.advRaw = text;
          ui.capSearchOpen = false;
          ui.capDupItemId = null;
          ui.capQuick = "";
          inp.value = "";
          updateCaptureOverlay(root, ui, store, cbs);
          const ta = root.querySelector("[data-r3-adv-ta]");
          if (ta) ta.focus();
        }
      });
    }

    const submitBtn = root.querySelector("[data-r3-cap-submit]");
    if (submitBtn) submitBtn.addEventListener("click", () => handleQuickCaptureSubmit(root, ui, store, cbs));

    const advToggle = root.querySelector("[data-r3-cap-adv-toggle]");
    if (advToggle) advToggle.addEventListener("click", () => {
      ui.advOpen = !ui.advOpen;
      ui.capSearchOpen = false;
      ui.capDupItemId = null;
      if (ui.advOpen && ui.capQuick && ui.capQuick.trim()) {
        ui.advRaw = ui.capQuick;
        ui.capQuick = "";
        if (inp) inp.value = "";
      }
      updateCaptureOverlay(root, ui, store, cbs);
      if (ui.advOpen) {
        const ta = root.querySelector("[data-r3-adv-ta]");
        if (ta) ta.focus();
      }
    });

    const overlay = root.querySelector("[data-r3-cap-overlay]");
    if (overlay) bindCaptureOverlayEvents(overlay, root, ui, store, cbs);
  }

  /* ------------------------------------------------------------------------
   * 2. COMPLETE NEEDS FIX RECOVERY CARDS & WORKBENCH
   * --------------------------------------------------------------------- */
  function renderNeedsFixPulseCard(item, ui) {
    const isOversize = item.blockerKind === "oversize_html";
    const extLabel = /linkedin\.com/i.test(item.url || "") ? "Open LinkedIn post ↗" : "Open original ↗";
    const showManual = Boolean(ui.inlineManualOpen && ui.inlineManualOpen[item.id]);
    const draft = (ui.unblockDrafts && ui.unblockDrafts[item.id]) || "";
    const noteDraft = (ui.unblockNotes && ui.unblockNotes[item.id]) || "";
    const covDraft = (ui.unblockCov && ui.unblockCov[item.id]) || "full";

    return `
      <div class="r3-fix-card" data-fix-card="${item.id}">
        <div class="r3-fix-kicker">
          <span>NEEDS FIX · ${isOversize ? "512 KB HTML LIMIT" : "SIGN-IN BLOCKED"}</span>
          <button type="button" class="r2-cite-link r2-mono" style="font-size:10.5px;text-decoration:none" data-open-item="${item.id}">Recovery options →</button>
        </div>
        <button type="button" class="r3-fix-title-btn" data-open-item="${item.id}">${esc(item.title)}</button>
        <p class="r3-fix-desc">${esc(item.blockerHeadline)}</p>
        ${item.url ? `
          <a class="r3-fix-url" href="${esc(item.url)}" target="_blank" rel="noopener noreferrer">${esc(extLabel)} · ${esc(truncate(item.url.replace(/^https?:\/\//, ""), 42))}</a>
        ` : ""}
        ${isOversize ? `
          <div class="r3-fix-actions">
            <button type="button" class="r2-btn gold sm" data-r3-retry-oversize="${item.id}">Retry 4 MB (once)</button>
            ${item.url ? `<a class="r2-btn sm" href="${esc(item.url)}" target="_blank" rel="noopener noreferrer">Open original ↗</a>` : ""}
            <button type="button" class="r2-btn ghost sm" data-r3-toggle-manual="${item.id}">${showManual ? "Hide paste" : "Paste text"}</button>
          </div>
          ${showManual ? `
            <div class="r3-fix-inline-box">
              <textarea class="r2-textarea" rows="3" data-r3-unblock-inp="${item.id}" placeholder="Paste article text manually…">${esc(draft)}</textarea>
              <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center">
                <select class="r2-select" style="width:auto;padding:4px 8px" data-r3-unblock-cov="${item.id}">
                  <option value="full" ${covDraft === "full" ? "selected" : ""}>full coverage</option>
                  <option value="excerpt" ${covDraft === "excerpt" ? "selected" : ""}>excerpt only</option>
                </select>
                <button type="button" class="r2-btn primary sm" data-r3-unblock-manual="${item.id}">Retain &amp; analyze</button>
              </div>
              <input class="r2-input" style="padding:5px 8px;font-size:11.5px" data-r3-unblock-note="${item.id}" value="${esc(noteDraft)}" placeholder="Private note (local only)" />
            </div>
          ` : ""}
        ` : `
          <div class="r3-fix-actions">
            ${item.url ? `<a class="r2-btn sm" href="${esc(item.url)}" target="_blank" rel="noopener noreferrer">${esc(extLabel)}</a>` : ""}
            <button type="button" class="r2-btn ghost sm" data-r3-fill-sample="${item.id}">Fill sample post + link</button>
          </div>
          <div style="display:flex;gap:6px;margin-top:8px">
            <input class="r2-input" style="padding:5px 8px" data-r3-unblock-inp="${item.id}" value="${esc(draft.includes("\n") ? "[Post + link staged — open Recovery options]" : draft)}" placeholder="Direct URL or pasted post text…" />
            <button type="button" class="r2-btn gold sm" data-r3-unblock-go="${item.id}">Unblock</button>
          </div>
        `}
      </div>
    `;
  }

  function renderNeedsFixWorkbench(item, ui) {
    const isOversize = item.blockerKind === "oversize_html";
    const extLabel = /linkedin\.com/i.test(item.url || "") ? "Open LinkedIn post ↗" : "Open original article ↗";
    const draft = (ui.unblockDrafts && ui.unblockDrafts[item.id]) || "";
    const noteDraft = (ui.unblockNotes && ui.unblockNotes[item.id]) || item.privateNote || "";
    const covDraft = (ui.unblockCov && ui.unblockCov[item.id]) || "full";
    const scopeDraft = (ui.unblockScope && ui.unblockScope[item.id]) || "both";
    const check = analyzeCaptureInput(draft, []);
    const isSocialWithLink = !isOversize && check.kind === "social_post_with_links";

    const pct = item.blockerBytes ? Math.min(100, Math.round((item.blockerBytes / item.proposedLimitBytes) * 100)) : 36;
    const limitMark = item.blockerBytes ? Math.round((item.defaultLimitBytes / item.proposedLimitBytes) * 100) : 12;

    return `
      <div class="r3-workbench">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:14px">
          <button type="button" class="r2-btn ghost sm" data-back>← Back</button>
          <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
            <span class="r3-status-pill is-needs_fix">Needs fix</span>
            ${item.url ? `<a class="r2-btn primary sm" href="${esc(item.url)}" target="_blank" rel="noopener noreferrer">${esc(extLabel)}</a>` : ""}
          </div>
        </div>

        <p class="r2-eyebrow">${esc(item.domain)} · Recovery Workbench · ${esc(item.id)}</p>
        <h1 class="r2-wiki-title">${esc(item.title)}</h1>

        <div class="r2-dis-box">
          <strong>${esc(item.blockerHeadline)}</strong>
          <p style="margin:6px 0 0;font-size:13.5px;line-height:1.55">${esc(item.blockerDetail)}</p>
        </div>

        ${item.url ? `
          <div class="r3-wb-card">
            <p class="r3-wb-step">Original link</p>
            <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap">
              <a class="r3-fix-url" style="margin:0;font-size:12px" href="${esc(item.url)}" target="_blank" rel="noopener noreferrer">${esc(item.url)}</a>
              <a class="r2-btn sm" href="${esc(item.url)}" target="_blank" rel="noopener noreferrer">${esc(extLabel)}</a>
            </div>
            <div class="r2-muted" style="font-size:11.5px;margin-top:8px">Publisher: ${esc(item.publisher)} · Observed ${esc(item.observedAt)}</div>
          </div>
        ` : ""}

        ${isOversize ? `
          <div class="r3-wb-card">
            <p class="r3-wb-step">Option 1 · One-time larger download</p>
            <div class="r3-gauge-wrap">
              <div class="r3-gauge-meta">
                <span>Received: <strong>${formatBytes(item.blockerBytes)}</strong></span>
                <span>Default: 512 KB · One-time override: 4.00 MB</span>
              </div>
              <div class="r3-gauge-track">
                <div class="r3-gauge-fill" style="width:${pct}%"></div>
                <div class="r3-gauge-mark" style="left:${limitMark}%" title="512 KB default ceiling"></div>
              </div>
            </div>
            <p class="r2-muted" style="font-size:12.5px;line-height:1.5;margin:10px 0 14px">
              This approval applies only to <strong>this item’s next download</strong> — your global default remains 512 KB.
              Holocron’s separate <strong>40,000-character text extraction ceiling</strong> still applies and marks retained evidence as <em>truncated</em> if hit.
            </p>
            <button type="button" class="r2-btn gold" data-r3-retry-oversize="${item.id}">Retry with 4 MB limit (one-time)</button>
          </div>

          <div class="r3-wb-card">
            <p class="r3-wb-step">Option 2 · Paste article text manually</p>
            <textarea class="r2-textarea" rows="5" data-r3-unblock-inp="${item.id}" placeholder="Copy readable text from the original article and paste it here…">${esc(draft)}</textarea>
            <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:10px">
              <select class="r2-select" style="width:auto" data-r3-unblock-cov="${item.id}">
                <option value="full" ${covDraft === "full" ? "selected" : ""}>full coverage</option>
                <option value="excerpt" ${covDraft === "excerpt" ? "selected" : ""}>excerpt only</option>
              </select>
              <input class="r2-input" style="flex:1;min-width:190px" data-r3-unblock-note="${item.id}" value="${esc(noteDraft)}" placeholder="Private note (local only — never sent to inference)" />
              <button type="button" class="r2-btn primary sm" data-r3-unblock-manual="${item.id}">Retain &amp; analyze</button>
            </div>
          </div>
        ` : `
          <div class="r3-wb-card">
            <p class="r3-wb-step">Step 1 · Open the post in your browser</p>
            <p class="r2-muted" style="font-size:12.5px;margin:0 0 10px">Holocron never imports browser cookies or scrapes signed-in sessions. Open the post yourself, then return with either the direct article URL, the post text, or both.</p>
            <div style="display:flex;gap:8px;flex-wrap:wrap">
              ${item.url ? `<a class="r2-btn sm" href="${esc(item.url)}" target="_blank" rel="noopener noreferrer">${esc(extLabel)}</a>` : ""}
              <button type="button" class="r2-btn ghost sm" data-r3-fill-sample="${item.id}">Fill sample post + link</button>
            </div>
          </div>

          <div class="r3-wb-card">
            <p class="r3-wb-step">Step 2 · Paste direct URL, post text, or both</p>
            <textarea class="r2-textarea" rows="5" data-r3-unblock-inp="${item.id}" placeholder="https://direct-article.example/… OR paste the post text (including any linked URL)…">${esc(draft)}</textarea>

            ${isSocialWithLink ? `
              <div style="margin-top:12px">
                <div class="r2-omni-kicker is-gold">Detected ${check.links.length} link${check.links.length === 1 ? "" : "s"} in pasted text — choose what to save</div>
                <div class="r2-omni-scopes">
                  ${[
                    ["article", "Article only", "Unblock with linked article URL"],
                    ["post", "Post only", "Analyze supplied post text only"],
                    ["both", "Both items", "Separate provenance & citations"],
                  ].map(([k, title, sub]) => `
                    <button type="button" class="r2-scope-btn ${scopeDraft === k ? "is-active" : ""}" data-r3-unblock-scope="${item.id}:${k}">
                      <strong>${title}</strong><span>${sub}</span>
                    </button>
                  `).join("")}
                </div>
              </div>
            ` : ""}

            <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:10px">
              <input class="r2-input" style="flex:1;min-width:200px" data-r3-unblock-note="${item.id}" value="${esc(noteDraft)}" placeholder="Private note (local only — excluded from analysis)" />
              <button type="button" class="r2-btn gold" data-r3-unblock-go="${item.id}">Unblock &amp; analyze</button>
            </div>
          </div>
        `}
      </div>
    `;
  }

  function bindNeedsFixEvents(root, ui, store, cbs) {
    ui.inlineManualOpen = ui.inlineManualOpen || {};
    ui.unblockDrafts = ui.unblockDrafts || {};
    ui.unblockNotes = ui.unblockNotes || {};
    ui.unblockCov = ui.unblockCov || {};
    ui.unblockScope = ui.unblockScope || {};

    root.querySelectorAll("[data-r3-retry-oversize]").forEach((btn) => {
      btn.addEventListener("click", () => {
        store.retryOversizeOnce(btn.dataset.r3RetryOversize);
        cbs.afterAction("retry_oversize", btn.dataset.r3RetryOversize);
      });
    });

    root.querySelectorAll("[data-r3-toggle-manual]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = btn.dataset.r3ToggleManual;
        ui.inlineManualOpen[id] = !ui.inlineManualOpen[id];
        cbs.afterAction("toggle_manual", id);
      });
    });

    root.querySelectorAll("[data-r3-fill-sample]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = btn.dataset.r3FillSample;
        ui.unblockDrafts[id] = SAMPLE_SOCIAL_UNBLOCK;
        cbs.afterAction("fill_sample", id);
      });
    });

    root.querySelectorAll("[data-r3-unblock-inp]").forEach((el) => {
      el.addEventListener("input", () => {
        const id = el.dataset.r3UnblockInp;
        ui.unblockDrafts[id] = el.value;
        // Re-render workbench scope picker live only when crossing the social-with-link threshold
        if (el.tagName === "TEXTAREA" && ui.view === "reader") {
          const check = analyzeCaptureInput(el.value, []);
          const hasScopes = Boolean(root.querySelector("[data-r3-unblock-scope]"));
          if ((check.kind === "social_post_with_links") !== hasScopes) {
            const pos = el.selectionStart;
            cbs.afterAction("unblock_preview", id);
            const next = root.querySelector(`[data-r3-unblock-inp="${id}"]`);
            if (next) { next.focus(); next.setSelectionRange(pos, pos); }
          }
        }
      });
    });

    root.querySelectorAll("[data-r3-unblock-note]").forEach((el) => {
      el.addEventListener("input", () => {
        ui.unblockNotes[el.dataset.r3UnblockNote] = el.value;
      });
    });

    root.querySelectorAll("[data-r3-unblock-cov]").forEach((el) => {
      el.addEventListener("change", () => {
        ui.unblockCov[el.dataset.r3UnblockCov] = el.value;
      });
    });

    root.querySelectorAll("[data-r3-unblock-scope]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const [id, scope] = btn.dataset.r3UnblockScope.split(":");
        ui.unblockScope[id] = scope;
        cbs.afterAction("unblock_scope", id);
      });
    });

    root.querySelectorAll("[data-r3-unblock-manual]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = btn.dataset.r3UnblockManual;
        const text = String(ui.unblockDrafts[id] || "").trim();
        const note = ui.unblockNotes[id];
        const cov = ui.unblockCov[id] || "full";
        if (!text) {
          store.unblockWithInput(id, "", note);
          return;
        }
        const res = store.unblockWithInput(id, text, note);
        if (res.ok) {
          const it = store.getItem(id);
          if (it) it.coverage = cov;
          delete ui.unblockDrafts[id];
          delete ui.inlineManualOpen[id];
          cbs.afterAction("unblocked", id);
        }
      });
    });

    root.querySelectorAll("[data-r3-unblock-go]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = btn.dataset.r3UnblockGo;
        const draft = String(ui.unblockDrafts[id] || "").trim();
        const note = ui.unblockNotes[id];
        const check = analyzeCaptureInput(draft, []);
        if (check.kind === "social_post_with_links") {
          const scope = ui.unblockScope[id] || "both";
          const destUrl = check.links[0];
          const item = store.getItem(id);
          if (scope === "article") {
            const res = store.unblockWithInput(id, destUrl, note);
            if (res.ok) {
              if (item && item.discoveryContext) item.discoveryContext.commentary = draft;
              delete ui.unblockDrafts[id];
              cbs.afterAction("unblocked", id);
            }
          } else if (scope === "post") {
            const res = store.unblockWithInput(id, draft, note);
            if (res.ok) { delete ui.unblockDrafts[id]; cbs.afterAction("unblocked", id); }
          } else {
            // Both: unblock current record with the linked article, and retain post separately
            const res = store.unblockWithInput(id, destUrl, "");
            if (res.ok) {
              store.submitPastedText({
                text: draft,
                title: item ? `Commentary: ${item.authors || item.title}` : "Social post commentary",
                attribution: item ? item.authors : "Social post author",
                referenceUrl: item ? item.url : "",
                coverage: "full",
                privateNote: note || "",
                provenance: "owner-supplied-post",
                linkedItemId: id,
              });
              delete ui.unblockDrafts[id];
              cbs.afterAction("unblocked", id);
            }
          }
          return;
        }
        const res = store.unblockWithInput(id, draft, note);
        if (res.ok) {
          delete ui.unblockDrafts[id];
          cbs.afterAction("unblocked", id);
        }
      });
    });
  }

  /* ------------------------------------------------------------------------
   * 3. UPGRADED INTERACTIVE KNOWLEDGE MAP
   * --------------------------------------------------------------------- */
  function bezierPath(a, b, bend) {
    const mx = (a.x + b.x) / 2;
    const my = (a.y + b.y) / 2;
    const dx = b.x - a.x;
    const dy = b.y - a.y;
    const len = Math.hypot(dx, dy) || 1;
    const nx = -dy / len;
    const ny = dx / len;
    const cx = mx + nx * bend;
    const cy = my + ny * bend;
    return `M ${a.x} ${a.y} Q ${cx.toFixed(1)} ${cy.toFixed(1)} ${b.x} ${b.y}`;
  }

  function renderPillLabel(x, y, text, opts) {
    const o = opts || {};
    const fs = o.fontSize || 10;
    const padX = o.padX || 6;
    const approxW = Math.max(36, Math.round(text.length * (fs * 0.56)) + padX * 2);
    const h = fs + 7;
    return `
      <g>
        <rect x="${(x - approxW / 2).toFixed(1)}" y="${(y - h / 2).toFixed(1)}" width="${approxW}" height="${h}" rx="5" fill="${o.bg || "rgba(7, 9, 17, 0.9)"}" stroke="${o.border || "rgba(180,210,255,0.14)"}" stroke-width="0.8"/>
        <text x="${x}" y="${(y + fs * 0.35).toFixed(1)}" text-anchor="middle" fill="${o.color || "#dbe4f5"}" font-size="${fs}" font-weight="${o.weight || 500}">${esc(text)}</text>
      </g>
    `;
  }

  function renderUpgradedMap(store, selectedNodeId, edgeFilter) {
    const state = store.getState();
    const allItems = store.getAllItems();
    const ef = edgeFilter || "all";

    const topicCounts = {};
    for (const item of allItems) {
      for (const t of item.topics) {
        topicCounts[t] = (topicCounts[t] || 0) + 1;
      }
    }

    const quadrants = [
      { label: "AI RESEARCH", x: 18, y: 18, w: 404, h: 218, fill: "rgba(90, 210, 244, 0.032)", stroke: "rgba(90, 210, 244, 0.14)", color: "#5ad2f4" },
      { label: "CYBERSECURITY", x: 438, y: 18, w: 404, h: 218, fill: "rgba(52, 211, 153, 0.028)", stroke: "rgba(52, 211, 153, 0.13)", color: "#34d399" },
      { label: "ECONOMICS", x: 18, y: 252, w: 404, h: 218, fill: "rgba(230, 192, 104, 0.032)", stroke: "rgba(230, 192, 104, 0.14)", color: "#e6c068" },
      { label: "SOFTWARE ENGINEERING", x: 438, y: 252, w: 404, h: 218, fill: "rgba(167, 139, 250, 0.03)", stroke: "rgba(167, 139, 250, 0.13)", color: "#a78bfa" },
    ];

    const topicPos = {
      "kp-verification": { x: 220, y: 132 },
      "kp-security": { x: 640, y: 132 },
      "kp-economics": { x: 220, y: 358 },
      "kp-local-first": { x: 640, y: 358 },
    };

    const sourcePos = {
      "src-1": { x: 108, y: 84 },
      "src-9": { x: 326, y: 80 },
      "src-7": { x: 430, y: 136 },
      "src-2": { x: 742, y: 78 },
      "src-10": { x: 752, y: 186 },
      "src-4": { x: 102, y: 398 },
      "src-5": { x: 262, y: 244 },
      "src-3": { x: 540, y: 306 },
      "src-6": { x: 752, y: 318 },
      "src-8": { x: 640, y: 432 },
    };

    // Build edge list for focus highlighting
    const edges = [];
    state.knowledgePages.forEach((kp) => {
      const tp = topicPos[kp.id];
      if (ef === "all") {
        kp.sourceIds.forEach((sid, i) => {
          const sp = sourcePos[sid];
          if (tp && sp) {
            edges.push({
              kind: "membership",
              from: kp.id,
              to: sid,
              d: bezierPath(tp, sp, (i % 2 === 0 ? 1 : -1) * 14),
              stroke: "rgba(180,210,255,0.2)",
              width: 1.15,
              dash: "none",
            });
          }
        });
      }
      kp.relationships.forEach((r, i) => {
        const isDis = r.type === "Unresolved disagreement";
        if (ef === "disagreement" && !isDis) return;
        if (ef === "supported" && r.type !== "Source-supported") return;
        const a = sourcePos[r.from];
        const b = sourcePos[r.to];
        if (a && b) {
          edges.push({
            kind: isDis ? "disagreement" : "relationship",
            type: r.type,
            from: r.from,
            to: r.to,
            explanation: r.explanation,
            d: bezierPath(a, b, (i % 2 === 0 ? 1 : -1) * 24),
            stroke: isDis ? "#e6c068" : r.type === "Source-supported" ? "#5ad2f4" : "#8ea8d4",
            width: isDis ? 2.2 : 1.55,
            dash: isDis ? "6 4" : "none",
          });
        }
      });
    });

    // Focus dimming
    const hasFocus = Boolean(selectedNodeId);
    const connected = new Set();
    if (hasFocus) {
      connected.add(selectedNodeId);
      edges.forEach((e) => {
        if (e.from === selectedNodeId || e.to === selectedNodeId) {
          connected.add(e.from);
          connected.add(e.to);
        }
      });
    }

    const edgeSvg = edges.map((e) => {
      const active = !hasFocus || e.from === selectedNodeId || e.to === selectedNodeId;
      return `<path class="r3-map-edge ${active ? "" : "r3-is-dimmed"}" d="${e.d}" fill="none" stroke="${e.stroke}" stroke-width="${active && hasFocus ? e.width + 0.5 : e.width}" stroke-dasharray="${e.dash}" opacity="${active ? 0.88 : 0.16}"/>`;
    }).join("");

    const selectedKp = state.knowledgePages.find((k) => k.id === selectedNodeId) || null;
    const selectedItem = !selectedKp && selectedNodeId ? store.getItem(selectedNodeId) : null;

    // Collect connected relationships for source inspector
    const connectedRels = [];
    if (selectedItem) {
      state.knowledgePages.forEach((kp) => {
        kp.relationships.forEach((r) => {
          if (r.from === selectedItem.id || r.to === selectedItem.id) {
            const otherId = r.from === selectedItem.id ? r.to : r.from;
            const other = store.getItem(otherId);
            if (other) connectedRels.push({ ...r, other, kp });
          }
        });
      });
    }

    return `
      <div class="r3-map-layout">
        <div class="r3-map-stage">
          <div class="r3-map-topbar">
            <span class="r2-mono r2-muted">KNOWLEDGE MAP · ${allItems.length.toLocaleString()} indexed sources</span>
            <div style="display:flex;gap:5px;flex-wrap:wrap">
              ${[["all", "All edges"], ["supported", "Supported"], ["disagreement", "Disagreements"]].map(([k, l]) => `
                <button type="button" class="r2-chip ${ef === k ? "is-active" : ""}" data-r3m-edge="${k}">${l}</button>
              `).join("")}
              ${hasFocus ? `<button type="button" class="r2-chip" data-r3m-reset>Reset focus</button>` : ""}
            </div>
          </div>

          <svg class="r3-map-svg" viewBox="0 0 860 490" role="img" aria-label="Interactive Holocron knowledge map">
            <rect x="0" y="0" width="860" height="490" fill="transparent" data-r3m-bg="1" />
            ${quadrants.map((q) => `
              <g data-r3m-bg="1">
                <rect x="${q.x}" y="${q.y}" width="${q.w}" height="${q.h}" rx="12" fill="${q.fill}" stroke="${q.stroke}" stroke-width="1"/>
                <text x="${q.x + 14}" y="${q.y + 19}" fill="${q.color}" opacity="0.65" font-size="9.5" font-weight="600" letter-spacing="0.1em" font-family="JetBrains Mono, monospace">${esc(q.label)}</text>
              </g>
            `).join("")}

            ${edgeSvg}

            ${state.knowledgePages.map((kp) => {
              const pos = topicPos[kp.id];
              const isSel = selectedNodeId === kp.id;
              const isConn = !hasFocus || connected.has(kp.id);
              const cnt = topicCounts[kp.topic] || kp.sourceIds.length;
              const radius = Math.min(34, 21 + Math.sqrt(cnt) * 0.72);
              const strokeCol = kp.disagreement ? "#e6c068" : "#5ad2f4";
              const shortLabel = kp.topic.split(" & ")[0];
              return `
                <g class="r3-map-node ${isConn ? "" : "r3-is-dimmed"}" data-r3m-node="${kp.id}">
                  <circle cx="${pos.x}" cy="${pos.y}" r="${radius + 7}" fill="none" stroke="${strokeCol}" stroke-opacity="${isSel ? 0.38 : 0.14}" stroke-width="1" stroke-dasharray="3 3"/>
                  <circle class="r3-node-ring" cx="${pos.x}" cy="${pos.y}" r="${isSel ? radius + 2 : radius}" fill="${isSel ? "rgba(90,210,244,0.22)" : "#0c1220"}" stroke="${strokeCol}" stroke-width="${isSel ? 2.5 : 1.7}"/>
                  <text x="${pos.x}" y="${pos.y + 4}" text-anchor="middle" fill="#eef2fa" font-size="11.5" font-weight="600" font-family="JetBrains Mono, monospace">${cnt}</text>
                  ${renderPillLabel(pos.x, pos.y + radius + 17, shortLabel, {
                    fontSize: 10.5,
                    weight: 600,
                    color: isSel ? "#ffffff" : "#dfe7f5",
                    border: isSel ? strokeCol : "rgba(180,210,255,0.22)",
                    bg: "rgba(9, 13, 24, 0.94)",
                  })}
                </g>
              `;
            }).join("")}

            ${state.items.map((it) => {
              const pos = sourcePos[it.id];
              if (!pos) return "";
              const isSel = selectedNodeId === it.id;
              const isConn = !hasFocus || connected.has(it.id);
              const fill = statusColor(it.status);
              return `
                <g class="r3-map-node ${isConn ? "" : "r3-is-dimmed"}" data-r3m-node="${it.id}">
                  ${isSel ? `<circle cx="${pos.x}" cy="${pos.y}" r="14" fill="${fill}" opacity="0.2"/>` : ""}
                  <circle class="r3-node-ring" cx="${pos.x}" cy="${pos.y}" r="${isSel ? 9.5 : 7}" fill="${fill}" stroke="#070911" stroke-width="2"/>
                  ${renderPillLabel(pos.x, pos.y + 20, truncate(it.title, 21), {
                    fontSize: 9.2,
                    color: isSel ? "#ffffff" : "#b8c4da",
                    border: isSel ? fill : "rgba(180,210,255,0.14)",
                    bg: "rgba(7, 9, 17, 0.9)",
                  })}
                </g>
              `;
            }).join("")}
          </svg>

          <div class="r3-map-legend">
            <div class="r3-legend-group">
              <span class="r3-legend-item"><span class="r2-dot ok"></span>Ready</span>
              <span class="r3-legend-item"><span class="r2-dot working"></span>Working</span>
              <span class="r3-legend-item"><span class="r2-dot gold"></span>Needs fix</span>
            </div>
            <div class="r3-legend-group">
              <span class="r3-legend-item"><span class="r3-legend-line"></span>Source-supported</span>
              <span class="r3-legend-item"><span class="r3-legend-line is-dis"></span>Unresolved disagreement</span>
            </div>
          </div>
        </div>

        <aside class="r3-map-inspector" aria-label="Knowledge map inspector">
          ${selectedKp ? `
            <div class="r3-insp-head">
              <span class="r2-eyebrow" style="margin:0">${esc(selectedKp.domain)}</span>
              <span class="r3-status-pill is-sup">${(topicCounts[selectedKp.topic] || selectedKp.sourceIds.length).toLocaleString()} indexed</span>
            </div>
            <h3 class="r3-insp-title">${esc(selectedKp.topic)}</h3>
            <p class="r3-insp-summary">${esc(selectedKp.summary)}</p>

            ${selectedKp.disagreement ? `
              <div class="r2-dis-box" style="margin:10px 0 0">
                <strong>${esc(selectedKp.disagreement.title)}</strong>
                <div class="r3-dis-stack">
                  <div class="r3-dis-side">
                    <div style="font-weight:600;color:#eef2fa">${esc(selectedKp.disagreement.sideA.label)}</div>
                    <div class="r2-muted" style="margin:2px 0 4px">${esc(truncate(selectedKp.disagreement.sideA.position, 118))}</div>
                    <button type="button" class="r2-cite-link" style="font-size:11px" data-r3m-open-item="${selectedKp.disagreement.sideA.sourceId}">Open source →</button>
                  </div>
                  <div class="r3-dis-side">
                    <div style="font-weight:600;color:#eef2fa">${esc(selectedKp.disagreement.sideB.label)}</div>
                    <div class="r2-muted" style="margin:2px 0 4px">${esc(truncate(selectedKp.disagreement.sideB.position, 118))}</div>
                    <button type="button" class="r2-cite-link" style="font-size:11px" data-r3m-open-item="${selectedKp.disagreement.sideB.sourceId}">Open source →</button>
                  </div>
                </div>
              </div>
            ` : ""}

            <div class="r3-insp-sec">
              <p class="r3-insp-sec-title">Key sources in cluster</p>
              <div class="r3-insp-list">
                ${selectedKp.sourceIds.map((sid) => {
                  const s = store.getItem(sid);
                  if (!s) return "";
                  return `
                    <button type="button" class="r3-insp-item" data-r3m-node="${s.id}">
                      <div style="min-width:0">
                        <div class="r3-insp-item-title">${esc(s.title)}</div>
                        <div class="r3-insp-item-sub">${esc(s.publisher)} · ${esc(statusLabel(s.status))}</div>
                      </div>
                      <span class="r2-dot ${statusGroup(s.status) === "ready" ? "ok" : statusGroup(s.status) === "needs_fix" ? "gold" : "working"}" style="margin-top:5px"></span>
                    </button>
                  `;
                }).join("")}
              </div>
            </div>

            <div class="r3-insp-actions">
              <button type="button" class="r2-btn primary sm" data-r3m-open-topic="${selectedKp.id}">Read Topic Page →</button>
              <button type="button" class="r2-btn sm" data-r3m-filter-topic="${esc(selectedKp.topic)}">Filter Library</button>
            </div>
          ` : selectedItem ? `
            <div class="r3-insp-head">
              <span class="r3-status-pill is-${statusGroup(selectedItem.status)}">${esc(statusLabel(selectedItem.status))}</span>
              <span class="r2-mono r2-muted">${selectedItem.rating ? `${selectedItem.rating.overall.toFixed(1)} / 5` : esc(selectedItem.coverage)}</span>
            </div>
            <h3 class="r3-insp-title">${esc(selectedItem.title)}</h3>
            <div class="r3-insp-meta">${esc(selectedItem.domain)} · ${esc(selectedItem.publisher)} · ${selectedItem.readMinutes}m</div>
            <p class="r3-insp-summary">${esc(selectedItem.status === "ready" ? selectedItem.briefSummary : selectedItem.blockerHeadline || selectedItem.stageLabel)}</p>

            ${connectedRels.length ? `
              <div class="r3-insp-sec">
                <p class="r3-insp-sec-title">Connected relationships (${connectedRels.length})</p>
                <div class="r3-insp-list">
                  ${connectedRels.map((rel) => `
                    <button type="button" class="r3-insp-item" data-r3m-node="${rel.other.id}">
                      <div style="min-width:0">
                        <div style="margin-bottom:3px">
                          <span class="r3-status-pill ${rel.type === "Unresolved disagreement" ? "is-dis" : "is-sup"}" style="font-size:9px;padding:1px 6px">${esc(rel.type)}</span>
                        </div>
                        <div class="r3-insp-item-title">${esc(rel.other.title)}</div>
                        <div class="r3-insp-item-sub">${esc(truncate(rel.explanation, 92))}</div>
                      </div>
                    </button>
                  `).join("")}
                </div>
              </div>
            ` : ""}

            <div class="r3-insp-sec">
              <p class="r3-insp-sec-title">Topic clusters</p>
              <div style="display:flex;gap:6px;flex-wrap:wrap">
                ${selectedItem.topics.map((t) => {
                  const kp = store.getTopicPage(t);
                  return kp
                    ? `<button type="button" class="r2-chip" data-r3m-node="${kp.id}">⟠ ${esc(t)}</button>`
                    : `<span class="r2-chip">${esc(t)}</span>`;
                }).join("")}
              </div>
            </div>

            <div class="r3-insp-actions">
              <button type="button" class="r2-btn primary sm" data-r3m-open-item="${selectedItem.id}">${selectedItem.status === "needs_fix" ? "Open Recovery Page →" : "Read Full Page →"}</button>
              ${selectedItem.url ? `<a class="r2-btn sm" href="${esc(selectedItem.url)}" target="_blank" rel="noopener noreferrer">Open original ↗</a>` : ""}
            </div>
          ` : `
            <p class="r2-eyebrow">Explorer Inspector</p>
            <h3 class="r3-insp-title">Select a topic or source</h3>
            <p class="r3-insp-summary">Click any concentric Topic cluster or Source dot on the map to dim unrelated items, highlight connected relationships, and inspect evidence summaries.</p>
            <div class="r3-insp-sec">
              <p class="r3-insp-sec-title">Jump to a topic</p>
              <div class="r3-insp-list">
                ${state.knowledgePages.map((kp) => `
                  <button type="button" class="r3-insp-item" data-r3m-node="${kp.id}">
                    <div class="r3-insp-item-title">${esc(kp.topic)}</div>
                    <span class="r2-mono r2-muted">${topicCounts[kp.topic] || kp.sourceIds.length}</span>
                  </button>
                `).join("")}
              </div>
            </div>
          `}
        </aside>
      </div>
    `;
  }

  function bindUpgradedMapEvents(root, ui, store, cbs) {
    root.querySelectorAll("[data-r3m-node]").forEach((el) => {
      el.addEventListener("click", (e) => {
        e.stopPropagation();
        ui.mapNodeId = el.dataset.r3mNode;
        cbs.patchMap();
      });
    });
    root.querySelectorAll("[data-r3m-bg]").forEach((el) => {
      el.addEventListener("click", () => {
        if (ui.mapNodeId) {
          ui.mapNodeId = null;
          cbs.patchMap();
        }
      });
    });
    const resetBtn = root.querySelector("[data-r3m-reset]");
    if (resetBtn) resetBtn.addEventListener("click", () => {
      ui.mapNodeId = null;
      cbs.patchMap();
    });
    root.querySelectorAll("[data-r3m-edge]").forEach((b) => {
      b.addEventListener("click", () => {
        ui.mapEdgeFilter = b.dataset.r3mEdge;
        cbs.patchMap();
      });
    });
    root.querySelectorAll("[data-r3m-open-item]").forEach((b) => {
      b.addEventListener("click", () => cbs.openItem(b.dataset.r3mOpenItem));
    });
    root.querySelectorAll("[data-r3m-open-topic]").forEach((b) => {
      b.addEventListener("click", () => cbs.openTopic(b.dataset.r3mOpenTopic));
    });
    root.querySelectorAll("[data-r3m-filter-topic]").forEach((b) => {
      b.addEventListener("click", () => cbs.filterTopic(b.dataset.r3mFilterTopic));
    });
  }

  /* ------------------------------------------------------------------------
   * 4. ENGINE WITH LIVE-PATCHABLE USAGE & LEDGER ZONE
   * --------------------------------------------------------------------- */
  function renderEngineUsageAndLedger(store) {
    const state = store.getState();
    const eng = state.engine;
    const usage = store.getUsageSummary();
    const counts = store.getCounts();
    const activeP = store.getActiveProvider();

    return `
      <section class="r2-usage-strip" aria-label="Honest usage summary">
        <div class="r2-usage-cell">
          <small>Measured (ChatGPT)</small>
          <strong class="tabular">${(usage.measuredIn + usage.measuredOut).toLocaleString()} tok</strong>
          <span>${usage.measuredCount} provider-reported</span>
        </div>
        <div class="r2-usage-cell">
          <small>Local Estimate (agy)</small>
          <strong class="tabular">~${(usage.estIn + usage.estOut).toLocaleString()} tok</strong>
          <span>${usage.estCount} unmeasured estimate</span>
        </div>
        <div class="r2-usage-cell">
          <small>Unavailable / Unknown</small>
          <strong class="tabular is-gold">${usage.unavailableCount}</strong>
          <span>interrupted or failed</span>
        </div>
        <div class="r2-usage-cell">
          <small>24h Admissions · Queue</small>
          <strong class="tabular">${eng.admitted24h} / ${eng.workloadCap}</strong>
          <span>${counts.working} active · ${counts.needsFix} need fix</span>
        </div>
      </section>

      <section class="r2-set-card" style="margin-top:18px">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;flex-wrap:wrap;gap:8px">
          <h3 style="margin:0">Attempt &amp; Usage Ledger</h3>
          <span class="r2-mono r2-muted">Active: ${esc(activeP.name)} · ${esc(activeP.activeModel)}</span>
        </div>
        <div class="r2-table-scroll">
          <table class="r2-table">
            <thead><tr><th>Time</th><th>Source Item</th><th>Stage</th><th>Provider / Model</th><th>Status</th><th>Usage Signal</th></tr></thead>
            <tbody>
              ${state.attempts.slice(0, 12).map((a) => `
                <tr>
                  <td class="r2-mono r2-muted">${esc(a.at)}</td>
                  <td>${esc(a.itemTitle)}<div class="r2-muted" style="font-size:11px">${esc(a.note)}</div></td>
                  <td class="r2-mono">${esc(a.stage)}</td>
                  <td class="r2-mono">${esc(a.provider)} / ${esc(a.model)}</td>
                  <td class="is-${a.status}">${esc(a.status)}</td>
                  <td class="r2-mono">${a.usageOrigin === "provider_reported" ? `${(a.inTok + a.outTok).toLocaleString()} tok (measured)` : a.usageOrigin === "local_estimate" ? `~${(a.inTok + a.outTok).toLocaleString()} tok (est.)` : a.usageOrigin === "not_applicable" ? "No inference" : a.usageOrigin === "pending" ? "Running…" : "Unavailable"}</td>
                </tr>
              `).join("")}
            </tbody>
          </table>
        </div>
        <p class="r2-muted" style="font-size:11.5px;margin:10px 0 0">Private notes remain local on this device and are physically excluded from every inference payload. No paid fallback or automatic provider switching is ever enabled.</p>
      </section>
    `;
  }

  function renderFullEngineBodyR3(store) {
    const state = store.getState();
    const eng = state.engine;
    return `
      <div class="r2-eng-wrap">
        <div class="r2-eng-head">
          <div>
            <p class="r2-eyebrow">Engine &amp; Processing Settings</p>
            <h1 class="r2-h1">Analysis Engine</h1>
            <p class="r2-sub">Switch providers, pick models, review honest usage signals, and configure schedules and personal capture policies. Changes apply to future attempts only.</p>
          </div>
          <div class="r2-eng-head-actions">
            <button type="button" class="r2-btn" data-r2e-refresh>${eng.modelRefreshState === "loading" ? "Refreshing…" : "Refresh models"}</button>
            <button type="button" class="r2-btn ${eng.analysisEnabled ? "" : "primary"}" data-r2e-toggle-analysis>${eng.analysisEnabled ? "Pause background worker" : "Resume background worker"}</button>
          </div>
        </div>

        <div class="r2-eng-providers">
          ${Object.values(PROVIDERS).map((prov) => {
            const ps = eng.providerState[prov.id];
            const isActive = eng.provider === prov.id;
            return `
              <section class="r2-prov-card ${isActive ? "is-active" : ""}">
                <div class="r2-prov-top">
                  <div>
                    <h3>${esc(prov.name)}</h3>
                    <div class="r2-prov-route">${esc(prov.routeLabel)}</div>
                  </div>
                  ${isActive
                    ? `<span class="r2-pill is-active">Active</span>`
                    : `<button type="button" class="r2-btn sm" data-r2e-provider="${prov.id}">Use ${esc(prov.shortLabel)}</button>`}
                </div>
                <p class="r2-prov-note">${esc(prov.isolationNote)}</p>
                <div class="r2-prov-toggles">
                  <button type="button" class="r2-btn sm" data-r2e-conn="${prov.id}">
                    <span class="r2-dot ${ps.connected ? "ok" : "gold"}"></span>
                    ${ps.connected ? "Connected" : "Disconnected"}
                  </button>
                  <button type="button" class="r2-btn sm" data-r2e-consent="${prov.id}">
                    ${ps.consented ? "✓ Usage consent confirmed" : "Confirm usage consent"}
                  </button>
                </div>
                <div class="r2-model-grid">
                  ${prov.models.map((m) => `
                    <button type="button" class="r2-model-row ${ps.selectedModel === m.slug ? "is-selected" : ""}" data-r2e-model="${prov.id}:${m.slug}">
                      <span class="r2-mono">${esc(m.slug)}</span>
                      <span class="r2-muted">${esc(m.tier)} · ${esc(m.context)}</span>
                    </button>
                  `).join("")}
                </div>
                <div class="r2-prov-foot">
                  <span>${esc(prov.usageModeLabel)}</span>
                  <span class="r2-muted">Updated ${esc(eng.lastModelRefreshedAt)}</span>
                </div>
              </section>
            `;
          }).join("")}
        </div>

        <div class="r2-eng-settings-grid" style="margin-bottom:18px">
          <section class="r2-set-card">
            <h3>Reading &amp; Scheduling</h3>
            <div class="r2-set-row">
              <div><strong>Explanation depth</strong><span>Applies to future analyses · ${esc(DEPTH_PROFILES[eng.depth].detailWords)}</span></div>
              <select class="r2-select" style="width:auto" data-r2e-depth>
                ${Object.values(DEPTH_PROFILES).map((d) => `<option value="${d.key}" ${eng.depth === d.key ? "selected" : ""}>${d.label}</option>`).join("")}
              </select>
            </div>
            <div class="r2-set-row">
              <div><strong>Daily reading budget</strong><span>Caps Today’s Selection without backlog</span></div>
              <select class="r2-select" style="width:auto" data-r2e-budget>
                ${[10, 15, 20, 30, 45].map((m) => `<option value="${m}" ${eng.readingBudgetMinutes === m ? "selected" : ""}>${m} min</option>`).join("")}
              </select>
            </div>
            <div class="r2-set-row">
              <div><strong>Allowed background hours</strong><span>${esc(eng.timezone)} · manual Process Now overrides hours</span></div>
              <div style="display:flex;gap:6px;align-items:center">
                <input class="r2-input r2-mono" style="width:76px;padding:5px 7px" value="${esc(eng.scheduleStart)}" data-r2e-sched="scheduleStart" />
                <span>–</span>
                <input class="r2-input r2-mono" style="width:76px;padding:5px 7px" value="${esc(eng.scheduleEnd)}" data-r2e-sched="scheduleEnd" />
              </div>
            </div>
            <div class="r2-set-row">
              <div><strong>Rolling 24h workload cap</strong><span>Operational brake, not a provider balance</span></div>
              <input class="r2-input r2-mono" type="number" min="1" max="200" style="width:84px;padding:5px 7px" value="${eng.workloadCap}" data-r2e-sched="workloadCap" />
            </div>
          </section>

          <section class="r2-set-card">
            <h3>Personal Capture &amp; Safety Policy</h3>
            <div class="r2-set-row">
              <div><strong>Auto-approve ordinary HTTPS links</strong><span>Private IPs and unsafe hosts stay blocked always</span></div>
              <button type="button" class="r2-btn sm" data-r2e-policy="autoApprovePersonalLinks">${eng.autoApprovePersonalLinks ? "On" : "Off"}</button>
            </div>
            <div class="r2-set-row">
              <div><strong>Respect robots.txt on personal captures</strong><span>Default off; scheduled discovery remains strict</span></div>
              <button type="button" class="r2-btn sm" data-r2e-policy="respectPersonalRobots">${eng.respectPersonalRobots ? "Strict" : "Off"}</button>
            </div>
            <div class="r2-set-row">
              <div><strong>Download &amp; extraction ceilings</strong><span>One-time 4 MB override per item from Needs Fix</span></div>
              <span class="r2-mono r2-muted">512 KB / 40k ch</span>
            </div>
            <div class="r2-set-row" style="align-items:flex-start;flex-direction:column;gap:8px">
              <strong>Saved host approvals</strong>
              <div style="display:flex;gap:6px;flex-wrap:wrap">
                ${eng.approvedHosts.length
                  ? eng.approvedHosts.map((h) => `<button type="button" class="r2-chip" data-r2e-revoke="${esc(h)}">${esc(h)} ×</button>`).join("")
                  : `<span class="r2-muted">No explicitly saved hosts.</span>`}
              </div>
            </div>
          </section>
        </div>

        <div data-r3-usage-zone>${renderEngineUsageAndLedger(store)}</div>
      </div>
    `;
  }

  function patchEngineUsageZone(root, store) {
    const zone = root.querySelector("[data-r3-usage-zone]");
    if (zone) zone.innerHTML = renderEngineUsageAndLedger(store);
  }

  window.HolocronR3 = {
    renderCaptureBar,
    renderCaptureOverlay,
    updateCaptureOverlay,
    bindCaptureEvents,
    renderNeedsFixPulseCard,
    renderNeedsFixWorkbench,
    bindNeedsFixEvents,
    renderUpgradedMap,
    bindUpgradedMapEvents,
    renderFullEngineBody: renderFullEngineBodyR3,
    patchEngineUsageZone,
    bindFullEngineEvents: window.HolocronR2.bindFullEngineEvents,
    statusLabel,
    statusGroup,
    statusColor,
  };
})();
