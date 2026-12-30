/* Concept B · INSTRUMENT — High-Density Precision Split Desk
 * Hypothesis: Keeping the queue/index persistently visible beside a full-height native
 * reader & recovery canvas eliminates slide-over disorientation and speeds triage.
 */
(function () {
  "use strict";

  window.HolocronConcepts = window.HolocronConcepts || {};

  window.HolocronConcepts.B = function mountInstrument(root, store) {
    const { escapeHtml: esc, formatBytes, analyzeCaptureInput } = window.HolocronEngine;
    const { PROVIDERS, DEPTH_PROFILES, CAPTURE_PRESETS } = window.HolocronData;

    let ui = {
      section: "today", // today | library | needs_fix | knowledge | engine
      sidebarCollapsed: false,
      focusMode: false,
      selectedItemId: "src-1",
      selectedTopicId: "kp-economics",
      detailTab: "overview", // overview | detailed | citations | notes
      activeClaimId: null,
      spotlightPassageId: null,
      mobDetailOpen: false,
      searchQuery: "",
      captureRaw: "",
      captureNote: "",
      captureOpen: false,
      captureScope: "both",
      captureDestUrl: "",
      captureTitle: "",
      captureAttribution: "",
      captureCoverage: "excerpt",
      unblockDrafts: {},
    };

    function listItemsForSection() {
      const state = store.getState();
      if (ui.section === "today") {
        return state.items.filter((i) => (i.inToday && !i.dismissed) || i.status === "needs_fix" || ["queued", "acquiring", "analyzing", "waiting_for_inference"].includes(i.status));
      }
      if (ui.section === "needs_fix") {
        return state.items.filter((i) => i.status === "needs_fix" || i.status === "waiting_for_inference");
      }
      return store.searchLibrary(ui.searchQuery, { status: "all" });
    }

    function ensureSelected(items) {
      if (!items.length) return null;
      const found = items.find((i) => i.id === ui.selectedItemId);
      if (found) return found;
      ui.selectedItemId = items[0].id;
      return items[0];
    }

    function renderRail() {
      const c = store.getCounts();
      const p = store.getActiveProvider();
      const dotCls = c.analyzing > 0 ? "working proto-dot-pulse" : !p.canRunAnalysis ? "needs_fix" : "ready";

      return `
        <aside class="cb-rail" aria-label="Workspace navigation">
          <div class="cb-rail-top">
            <span class="cb-brand">
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" class="${c.analyzing > 0 ? "proto-spin-slow" : ""}" aria-hidden="true">
                <polygon points="12,2 21,7 21,17 12,22 3,17 3,7" stroke="#4cc9f0" stroke-width="1.6"/>
                <circle cx="12" cy="12" r="2.5" fill="#e5a93b"/>
              </svg>
              <span class="cb-hide-collapsed">Holocron</span>
            </span>
            <button type="button" class="cb-collapse-btn" data-toggle-rail title="Toggle rail ([)">${ui.sidebarCollapsed ? "»" : "«"}</button>
          </div>
          <nav class="cb-rail-nav">
            <button type="button" class="cb-rail-btn ${ui.section === "today" ? "is-active" : ""}" data-section="today">
              <span class="cb-rail-btn-left"><span class="cb-rail-icon">◈</span><span class="cb-hide-collapsed">Today &amp; Queue</span></span>
              <span class="cb-count kyber cb-hide-collapsed">${c.today}</span>
            </button>
            <button type="button" class="cb-rail-btn ${ui.section === "needs_fix" ? "is-active" : ""}" data-section="needs_fix">
              <span class="cb-rail-btn-left"><span class="cb-rail-icon">!</span><span class="cb-hide-collapsed">Needs Fix</span></span>
              <span class="cb-count ${c.needsFix ? "amber" : ""} cb-hide-collapsed" data-cb-fix-count>${c.needsFix}</span>
            </button>
            <button type="button" class="cb-rail-btn ${ui.section === "library" ? "is-active" : ""}" data-section="library">
              <span class="cb-rail-btn-left"><span class="cb-rail-icon">≡</span><span class="cb-hide-collapsed">Library</span></span>
              <span class="cb-count cb-hide-collapsed">${c.total}</span>
            </button>
            <button type="button" class="cb-rail-btn ${ui.section === "knowledge" ? "is-active" : ""}" data-section="knowledge">
              <span class="cb-rail-btn-left"><span class="cb-rail-icon">⟠</span><span class="cb-hide-collapsed">Knowledge</span></span>
              <span class="cb-count cb-hide-collapsed">${store.getState().knowledgePages.length}</span>
            </button>
          </nav>
          <div class="cb-rail-engine">
            <button type="button" class="cb-engine-tile ${ui.section === "engine" ? "is-active" : ""}" data-section="engine">
              <div style="display:flex;align-items:center;gap:6px;font-size:12px;font-weight:600">
                <span class="cb-dot ${dotCls}" data-cb-live-dot></span>
                <span class="cb-hide-collapsed">${esc(p.shortLabel)}</span>
              </div>
              <div class="cb-hide-collapsed" style="font-family:var(--cb-mono);font-size:10.5px;color:var(--cb-ink-3);overflow:hidden;text-overflow:ellipsis;white-space:nowrap" data-cb-live-model>${esc(p.activeModel)}</div>
              <div class="cb-hide-collapsed" style="font-size:11px;color:${c.analyzing ? "var(--cb-kyber)" : "var(--cb-ink-3)"}" data-cb-live-state>${c.analyzing ? `Analyzing ${c.analyzing}…` : store.getState().engine.analysisEnabled ? "Idle · Ready" : "Paused"}</div>
            </button>
          </div>
        </aside>
      `;
    }

    function renderCaptureDrawer() {
      if (!ui.captureOpen && !ui.captureRaw.trim()) return "";
      const check = analyzeCaptureInput(ui.captureRaw, store.getState().items);
      let body = "";

      if (check.kind === "single_url") {
        body = `
          <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap">
            <span style="font-size:12.5px">${check.duplicate ? `Duplicate: <strong>${esc(check.duplicate.title)}</strong>` : `Single URL ready to queue: <code style="font-family:var(--cb-mono);color:var(--cb-kyber)">${esc(check.url)}</code>`}</span>
            <button type="button" class="cb-btn primary" data-cb-submit="single">${check.duplicate ? "Select existing" : "Queue URL"}</button>
          </div>
        `;
      } else if (check.kind === "batch") {
        body = `
          <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:8px;flex-wrap:wrap">
            <span style="font-family:var(--cb-mono);font-size:11px;color:var(--cb-ink-2)">BATCH · ${check.validCount} VALID · ${check.duplicateCount} DUP · ${check.invalidCount} INVALID</span>
            <button type="button" class="cb-btn primary" data-cb-submit="batch" ${check.validCount === 0 ? "disabled" : ""}>Queue ${check.validCount} valid</button>
          </div>
          ${check.lines.map((l) => `
            <div style="display:flex;justify-content:space-between;gap:10px;padding:4px 0;border-bottom:1px solid var(--cb-line);font-size:11.5px">
              <span style="font-family:var(--cb-mono);overflow-wrap:anywhere">${esc(l.raw)}</span>
              <span style="color:${l.status === "valid" ? "var(--cb-ok)" : l.status === "duplicate" ? "var(--cb-kyber)" : "var(--cb-amber)"}">${esc(l.reason)}</span>
            </div>
          `).join("")}
        `;
      } else if (check.kind === "social_post_with_links") {
        if (!ui.captureDestUrl || !check.links.includes(ui.captureDestUrl)) ui.captureDestUrl = check.links[0];
        body = `
          <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px">
            ${[["article", "Article only"], ["post", "Post only"], ["both", "Both (2 items)"]].map(([k, lbl]) => `
              <button type="button" class="cb-btn ${ui.captureScope === k ? "primary" : ""}" data-cb-scope="${k}">${lbl}</button>
            `).join("")}
            ${ui.captureScope !== "post" ? `
              <select class="cb-select" style="width:auto;min-width:240px" data-cb-field="captureDestUrl">
                ${check.links.map((u) => `<option value="${esc(u)}" ${u === ui.captureDestUrl ? "selected" : ""}>${esc(u)}</option>`).join("")}
              </select>
            ` : ""}
            <select class="cb-select" style="width:auto" data-cb-field="captureCoverage">
              <option value="full" ${ui.captureCoverage === "full" ? "selected" : ""}>full</option>
              <option value="excerpt" ${ui.captureCoverage === "excerpt" ? "selected" : ""}>excerpt</option>
              <option value="abstract-only" ${ui.captureCoverage === "abstract-only" ? "selected" : ""}>abstract-only</option>
            </select>
            <button type="button" class="cb-btn primary" data-cb-submit="social">Confirm &amp; save</button>
          </div>
          <div style="font-size:11.5px;color:var(--cb-ink-3)">Discovery context and article claims stay separate. Private notes remain local.</div>
        `;
      } else if (check.kind === "plain_prose") {
        body = `
          <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
            <input class="cb-input" style="max-width:210px" data-cb-field="captureTitle" value="${esc(ui.captureTitle)}" placeholder="Title (optional)" />
            <input class="cb-input" style="max-width:190px" data-cb-field="captureAttribution" value="${esc(ui.captureAttribution)}" placeholder="Author (optional)" />
            <select class="cb-select" style="width:auto" data-cb-field="captureCoverage">
              <option value="full" ${ui.captureCoverage === "full" ? "selected" : ""}>full</option>
              <option value="excerpt" ${ui.captureCoverage === "excerpt" ? "selected" : ""}>excerpt</option>
              <option value="abstract-only" ${ui.captureCoverage === "abstract-only" ? "selected" : ""}>abstract-only</option>
            </select>
            <button type="button" class="cb-btn primary" data-cb-submit="prose">Retain source text</button>
          </div>
        `;
      } else if (check.kind === "oversize_text") {
        body = `<div style="color:var(--cb-amber);font-size:12px">Input exceeds ${check.maxChars.toLocaleString()} chars (${check.charCount.toLocaleString()}). Nothing was clipped or queued.</div>`;
      } else {
        body = `<div style="font-size:11.5px;color:var(--cb-ink-3)">Paste a URL, multiline batch, social post with links, or source text — or pick a sample preset:</div>`;
      }

      return `
        <div class="cb-cap-drawer">
          <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin-bottom:8px">
            ${CAPTURE_PRESETS.map((pr) => `<button type="button" class="cb-btn xs ghost" style="border-color:var(--cb-line)" data-cb-preset="${pr.id}">${esc(pr.label)}</button>`).join("")}
            <div style="flex:1"></div>
            <button type="button" class="cb-btn xs ghost" data-cb-close-cap>Close</button>
          </div>
          <textarea class="cb-textarea" rows="3" data-cb-cap-textarea placeholder="Paste URL, batch (one per line), LinkedIn/X post, or excerpt…">${esc(ui.captureRaw)}</textarea>
          <div style="display:flex;gap:8px;align-items:center;margin:8px 0">
            <input class="cb-input" style="max-width:420px" data-cb-cap-note value="${esc(ui.captureNote)}" placeholder="Private note (local only, excluded from analysis)" />
          </div>
          <div data-cb-cap-preview>${body}</div>
        </div>
      `;
    }

    function renderTopbar() {
      const c = store.getCounts();
      return `
        <header class="cb-topbar">
          <div class="cb-cap-wrap">
            <span style="font-family:var(--cb-mono);color:var(--cb-kyber);font-size:12px">+</span>
            <input class="cb-cap-input" type="text" data-cb-quick-input placeholder="Drop URL or click to capture batch / social post / text… (C)" value="${esc(ui.captureRaw.includes("\n") ? "[multiline input in editor]" : ui.captureRaw)}" />
          </div>
          <button type="button" class="cb-btn" data-cb-open-cap>Capture</button>
          <button type="button" class="cb-btn ghost" data-section="needs_fix" style="color:${c.needsFix ? "var(--cb-amber)" : "var(--cb-ink-3)"}" data-cb-top-fix>${c.needsFix} fix</button>
          ${ui.section !== "engine" && ui.section !== "knowledge" ? `
            <button type="button" class="cb-btn ghost" data-toggle-focus title="Toggle Focus mode (F)">${ui.focusMode ? "Show list" : "Focus"}</button>
          ` : ""}
        </header>
        ${renderCaptureDrawer()}
      `;
    }

    function renderListPane(items, selected) {
      return `
        <div class="cb-list-pane" aria-label="Source list">
          <div class="cb-list-head">
            <span class="cb-list-title">${ui.section === "today" ? "Today & Queue" : ui.section === "needs_fix" ? "Needs Fix" : "Library"} · ${items.length}</span>
            <span style="font-family:var(--cb-mono);font-size:10px;color:var(--cb-ink-3)">J / K</span>
          </div>
          ${ui.section === "library" ? `
            <div style="padding:8px 10px;border-bottom:1px solid var(--cb-line)">
              <input class="cb-input" type="search" data-cb-search value="${esc(ui.searchQuery)}" placeholder="Filter library & passages… (/)" />
            </div>
          ` : ""}
          ${items.map((item) => {
            const isSel = selected && selected.id === item.id;
            const stCls = item.status === "ready" ? "ready" : item.status === "needs_fix" ? "needs_fix" : "working";
            const stLabel = item.status === "ready" ? `${item.readMinutes}m · ${item.coverage}` : item.status === "needs_fix" ? (item.blockerKind === "oversize_html" ? "512 KB limit" : "Sign-in blocked") : `${Math.min(100, item.progress || 10)}%`;
            return `
              <button type="button" class="cb-list-row ${isSel ? "is-selected" : ""} ${item.status === "needs_fix" ? "is-blocked" : ""}" data-select-item="${item.id}">
                <div class="cb-row-top">
                  <span style="display:inline-flex;align-items:center;gap:6px"><span class="cb-dot ${stCls}"></span>${esc(item.domain)}</span>
                  <span style="color:${item.status === "needs_fix" ? "var(--cb-amber)" : item.coverage === "truncated" || item.coverage === "abstract-only" ? "var(--cb-amber)" : "var(--cb-ink-3)"}">${esc(stLabel)}</span>
                </div>
                <div class="cb-row-title">${esc(item.title)}</div>
                <div class="cb-row-sub">${esc(item.status === "ready" ? item.briefSummary : item.status === "needs_fix" ? item.blockerHeadline : item.stageLabel)}</div>
              </button>
            `;
          }).join("")}
        </div>
      `;
    }

    function renderDetailCanvas(item) {
      if (!item) {
        return `<div class="cb-canvas"><div class="cb-canvas-body"><p style="color:var(--cb-ink-3)">Select an item from the list.</p></div></div>`;
      }

      if (item.status === "needs_fix") {
        const pct = item.blockerBytes ? Math.min(100, Math.round((item.blockerBytes / item.proposedLimitBytes) * 100)) : 35;
        const limitMark = item.blockerBytes ? Math.round((item.defaultLimitBytes / item.proposedLimitBytes) * 100) : 12;
        return `
          <div class="cb-canvas">
            <div class="cb-canvas-bar">
              <button type="button" class="cb-btn xs ghost cb-mob-back" data-mob-back>← Back</button>
              <span style="font-family:var(--cb-mono);font-size:11px;color:var(--cb-amber)">RECOVERY WORKBENCH · ${esc(item.id)}</span>
              ${item.url ? `<a class="cb-btn xs" href="${esc(item.url)}" target="_blank" rel="noopener noreferrer">Open original ↗</a>` : ""}
            </div>
            <div class="cb-canvas-body">
              <h1 class="cb-h1">${esc(item.title)}</h1>
              <div class="cb-meta-line"><span>${esc(item.publisher)}</span><span>${esc(item.domain)}</span><span>Observed ${esc(item.observedAt)}</span></div>
              <div class="cb-strip-warn"><strong>${esc(item.blockerHeadline)}</strong><br/>${esc(item.blockerDetail)}</div>
              ${item.blockerKind === "oversize_html" ? `
                <div class="cb-panel" style="margin-bottom:18px">
                  <div style="display:flex;justify-content:space-between;font-family:var(--cb-mono);font-size:11px;color:var(--cb-ink-2)">
                    <span>Response: ${formatBytes(item.blockerBytes)}</span>
                    <span>Default: 512 KB · Proposed one-time: 4.00 MB</span>
                  </div>
                  <div class="cb-gauge-track">
                    <div class="cb-gauge-fill" style="width:${pct}%"></div>
                    <div class="cb-gauge-mark" style="left:${limitMark}%" title="512 KB default"></div>
                  </div>
                  <p style="font-size:12px;color:var(--cb-ink-3);margin:8px 0 14px">One-time override applies only to this item’s next download. Separate 40,000-character extraction cap still applies and will mark retained evidence as <em>truncated</em> if hit.</p>
                  <button type="button" class="cb-btn amber" data-cb-retry-oversize="${item.id}">Retry with 4 MB limit (one-time)</button>
                </div>
              ` : `
                <div class="cb-panel">
                  <label style="display:block;font-size:12px;color:var(--cb-ink-2);margin-bottom:6px">1. Open the post above, then paste direct article URL or supplied text:</label>
                  <textarea class="cb-textarea" rows="4" data-cb-unblock-input="${item.id}" placeholder="https://… or pasted post text">${esc(ui.unblockDrafts[item.id] || "")}</textarea>
                  <div style="margin-top:10px;display:flex;justify-content:flex-end;gap:8px">
                    <button type="button" class="cb-btn amber" data-cb-unblock-submit="${item.id}">Unblock &amp; analyze</button>
                  </div>
                </div>
              `}
            </div>
          </div>
        `;
      }

      if (item.status !== "ready") {
        return `
          <div class="cb-canvas">
            <div class="cb-canvas-bar">
              <button type="button" class="cb-btn xs ghost cb-mob-back" data-mob-back>← Back</button>
              <span style="font-family:var(--cb-mono);font-size:11px;color:var(--cb-kyber)">LIVE PIPELINE · ${esc(item.status.toUpperCase())}</span>
            </div>
            <div class="cb-canvas-body">
              <h1 class="cb-h1">${esc(item.title)}</h1>
              <div class="cb-strip-info">
                <strong>${esc(item.stageLabel)}</strong> — updates automatically without reloading.
                <div class="cb-gauge-track" style="margin-top:10px"><div class="cb-gauge-fill" style="width:${Math.min(100, item.progress || 12)}%;background:var(--cb-kyber)"></div></div>
              </div>
              ${item.status === "waiting_for_inference" ? `<button type="button" class="cb-btn primary" data-cb-process-now="${item.id}">Process now</button>` : ""}
            </div>
          </div>
        `;
      }

      const activePassageId = ui.spotlightPassageId || (item.claims[0] && item.claims[0].passageId);
      let tabBody = "";

      if (ui.detailTab === "overview") {
        tabBody = `
          <p class="cb-prose" style="font-size:15.5px;color:#fff;margin-bottom:20px">${esc(item.briefSummary)}</p>
          <div style="border-top:1px solid var(--cb-line);padding-top:14px">
            <div style="font-family:var(--cb-mono);font-size:10.5px;color:var(--cb-ink-3);text-transform:uppercase;margin-bottom:10px">Takeaways (${item.takeaways.length})</div>
            ${item.takeaways.map((t) => `
              <div style="display:grid;grid-template-columns:108px minmax(0,1fr);gap:12px;padding:9px 0;border-bottom:1px solid var(--cb-line);font-size:13.5px">
                <span style="font-family:var(--cb-mono);font-size:10.5px;text-transform:uppercase;color:${t.kind === "claim" ? "var(--cb-ok)" : t.kind === "application" ? "var(--cb-amber)" : "var(--cb-kyber)"}">${esc(t.kind)}</span>
                <span>${esc(t.text)}</span>
              </div>
            `).join("")}
          </div>
          ${item.claims.length ? `
            <div style="margin-top:20px">
              <div style="font-family:var(--cb-mono);font-size:10.5px;color:var(--cb-ink-3);text-transform:uppercase;margin-bottom:8px">Jump to Cited Evidence</div>
              ${item.claims.map((c) => `
                <button type="button" class="cb-claim-card" data-cb-cite="${c.passageId}">
                  <div style="font-size:13px;color:var(--cb-ink);margin-bottom:3px">${esc(c.text)}</div>
                  <div style="font-family:var(--cb-mono);font-size:10.5px;color:var(--cb-kyber)">Passage #${c.passageId} →</div>
                </button>
              `).join("")}
            </div>
          ` : ""}
        `;
      } else if (ui.detailTab === "detailed") {
        tabBody = `<div class="cb-prose">${item.detailedSummary.split(/\n{2,}/).map((p) => `<p>${esc(p)}</p>`).join("")}</div>`;
      } else if (ui.detailTab === "citations") {
        tabBody = `
          <div class="cb-cite-split">
            <div>
              <div style="font-family:var(--cb-mono);font-size:10px;color:var(--cb-ink-3);text-transform:uppercase;margin-bottom:8px">Claims</div>
              ${item.claims.map((c) => `
                <button type="button" class="cb-claim-card ${activePassageId === c.passageId ? "is-active" : ""}" data-cb-cite="${c.passageId}">
                  <div style="font-size:12.5px;color:var(--cb-ink)">${esc(c.text)}</div>
                  <div style="font-family:var(--cb-mono);font-size:10px;color:var(--cb-kyber);margin-top:4px">Passage #${c.passageId}</div>
                </button>
              `).join("")}
            </div>
            <div class="cb-panel" style="padding:10px">
              <div style="font-family:var(--cb-mono);font-size:10px;color:var(--cb-ink-3);text-transform:uppercase;padding:4px 10px 8px">Retained Original Passages</div>
              ${item.passages.map((p) => `
                <div class="cb-passage-line ${activePassageId === p.id ? "is-spotlit" : ""}" data-cb-passage="${p.id}">
                  <span style="font-family:var(--cb-mono);font-size:11px;color:var(--cb-ink-3)">#${p.id}</span>
                  <span>${esc(p.text)}</span>
                </div>
              `).join("")}
            </div>
          </div>
        `;
      } else {
        tabBody = `
          <div class="cb-grid-2">
            <div class="cb-panel">
              <div style="font-family:var(--cb-mono);font-size:10px;color:var(--cb-ink-3);text-transform:uppercase;margin-bottom:10px">Connected Topics</div>
              ${item.topics.map((t) => {
                const kp = store.getTopicPage(t);
                return `<button type="button" class="cb-btn" style="width:100%;justify-content:flex-start;margin-bottom:6px" data-open-topic="${kp ? kp.id : ""}">⟠ ${esc(t)}</button>`;
              }).join("")}
              <div style="font-family:var(--cb-mono);font-size:10px;color:var(--cb-ink-3);text-transform:uppercase;margin:16px 0 8px">Ratings (${item.rating.overall.toFixed(1)} / 5)</div>
              ${["quality", "novelty", "alignment", "usefulness"].map((d) => `
                <div style="display:grid;grid-template-columns:80px 1fr 28px;gap:8px;align-items:center;font-size:12px;margin:5px 0">
                  <span style="text-transform:capitalize;color:var(--cb-ink-2)">${d}</span>
                  <input type="range" min="1" max="5" step="0.1" value="${item.rating[d]}" data-cb-rating="${item.id}:${d}" style="accent-color:var(--cb-kyber)" />
                  <span class="tabular" style="font-family:var(--cb-mono)">${item.rating[d].toFixed(1)}</span>
                </div>
              `).join("")}
            </div>
            <div class="cb-panel">
              <div style="font-family:var(--cb-mono);font-size:10px;color:var(--cb-ink-3);text-transform:uppercase;margin-bottom:8px">Personal Note (Local Only)</div>
              <textarea class="cb-textarea" rows="6" data-cb-note="${item.id}" placeholder="Your note never leaves this device…">${esc(item.privateNote || "")}</textarea>
            </div>
          </div>
        `;
      }

      return `
        <div class="cb-canvas">
          <div class="cb-canvas-bar">
            <div style="display:flex;align-items:center;gap:8px">
              <button type="button" class="cb-btn xs ghost cb-mob-back" data-mob-back>← List</button>
              <div class="cb-seg">
                ${[["overview", "Overview"], ["detailed", "Detailed"], ["citations", "Original & Citations"], ["notes", "Connections & Notes"]].map(([k, lbl]) => `
                  <button type="button" class="${ui.detailTab === k ? "is-active" : ""}" data-detail-tab="${k}">${lbl}</button>
                `).join("")}
              </div>
            </div>
            <div style="display:flex;align-items:center;gap:6px">
              <button type="button" class="cb-btn xs ghost" data-cb-fb="${item.id}:more" style="color:${item.feedback === "more" ? "var(--cb-kyber)" : ""}">↑ More</button>
              <button type="button" class="cb-btn xs ghost" data-cb-dismiss="${item.id}">Dismiss</button>
              ${item.url ? `<a class="cb-btn xs" href="${esc(item.url)}" target="_blank" rel="noopener noreferrer">Original ↗</a>` : ""}
            </div>
          </div>
          <div class="cb-canvas-body ${ui.detailTab === "citations" ? "is-wide" : ""}">
            <h1 class="cb-h1">${esc(item.title)}</h1>
            <div class="cb-meta-line">
              <span>${esc(item.publisher)}</span>
              <span>${esc(item.authors)}</span>
              <span>${item.readMinutes} min</span>
              <span style="color:${item.coverage === "full" ? "var(--cb-ok)" : "var(--cb-amber)"}">${esc(item.coverage)}</span>
              <span>${item.rating.overall.toFixed(1)} / 5</span>
            </div>
            ${item.coverageNote ? `<div class="cb-strip-warn">${esc(item.coverageNote)}</div>` : ""}
            ${item.discoveryContext && item.discoveryContext.commentary ? `<div class="cb-strip-info"><strong>Discovery context (${esc(item.discoveryContext.author)} · ${esc(item.discoveryContext.platform)}):</strong> “${esc(item.discoveryContext.commentary)}”</div>` : ""}
            ${tabBody}
          </div>
        </div>
      `;
    }

    function renderKnowledge() {
      const pages = store.getState().knowledgePages;
      const kp = pages.find((x) => x.id === ui.selectedTopicId) || pages[0];
      return `
        <div class="cb-split ${ui.mobDetailOpen ? "has-mob-detail" : ""}">
          <div class="cb-list-pane">
            <div class="cb-list-head"><span class="cb-list-title">Knowledge Pages · ${pages.length}</span></div>
            ${pages.map((p) => `
              <button type="button" class="cb-list-row ${kp.id === p.id ? "is-selected" : ""}" data-select-topic="${p.id}">
                <div class="cb-row-top"><span>${esc(p.domain)}</span><span>${p.sourceIds.length} sources</span></div>
                <div class="cb-row-title">${esc(p.topic)}</div>
                <div class="cb-row-sub">${p.disagreement ? "Contains unresolved disagreement" : esc(p.summary)}</div>
              </button>
            `).join("")}
          </div>
          <div class="cb-canvas">
            <div class="cb-canvas-bar">
              <button type="button" class="cb-btn xs ghost cb-mob-back" data-mob-back>← Topics</button>
              <span style="font-family:var(--cb-mono);font-size:11px;color:var(--cb-kyber)">TOPIC SYNTHESIS</span>
            </div>
            <div class="cb-canvas-body">
              <h1 class="cb-h1">${esc(kp.topic)}</h1>
              <p class="cb-prose">${esc(kp.summary)}</p>
              ${kp.disagreement ? `
                <div class="cb-strip-warn">
                  <strong>${esc(kp.disagreement.title)}</strong>
                  <div class="cb-grid-2" style="margin-top:10px">
                    <div><strong>${esc(kp.disagreement.sideA.label)}</strong><p style="margin:4px 0;color:var(--cb-ink)">${esc(kp.disagreement.sideA.position)}</p></div>
                    <div><strong>${esc(kp.disagreement.sideB.label)}</strong><p style="margin:4px 0;color:var(--cb-ink)">${esc(kp.disagreement.sideB.position)}</p></div>
                  </div>
                  <div style="margin-top:6px;font-size:11.5px;opacity:0.9">${esc(kp.disagreement.note)}</div>
                </div>
              ` : ""}
              <table class="cb-table" style="margin-top:18px">
                <thead><tr><th>Relationship</th><th>Source A</th><th>Source B</th><th>Basis</th></tr></thead>
                <tbody>
                  ${kp.relationships.map((r) => {
                    const a = store.getItem(r.from);
                    const b = store.getItem(r.to);
                    return `
                      <tr>
                        <td style="font-family:var(--cb-mono);font-size:10.5px;color:${r.type === "Unresolved disagreement" ? "var(--cb-amber)" : "var(--cb-kyber)"}">${esc(r.type)}</td>
                        <td><button type="button" class="cb-btn xs ghost" data-jump-item="${r.from}">${esc(a ? a.title.slice(0, 32) : r.from)} →</button></td>
                        <td><button type="button" class="cb-btn xs ghost" data-jump-item="${r.to}">${esc(b ? b.title.slice(0, 32) : r.to)} →</button></td>
                        <td style="color:var(--cb-ink-2)">${esc(r.explanation)}</td>
                      </tr>
                    `;
                  }).join("")}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      `;
    }

    function renderEngine() {
      const state = store.getState();
      const eng = state.engine;
      const usage = store.getUsageSummary();
      const activeP = store.getActiveProvider();

      return `
        <div class="cb-canvas" style="flex:1">
          <div class="cb-canvas-bar">
            <span style="font-family:var(--cb-mono);font-size:11px;color:var(--cb-kyber)">ENGINE &amp; TELEMETRY CONSOLE</span>
            <div style="display:flex;gap:8px;align-items:center">
              <button type="button" class="cb-btn xs" data-cb-refresh>${eng.modelRefreshState === "loading" ? "Refreshing…" : "Refresh models"}</button>
              <button type="button" class="cb-btn xs ${eng.analysisEnabled ? "" : "primary"}" data-cb-toggle-analysis>${eng.analysisEnabled ? "Pause worker" : "Resume worker"}</button>
            </div>
          </div>
          <div class="cb-canvas-body is-wide">
            <div class="cb-grid-2">
              ${Object.values(PROVIDERS).map((prov) => {
                const ps = eng.providerState[prov.id];
                const isActive = eng.provider === prov.id;
                return `
                  <div class="cb-panel ${isActive ? "is-active" : ""}">
                    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px">
                      <strong style="font-size:15px">${esc(prov.name)}</strong>
                      ${isActive ? `<span style="font-family:var(--cb-mono);font-size:10px;color:var(--cb-kyber)">ACTIVE</span>` : `<button type="button" class="cb-btn xs" data-cb-provider="${prov.id}">Select</button>`}
                    </div>
                    <div style="font-size:11.5px;color:var(--cb-ink-3);margin-bottom:10px">${esc(prov.routeLabel)}</div>
                    <div style="display:flex;gap:6px;margin-bottom:10px;flex-wrap:wrap">
                      <button type="button" class="cb-btn xs" data-cb-conn="${prov.id}">${ps.connected ? "Connected" : "Disconnected"}</button>
                      <button type="button" class="cb-btn xs" data-cb-consent="${prov.id}">${ps.consented ? "Consent OK" : "Needs consent"}</button>
                    </div>
                    <select class="cb-select" data-cb-model="${prov.id}">
                      ${prov.models.map((m) => `<option value="${m.slug}" ${ps.selectedModel === m.slug ? "selected" : ""}>${esc(m.slug)} — ${esc(m.tier)}</option>`).join("")}
                    </select>
                    <div style="font-size:11px;color:var(--cb-ink-3);margin-top:8px">${esc(prov.usageModeLabel)}</div>
                  </div>
                `;
              }).join("")}
            </div>

            <div class="cb-stat-strip">
              <div class="cb-stat-cell"><small>Measured (ChatGPT)</small><strong>${(usage.measuredIn + usage.measuredOut).toLocaleString()}</strong></div>
              <div class="cb-stat-cell"><small>Estimated (agy)</small><strong>~${(usage.estIn + usage.estOut).toLocaleString()}</strong></div>
              <div class="cb-stat-cell"><small>Unavailable</small><strong style="color:var(--cb-amber)">${usage.unavailableCount}</strong></div>
              <div class="cb-stat-cell"><small>24h Admissions</small><strong>${eng.admitted24h}/${eng.workloadCap}</strong></div>
            </div>

            <div class="cb-grid-2" style="margin-bottom:20px">
              <div class="cb-panel">
                <div style="font-family:var(--cb-mono);font-size:10px;color:var(--cb-ink-3);margin-bottom:10px">PREFERENCES</div>
                <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px">
                  <span>Explanation depth</span>
                  <select class="cb-select" style="width:auto" data-cb-depth>${Object.values(DEPTH_PROFILES).map((d) => `<option value="${d.key}" ${eng.depth === d.key ? "selected" : ""}>${d.label}</option>`).join("")}</select>
                </div>
                <div style="display:flex;justify-content:space-between;align-items:center">
                  <span>Daily budget</span>
                  <select class="cb-select" style="width:auto" data-cb-budget>${[10, 15, 20, 30].map((m) => `<option value="${m}" ${eng.readingBudgetMinutes === m ? "selected" : ""}>${m} min</option>`).join("")}</select>
                </div>
              </div>
              <div class="cb-panel">
                <div style="font-family:var(--cb-mono);font-size:10px;color:var(--cb-ink-3);margin-bottom:10px">PERSONAL CAPTURE POLICY</div>
                <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px">
                  <span>Auto-approve HTTPS links</span>
                  <button type="button" class="cb-btn xs" data-cb-policy="autoApprovePersonalLinks">${eng.autoApprovePersonalLinks ? "On" : "Off"}</button>
                </div>
                <div style="display:flex;justify-content:space-between;align-items:center">
                  <span>Respect robots.txt</span>
                  <button type="button" class="cb-btn xs" data-cb-policy="respectPersonalRobots">${eng.respectPersonalRobots ? "Strict" : "Off"}</button>
                </div>
              </div>
            </div>

            <div class="cb-table-wrap">
              <table class="cb-table">
                <thead><tr><th>Time</th><th>Item</th><th>Stage</th><th>Provider / Model</th><th>Status</th><th>Usage</th></tr></thead>
                <tbody>
                  ${state.attempts.slice(0, 10).map((a) => `
                    <tr>
                      <td style="font-family:var(--cb-mono);color:var(--cb-ink-3)">${esc(a.at)}</td>
                      <td>${esc(a.itemTitle)}</td>
                      <td style="font-family:var(--cb-mono);color:var(--cb-ink-2)">${esc(a.stage)}</td>
                      <td style="font-family:var(--cb-mono)">${esc(a.provider)} / ${esc(a.model)}</td>
                      <td style="color:${a.status === "completed" ? "var(--cb-ok)" : a.status === "blocked" || a.status === "failed" ? "var(--cb-amber)" : "var(--cb-kyber)"}">${esc(a.status)}</td>
                      <td style="font-family:var(--cb-mono)">${a.usageOrigin === "provider_reported" ? `${(a.inTok + a.outTok).toLocaleString()} tok` : a.usageOrigin === "local_estimate" ? `~${(a.inTok + a.outTok).toLocaleString()} est.` : a.usageOrigin === "not_applicable" ? "no inference" : "unavailable"}</td>
                    </tr>
                  `).join("")}
                </tbody>
              </table>
            </div>
            <p style="font-size:11.5px;color:var(--cb-ink-3);margin-top:12px">Active: ${esc(activeP.name)} · ${esc(activeP.activeModel)}. Private notes are excluded from every provider payload.</p>
          </div>
        </div>
      `;
    }

    function renderMobileNav() {
      const c = store.getCounts();
      return `
        <nav class="cb-mob-nav" aria-label="Mobile navigation">
          <button type="button" class="cb-mob-tab ${ui.section === "today" ? "is-active" : ""}" data-section="today">Today</button>
          <button type="button" class="cb-mob-tab ${ui.section === "needs_fix" ? "is-active" : ""}" data-section="needs_fix">Fix (${c.needsFix})</button>
          <button type="button" class="cb-mob-tab ${ui.section === "library" ? "is-active" : ""}" data-section="library">Library</button>
          <button type="button" class="cb-mob-tab ${ui.section === "engine" ? "is-active" : ""}" data-section="engine">Engine</button>
        </nav>
      `;
    }

    function render() {
      let body = "";
      if (ui.section === "knowledge") {
        body = renderKnowledge();
      } else if (ui.section === "engine") {
        body = renderEngine();
      } else {
        const items = listItemsForSection();
        const selected = ensureSelected(items);
        body = `
          <div class="cb-split ${ui.focusMode ? "is-focused" : ""} ${ui.mobDetailOpen ? "has-mob-detail" : ""}">
            ${renderListPane(items, selected)}
            ${renderDetailCanvas(selected)}
          </div>
        `;
      }

      root.innerHTML = `
        <div class="cb-shell ${ui.sidebarCollapsed ? "is-collapsed" : ""}">
          ${renderRail()}
          <div class="cb-workspace">
            ${renderTopbar()}
            ${body}
          </div>
          ${renderMobileNav()}
        </div>
      `;
      bindEvents();
    }

    function bindEvents() {
      root.querySelectorAll("[data-section]").forEach((btn) => {
        btn.addEventListener("click", () => {
          ui.section = btn.dataset.section;
          ui.mobDetailOpen = false;
          render();
        });
      });

      const railBtn = root.querySelector("[data-toggle-rail]");
      if (railBtn) railBtn.addEventListener("click", () => { ui.sidebarCollapsed = !ui.sidebarCollapsed; render(); });

      const focusBtn = root.querySelector("[data-toggle-focus]");
      if (focusBtn) focusBtn.addEventListener("click", () => { ui.focusMode = !ui.focusMode; render(); });

      root.querySelectorAll("[data-select-item]").forEach((btn) => {
        btn.addEventListener("click", () => {
          ui.selectedItemId = btn.dataset.selectItem;
          ui.mobDetailOpen = true;
          ui.spotlightPassageId = null;
          render();
        });
      });

      const mobBack = root.querySelector("[data-mob-back]");
      if (mobBack) mobBack.addEventListener("click", () => { ui.mobDetailOpen = false; render(); });

      root.querySelectorAll("[data-detail-tab]").forEach((btn) => {
        btn.addEventListener("click", () => { ui.detailTab = btn.dataset.detailTab; render(); });
      });

      root.querySelectorAll("[data-cb-cite]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const pid = Number(btn.dataset.cbCite);
          ui.spotlightPassageId = pid;
          ui.detailTab = "citations";
          render();
          requestAnimationFrame(() => {
            const el = root.querySelector(`[data-cb-passage="${pid}"]`);
            if (el) el.scrollIntoView({ behavior: "smooth", block: "center" });
          });
        });
      });

      root.querySelectorAll("[data-open-topic]").forEach((btn) => {
        btn.addEventListener("click", () => {
          if (btn.dataset.openTopic) ui.selectedTopicId = btn.dataset.openTopic;
          ui.section = "knowledge";
          ui.mobDetailOpen = true;
          render();
        });
      });

      root.querySelectorAll("[data-select-topic]").forEach((btn) => {
        btn.addEventListener("click", () => { ui.selectedTopicId = btn.dataset.selectTopic; ui.mobDetailOpen = true; render(); });
      });

      root.querySelectorAll("[data-jump-item]").forEach((btn) => {
        btn.addEventListener("click", () => {
          ui.selectedItemId = btn.dataset.jumpItem;
          ui.section = "library";
          ui.mobDetailOpen = true;
          render();
        });
      });

      root.querySelectorAll("[data-cb-fb]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const [id, v] = btn.dataset.cbFb.split(":");
          store.giveFeedback(id, v);
          render();
        });
      });

      root.querySelectorAll("[data-cb-dismiss]").forEach((btn) => {
        btn.addEventListener("click", () => {
          store.dismissFromToday(btn.dataset.cbDismiss);
          render();
        });
      });

      root.querySelectorAll("[data-cb-rating]").forEach((inp) => {
        inp.addEventListener("input", () => {
          const [id, dim] = inp.dataset.cbRating.split(":");
          store.updateRating(id, dim, inp.value);
          render();
        });
      });

      const noteEl = root.querySelector("[data-cb-note]");
      if (noteEl) noteEl.addEventListener("input", () => store.savePrivateNote(noteEl.dataset.cbNote, noteEl.value));

      const retryBtn = root.querySelector("[data-cb-retry-oversize]");
      if (retryBtn) retryBtn.addEventListener("click", () => { store.retryOversizeOnce(retryBtn.dataset.cbRetryOversize); render(); });

      const procBtn = root.querySelector("[data-cb-process-now]");
      if (procBtn) procBtn.addEventListener("click", () => { store.processNow(procBtn.dataset.cbProcessNow); render(); });

      const unblockInp = root.querySelector("[data-cb-unblock-input]");
      if (unblockInp) unblockInp.addEventListener("input", () => { ui.unblockDrafts[unblockInp.dataset.cbUnblockInput] = unblockInp.value; });

      const unblockSub = root.querySelector("[data-cb-unblock-submit]");
      if (unblockSub) unblockSub.addEventListener("click", () => {
        const id = unblockSub.dataset.cbUnblockSubmit;
        if (store.unblockWithInput(id, ui.unblockDrafts[id] || "").ok) {
          delete ui.unblockDrafts[id];
          render();
        }
      });

      const searchEl = root.querySelector("[data-cb-search]");
      if (searchEl) searchEl.addEventListener("input", () => {
        const pos = searchEl.selectionStart;
        ui.searchQuery = searchEl.value;
        render();
        const next = root.querySelector("[data-cb-search]");
        if (next) { next.focus(); next.setSelectionRange(pos, pos); }
      });

      // Capture bar & drawer
      const quickInp = root.querySelector("[data-cb-quick-input]");
      if (quickInp) {
        quickInp.addEventListener("focus", () => { if (!ui.captureOpen) { ui.captureOpen = true; render(); const ta = root.querySelector("[data-cb-cap-textarea]"); if (ta) ta.focus(); } });
      }
      const openCap = root.querySelector("[data-cb-open-cap]");
      if (openCap) openCap.addEventListener("click", () => { ui.captureOpen = !ui.captureOpen; render(); });
      const closeCap = root.querySelector("[data-cb-close-cap]");
      if (closeCap) closeCap.addEventListener("click", () => { ui.captureOpen = false; render(); });

      root.querySelectorAll("[data-cb-preset]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const p = CAPTURE_PRESETS.find((x) => x.id === btn.dataset.cbPreset);
          if (p) { ui.captureRaw = p.value; ui.captureOpen = true; render(); }
        });
      });

      const capTa = root.querySelector("[data-cb-cap-textarea]");
      if (capTa) capTa.addEventListener("input", () => {
        const pos = capTa.selectionStart;
        ui.captureRaw = capTa.value;
        render();
        const next = root.querySelector("[data-cb-cap-textarea]");
        if (next) { next.focus(); next.setSelectionRange(pos, pos); }
      });

      const capNote = root.querySelector("[data-cb-cap-note]");
      if (capNote) capNote.addEventListener("input", () => { ui.captureNote = capNote.value; });

      root.querySelectorAll("[data-cb-scope]").forEach((btn) => {
        btn.addEventListener("click", () => { ui.captureScope = btn.dataset.cbScope; render(); });
      });

      root.querySelectorAll("[data-cb-field]").forEach((el) => {
        el.addEventListener("change", () => { ui[el.dataset.cbField] = el.value; });
        el.addEventListener("input", () => { ui[el.dataset.cbField] = el.value; });
      });

      root.querySelectorAll("[data-cb-submit]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const mode = btn.dataset.cbSubmit;
          if (mode === "single") {
            const r = store.submitSingleUrl(ui.captureRaw, ui.captureNote);
            if (r.ok && r.item) ui.selectedItemId = r.item.id;
            ui.captureRaw = ""; ui.captureNote = ""; ui.captureOpen = false; render();
          } else if (mode === "batch") {
            const r = store.submitBatch(ui.captureRaw, ui.captureNote);
            if (r.ok) {
              ui.captureRaw = r.rejected.map((l) => l.raw).join("\n");
              if (!ui.captureRaw) ui.captureOpen = false;
              render();
            }
          } else if (mode === "social") {
            const r = store.submitSocialPost({ text: ui.captureRaw, scope: ui.captureScope, destinationUrl: ui.captureDestUrl, attribution: ui.captureAttribution, coverage: ui.captureCoverage, privateNote: ui.captureNote });
            if (r.ok) { ui.captureRaw = ""; ui.captureNote = ""; ui.captureOpen = false; render(); }
          } else if (mode === "prose") {
            const r = store.submitPastedText({ text: ui.captureRaw, title: ui.captureTitle, attribution: ui.captureAttribution, coverage: ui.captureCoverage, privateNote: ui.captureNote });
            if (r.ok) { ui.captureRaw = ""; ui.captureNote = ""; ui.captureOpen = false; render(); }
          }
        });
      });

      // Engine controls
      const togAn = root.querySelector("[data-cb-toggle-analysis]");
      if (togAn) togAn.addEventListener("click", () => { store.toggleAnalysis(); render(); });
      const refBtn = root.querySelector("[data-cb-refresh]");
      if (refBtn) refBtn.addEventListener("click", () => { store.refreshModels(); render(); });
      root.querySelectorAll("[data-cb-provider]").forEach((btn) => btn.addEventListener("click", () => { store.selectProvider(btn.dataset.cbProvider); render(); }));
      root.querySelectorAll("[data-cb-conn]").forEach((btn) => btn.addEventListener("click", () => { store.toggleConnection(btn.dataset.cbConn); render(); }));
      root.querySelectorAll("[data-cb-consent]").forEach((btn) => btn.addEventListener("click", () => { store.toggleConsent(btn.dataset.cbConsent); render(); }));
      root.querySelectorAll("[data-cb-model]").forEach((sel) => sel.addEventListener("change", () => {
        if (store.getState().engine.provider !== sel.dataset.cbModel) store.selectProvider(sel.dataset.cbModel);
        store.selectModel(sel.value);
        render();
      }));
      const dep = root.querySelector("[data-cb-depth]");
      if (dep) dep.addEventListener("change", () => { store.setDepth(dep.value); render(); });
      const bud = root.querySelector("[data-cb-budget]");
      if (bud) bud.addEventListener("change", () => { store.setBudget(bud.value); render(); });
      root.querySelectorAll("[data-cb-policy]").forEach((btn) => btn.addEventListener("click", () => { store.toggleCapturePolicy(btn.dataset.cbPolicy); render(); }));
    }

    function onKeyDown(e) {
      const t = e.target;
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "[") { ui.sidebarCollapsed = !ui.sidebarCollapsed; render(); }
      else if (e.key === "f" || e.key === "F") { ui.focusMode = !ui.focusMode; render(); }
      else if (e.key === "j" || e.key === "k") {
        const items = listItemsForSection();
        if (!items.length) return;
        const idx = Math.max(0, items.findIndex((i) => i.id === ui.selectedItemId));
        const next = e.key === "j" ? Math.min(items.length - 1, idx + 1) : Math.max(0, idx - 1);
        ui.selectedItemId = items[next].id;
        render();
      } else if (e.key === "c" || e.key === "C") {
        e.preventDefault();
        ui.captureOpen = true;
        render();
        const ta = root.querySelector("[data-cb-cap-textarea]");
        if (ta) ta.focus();
      }
    }

    const unsub = store.subscribe((kind) => {
      if (kind === "tick") {
        const active = document.activeElement;
        if (active && (active.matches("textarea, input"))) {
          const c = store.getCounts();
          const stEl = root.querySelector("[data-cb-live-state]");
          const fixEl = root.querySelector("[data-cb-fix-count]");
          if (stEl) stEl.textContent = c.analyzing ? `Analyzing ${c.analyzing}…` : "Idle · Ready";
          if (fixEl) fixEl.textContent = String(c.needsFix);
          return;
        }
        render();
      } else if (kind === "engine" || kind === "reset") {
        render();
      }
    });

    document.addEventListener("keydown", onKeyDown);
    render();

    return {
      onReset: () => { ui.section = "today"; ui.selectedItemId = "src-1"; render(); },
      destroy: () => {
        unsub();
        document.removeEventListener("keydown", onKeyDown);
      },
    };
  };
})();
