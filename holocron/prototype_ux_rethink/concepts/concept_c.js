/* Concept C · PRISM — Spatial Faceted Holocron Workspace
 * Hypothesis: Removing the traditional sidebar in favor of a morphing Omni-Lens
 * (search ↔ capture) and horizontally stacked spatial panes (Source → Original → Topic)
 * lets knowledge exploration feel continuous rather than trapped in a drawer.
 */
(function () {
  "use strict";

  window.HolocronConcepts = window.HolocronConcepts || {};

  window.HolocronConcepts.C = function mountPrism(root, store) {
    const { escapeHtml: esc, formatBytes, analyzeCaptureInput } = window.HolocronEngine;
    const { PROVIDERS, DEPTH_PROFILES, CAPTURE_PRESETS } = window.HolocronData;

    let ui = {
      chamber: "today", // today | library | constellation | engine | stack
      omniOpen: false,
      omniRaw: "",
      omniNote: "",
      omniScope: "both",
      omniDestUrl: "",
      omniTitle: "",
      omniAttribution: "",
      omniCoverage: "excerpt",
      panes: [], // [{ type: 'source'|'original'|'topic', id, passageId? }]
      mobActivePaneIdx: 0,
      unblockDrafts: {},
      selectedNodeId: "kp-economics",
      libFilter: "all",
    };

    function holocronCrystal(active) {
      return `
        <svg width="22" height="22" viewBox="0 0 24 24" fill="none" class="${active ? "proto-spin-slow" : ""}" aria-hidden="true">
          <polygon points="12,1.5 21.5,7 21.5,17 12,22.5 2.5,17 2.5,7" stroke="#5ad2f4" stroke-width="1.4" fill="rgba(90,210,244,0.08)"/>
          <polygon points="12,6 17.5,9.5 17.5,14.5 12,18 6.5,14.5 6.5,9.5" stroke="#e6c068" stroke-width="1.15" fill="rgba(230,192,104,0.07)"/>
          <circle cx="12" cy="12" r="2" fill="#5ad2f4"/>
        </svg>
      `;
    }

    function openSourceStack(itemId, openOriginalPassageId) {
      ui.chamber = "stack";
      ui.omniOpen = false;
      ui.panes = [{ type: "source", id: itemId }];
      if (openOriginalPassageId) {
        ui.panes.push({ type: "original", id: itemId, passageId: openOriginalPassageId });
        ui.mobActivePaneIdx = 1;
      } else {
        ui.mobActivePaneIdx = 0;
      }
      const item = store.getItem(itemId);
      if (item && item.status === "ready") store.markRead(itemId, true);
      render();
    }

    function pushPane(pane) {
      const existingIdx = ui.panes.findIndex((p) => p.type === pane.type && p.id === pane.id);
      if (existingIdx >= 0) {
        ui.panes[existingIdx] = pane;
        ui.mobActivePaneIdx = existingIdx;
      } else {
        if (ui.panes.length >= 3) ui.panes.pop();
        ui.panes.push(pane);
        ui.mobActivePaneIdx = ui.panes.length - 1;
      }
      ui.chamber = "stack";
      render();
      if (pane.passageId) {
        requestAnimationFrame(() => {
          const el = root.querySelector(`[data-cc-passage="${pane.passageId}"]`);
          if (el) el.scrollIntoView({ behavior: "smooth", block: "center" });
        });
      }
    }

    function renderOmniDropdown() {
      if (!ui.omniOpen) return "";
      const check = analyzeCaptureInput(ui.omniRaw, store.getState().items);
      const isSearch = ui.omniRaw.trim() && (check.kind === "too_short" || (check.kind === "plain_prose" && !ui.omniRaw.includes(" ") && ui.omniRaw.length < 40)) || (ui.omniRaw.trim() && !/https?:\/\//i.test(ui.omniRaw) && ui.omniRaw.trim().length < 48);

      let content = "";
      if (!ui.omniRaw.trim()) {
        content = `
          <div style="font-family:var(--cc-mono);font-size:10px;color:var(--cc-ink-3);text-transform:uppercase;margin-bottom:8px">Universal Capture Presets — or type to search</div>
          <div style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:10px">
            ${CAPTURE_PRESETS.map((pr) => `<button type="button" class="cc-btn xs" data-cc-preset="${pr.id}">${esc(pr.label)} <span style="color:var(--cc-ink-3)">· ${esc(pr.hint)}</span></button>`).join("")}
          </div>
          <div style="font-size:11.5px;color:var(--cc-ink-3)">Paste a URL, multiline batch, LinkedIn post, or search any phrase across your retained passages (e.g. <em>latency</em>, <em>depreciation</em>).</div>
        `;
      } else if (check.kind === "single_url") {
        content = `
          <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap">
            <span style="font-size:12.5px">${check.duplicate ? `Already retained: <strong>${esc(check.duplicate.title)}</strong>` : `Capture single URL: <code style="font-family:var(--cc-mono);color:var(--cc-kyber)">${esc(check.url)}</code>`}</span>
            <button type="button" class="cc-btn primary xs" data-cc-submit="single">${check.duplicate ? "Open pane" : "Save & queue"}</button>
          </div>
        `;
      } else if (check.kind === "batch") {
        content = `
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
            <span style="font-family:var(--cc-mono);font-size:10.5px;color:var(--cc-ink-2)">BATCH · ${check.validCount} valid · ${check.duplicateCount} dup · ${check.invalidCount} invalid</span>
            <button type="button" class="cc-btn primary xs" data-cc-submit="batch" ${check.validCount === 0 ? "disabled" : ""}>Queue ${check.validCount}</button>
          </div>
          ${check.lines.map((l) => `
            <div style="display:flex;justify-content:space-between;gap:8px;padding:4px 0;border-bottom:1px solid var(--cc-edge);font-size:11.5px">
              <span style="font-family:var(--cc-mono);overflow-wrap:anywhere">${esc(l.raw)}</span>
              <span style="color:${l.status === "valid" ? "var(--cc-ok)" : l.status === "duplicate" ? "var(--cc-kyber)" : "var(--cc-gold)"}">${esc(l.reason)}</span>
            </div>
          `).join("")}
        `;
      } else if (check.kind === "social_post_with_links") {
        if (!ui.omniDestUrl || !check.links.includes(ui.omniDestUrl)) ui.omniDestUrl = check.links[0];
        content = `
          <div style="font-family:var(--cc-mono);font-size:10px;color:var(--cc-gold);text-transform:uppercase;margin-bottom:8px">Social post with ${check.links.length} links — pick evidence scope</div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px">
            ${[["article", "Article only"], ["post", "Post only"], ["both", "Both (2 items)"]].map(([k, lbl]) => `
              <button type="button" class="cc-btn xs ${ui.omniScope === k ? "gold" : ""}" data-cc-scope="${k}">${lbl}</button>
            `).join("")}
          </div>
          ${ui.omniScope !== "post" ? `
            <select class="cc-select" style="margin-bottom:8px" data-cc-field="omniDestUrl">
              ${check.links.map((u) => `<option value="${esc(u)}" ${u === ui.omniDestUrl ? "selected" : ""}>${esc(u)}</option>`).join("")}
            </select>
          ` : ""}
          <div style="display:flex;gap:8px;align-items:center;justify-content:space-between;flex-wrap:wrap">
            <select class="cc-select" style="width:auto" data-cc-field="omniCoverage">
              <option value="full" ${ui.omniCoverage === "full" ? "selected" : ""}>full</option>
              <option value="excerpt" ${ui.omniCoverage === "excerpt" ? "selected" : ""}>excerpt</option>
              <option value="abstract-only" ${ui.omniCoverage === "abstract-only" ? "selected" : ""}>abstract-only</option>
            </select>
            <button type="button" class="cc-btn primary xs" data-cc-submit="social">Confirm &amp; save</button>
          </div>
        `;
      } else if (check.kind === "plain_prose" && !isSearch) {
        content = `
          <div style="font-family:var(--cc-mono);font-size:10px;color:var(--cc-kyber);text-transform:uppercase;margin-bottom:8px">Owner-supplied source text</div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:8px">
            <input class="cc-input" style="flex:1;min-width:160px" data-cc-field="omniTitle" value="${esc(ui.omniTitle)}" placeholder="Title (optional)" />
            <select class="cc-select" style="width:auto" data-cc-field="omniCoverage">
              <option value="full" ${ui.omniCoverage === "full" ? "selected" : ""}>full</option>
              <option value="excerpt" ${ui.omniCoverage === "excerpt" ? "selected" : ""}>excerpt</option>
              <option value="abstract-only" ${ui.omniCoverage === "abstract-only" ? "selected" : ""}>abstract-only</option>
            </select>
            <button type="button" class="cc-btn primary xs" data-cc-submit="prose">Retain text</button>
          </div>
        `;
      } else if (check.kind === "oversize_text") {
        content = `<div style="color:var(--cc-gold);font-size:12px">Over ${check.maxChars.toLocaleString()} character limit (${check.charCount.toLocaleString()}). Nothing was clipped.</div>`;
      } else {
        const hits = store.searchLibrary(ui.omniRaw, {});
        content = `
          <div style="font-family:var(--cc-mono);font-size:10px;color:var(--cc-ink-3);text-transform:uppercase;margin-bottom:8px">${hits.length} Search match${hits.length === 1 ? "" : "es"}</div>
          ${hits.slice(0, 6).map((h) => `
            <button type="button" class="cc-btn ghost" style="width:100%;justify-content:space-between;padding:8px;text-align:left;border-bottom:1px solid var(--cc-edge);border-radius:0" data-cc-open-source="${h.id}">
              <span style="white-space:normal;font-weight:500;color:var(--cc-ink)">${esc(h.title)}</span>
              <span style="font-family:var(--cc-mono);font-size:10px;color:var(--cc-ink-3)">${esc(h.domain)}</span>
            </button>
          `).join("") || `<div style="font-size:12px;color:var(--cc-ink-3)">No matches. Paste a URL or longer text to capture it.</div>`}
        `;
      }

      return `
        <div class="cc-omni-panel">
          <div style="display:flex;gap:8px;align-items:center;margin-bottom:10px">
            <textarea class="cc-textarea" rows="${ui.omniRaw.includes("\n") ? 4 : 2}" data-cc-omni-ta placeholder="Search knowledge OR paste URL, batch, social post, or excerpt…">${esc(ui.omniRaw)}</textarea>
          </div>
          ${content}
          <div style="display:flex;justify-content:space-between;align-items:center;margin-top:10px;padding-top:8px;border-top:1px solid var(--cc-edge)">
            <input class="cc-input" style="max-width:300px;padding:5px 8px;font-size:11.5px" data-cc-omni-note value="${esc(ui.omniNote)}" placeholder="Private note (local only)" />
            <button type="button" class="cc-btn xs ghost" data-cc-omni-close>Close</button>
          </div>
        </div>
      `;
    }

    function renderTop() {
      const c = store.getCounts();
      const p = store.getActiveProvider();
      return `
        <header class="cc-top">
          <div class="cc-top-row">
            <div class="cc-brand-group">
              <button type="button" class="cc-brand" data-chamber="today">
                ${holocronCrystal(c.analyzing > 0)}
                <span>Holocron</span>
              </button>
              <nav class="cc-chambers" aria-label="Chambers">
                <button type="button" class="cc-chamber-btn ${ui.chamber === "today" || ui.chamber === "stack" ? "is-active" : ""}" data-chamber="today">Today</button>
                <button type="button" class="cc-chamber-btn ${ui.chamber === "library" ? "is-active" : ""}" data-chamber="library">Library</button>
                <button type="button" class="cc-chamber-btn ${ui.chamber === "constellation" ? "is-active" : ""}" data-chamber="constellation">Constellation</button>
                <button type="button" class="cc-chamber-btn ${ui.chamber === "engine" ? "is-active" : ""}" data-chamber="engine">Engine</button>
              </nav>
            </div>
            <div class="cc-omni-wrap">
              <div class="cc-omni">
                <span style="color:var(--cc-kyber);font-size:12px">◈</span>
                <input class="cc-omni-input" type="text" data-cc-omni-trigger value="${esc(ui.omniRaw.includes("\n") ? "Batch / Post staged…" : ui.omniRaw)}" placeholder="Search knowledge or paste URL, batch, or social post… (/)" />
                <button type="button" class="cc-btn xs ghost" data-cc-omni-open style="color:var(--cc-kyber)">Capture</button>
              </div>
              ${renderOmniDropdown()}
            </div>
            <button type="button" class="cc-engine-chip" data-chamber="engine">
              <span class="cc-dot ${c.analyzing > 0 ? "working proto-dot-pulse" : !p.canRunAnalysis ? "gold" : "ok"}" data-cc-dot></span>
              <span data-cc-engine-chip>${c.analyzing > 0 ? `Analyzing ${c.analyzing}` : `${esc(p.shortLabel)} · ${esc(p.activeModel)}`}</span>
            </button>
          </div>
        </header>
      `;
    }

    function renderToday() {
      const state = store.getState();
      const todayItems = state.items.filter((i) => i.inToday && !i.dismissed && i.status === "ready");
      const usedMin = todayItems.reduce((s, i) => s + (i.readMinutes || 4), 0);
      const needsFix = state.items.filter((i) => i.status === "needs_fix");
      const working = state.items.filter((i) => ["queued", "acquiring", "analyzing", "waiting_for_inference"].includes(i.status));

      return `
        <div class="cc-home-grid">
          <section class="cc-facet">
            <p class="cc-eyebrow">Daily Prism · ${usedMin} / ${state.engine.readingBudgetMinutes} min</p>
            <h1 class="cc-h1">Your focused selection</h1>
            <p style="color:var(--cc-ink-2);font-size:13.5px;margin:0">Ranked against ${state.priorities.length} active priorities. Click any source to unfold horizontally stacked panes.</p>
            <div class="cc-budget-bar">
              ${todayItems.map((i) => `<div class="cc-budget-seg" style="flex:${i.readMinutes}" title="${esc(i.title)} (${i.readMinutes} min)"></div>`).join("")}
              ${usedMin < state.engine.readingBudgetMinutes ? `<div class="cc-budget-seg is-empty" style="flex:${state.engine.readingBudgetMinutes - usedMin}"></div>` : ""}
            </div>
            ${todayItems.map((item) => `
              <div class="cc-prism-item">
                <div class="cc-prism-min">${item.readMinutes}m<div style="font-size:10px;color:${item.coverage === "full" ? "var(--cc-ink-3)" : "var(--cc-gold)"}">${esc(item.coverage)}</div></div>
                <div>
                  <div style="font-family:var(--cc-mono);font-size:10.5px;color:var(--cc-ink-3);margin-bottom:4px">${esc(item.domain)} · ${esc(item.publisher)} · ${item.rating.overall.toFixed(1)}/5</div>
                  <button type="button" class="cc-prism-title" data-cc-open-source="${item.id}">${esc(item.title)}</button>
                  <p style="font-size:13.5px;color:var(--cc-ink-2);margin:0 0 6px;line-height:1.52">${esc(item.briefSummary)}</p>
                  <div style="font-size:11.5px;color:var(--cc-ink-3)">${esc(item.whySelected)}</div>
                </div>
                <div style="display:flex;flex-direction:column;gap:6px;align-items:flex-end">
                  <button type="button" class="cc-btn primary xs" data-cc-open-source="${item.id}">Open pane</button>
                  <button type="button" class="cc-btn ghost xs" data-cc-dismiss="${item.id}">Dismiss</button>
                </div>
              </div>
            `).join("")}
          </section>

          <aside class="cc-facet" data-cc-pulse>
            <p class="cc-eyebrow" style="color:var(--cc-gold)">Live Pulse &amp; Recovery</p>
            <h2 style="font-size:17px;margin:0 0 6px">System state</h2>
            <p style="font-size:12px;color:var(--cc-ink-3);margin:0 0 12px">Updates continuously while you read or explore.</p>

            ${working.map((item) => {
              const p = Math.min(100, item.progress || 10);
              return `
                <div class="cc-pulse-item">
                  <div style="display:flex;justify-content:space-between;font-size:12.5px;font-weight:500">
                    <span>${esc(item.title)}</span>
                    <span class="tabular" style="font-family:var(--cc-mono);font-size:11px;color:var(--cc-kyber)">${p}%</span>
                  </div>
                  <div class="cc-stage-track">
                    <div class="cc-stage-step ${p >= 20 ? "is-done" : "is-active"}"></div>
                    <div class="cc-stage-step ${p >= 50 ? "is-done" : p >= 20 ? "is-active" : ""}"></div>
                    <div class="cc-stage-step ${p >= 100 ? "is-done" : p >= 50 ? "is-active" : ""}"></div>
                  </div>
                  <div style="display:flex;justify-content:space-between;align-items:center;font-size:11.5px;color:var(--cc-ink-3)">
                    <span>${esc(item.stageLabel)}</span>
                    ${item.status === "waiting_for_inference" ? `<button type="button" class="cc-btn primary xs" data-cc-process-now="${item.id}">Process now</button>` : ""}
                  </div>
                </div>
              `;
            }).join("")}

            ${needsFix.map((item) => `
              <div class="cc-pulse-item">
                <div style="font-family:var(--cc-mono);font-size:10px;color:var(--cc-gold);text-transform:uppercase;margin-bottom:4px">Needs fix · ${item.blockerKind === "oversize_html" ? "512 KB limit" : "Sign-in required"}</div>
                <div style="font-size:13.5px;font-weight:600;margin-bottom:4px">${esc(item.title)}</div>
                <div style="font-size:12px;color:var(--cc-ink-2);margin-bottom:10px">${esc(item.blockerHeadline)}</div>
                ${item.blockerKind === "oversize_html" ? `
                  <button type="button" class="cc-btn gold xs" data-cc-retry="${item.id}">Retry with 4 MB limit (once)</button>
                ` : `
                  <div style="display:flex;gap:6px">
                    <input class="cc-input" style="padding:5px 8px;font-size:12px" data-cc-unblock-inp="${item.id}" value="${esc(ui.unblockDrafts[item.id] || "")}" placeholder="Paste URL or post text…" />
                    <button type="button" class="cc-btn gold xs" data-cc-unblock-go="${item.id}">Unblock</button>
                  </div>
                `}
              </div>
            `).join("")}

            ${!working.length && !needsFix.length ? `<div class="cc-pulse-item" style="font-size:12.5px;color:var(--cc-ok)">All clear — nothing blocked or waiting.</div>` : ""}

            <div class="cc-pulse-item" style="margin-top:6px">
              <div style="font-family:var(--cc-mono);font-size:10px;color:var(--cc-ink-3);text-transform:uppercase;margin-bottom:6px">Explore Connected Knowledge</div>
              <button type="button" class="cc-btn" style="width:100%" data-chamber="constellation">Open Constellation Map →</button>
            </div>
          </aside>
        </div>
      `;
    }

    function renderStack() {
      if (!ui.panes.length) {
        return `<p style="color:var(--cc-ink-3)">No open panes. <button type="button" class="cc-btn xs" data-chamber="today">Back to Today</button></p>`;
      }

      const trail = ui.panes.map((p, idx) => {
        const label = p.type === "source"
          ? (store.getItem(p.id)?.title.slice(0, 26) || p.id)
          : p.type === "original"
            ? `Original${p.passageId ? ` #${p.passageId}` : ""}`
            : (store.getKnowledgePage(p.id)?.topic || p.id);
        return `<button type="button" class="cc-trail-chip ${idx === ui.mobActivePaneIdx ? "is-active" : ""}" data-cc-focus-pane="${idx}">${idx + 1}. ${esc(label)}</button>`;
      }).join(`<span style="color:var(--cc-ink-3)">→</span>`);

      const panesHtml = ui.panes.map((p, idx) => {
        const mobActive = idx === ui.mobActivePaneIdx ? "is-mob-active" : "";

        if (p.type === "source") {
          const item = store.getItem(p.id);
          if (!item) return "";
          if (item.status !== "ready") {
            return `
              <section class="cc-pane ${mobActive}">
                <div class="cc-pane-head">
                  <span style="font-family:var(--cc-mono);font-size:10.5px;color:var(--cc-gold)">${esc(item.status === "needs_fix" ? "RECOVERY" : "PROCESSING")}</span>
                  <button type="button" class="cc-btn xs ghost" data-cc-close-pane="${idx}">×</button>
                </div>
                <div class="cc-pane-body">
                  <h2 style="margin:0 0 8px;font-size:20px">${esc(item.title)}</h2>
                  ${item.blockerKind === "oversize_html" ? `
                    <p style="color:var(--cc-gold)">${esc(item.blockerHeadline)}</p>
                    <p style="color:var(--cc-ink-2);font-size:13px">${esc(item.blockerDetail)}</p>
                    <button type="button" class="cc-btn gold" data-cc-retry="${item.id}">Retry with 4 MB limit (one-time)</button>
                  ` : `<p style="color:var(--cc-ink-2)">${esc(item.stageLabel)}</p>`}
                </div>
              </section>
            `;
          }

          return `
            <section class="cc-pane ${mobActive}">
              <div class="cc-pane-head">
                <span style="font-family:var(--cc-mono);font-size:10.5px;color:var(--cc-kyber)">SOURCE SYNTHESIS · ${esc(item.coverage)}</span>
                <div style="display:flex;gap:4px">
                  <button type="button" class="cc-btn xs" data-cc-open-orig="${item.id}">Original →</button>
                  <button type="button" class="cc-btn xs ghost" data-cc-close-pane="${idx}">×</button>
                </div>
              </div>
              <div class="cc-pane-body">
                <div style="font-family:var(--cc-mono);font-size:10.5px;color:var(--cc-ink-3);margin-bottom:6px">${esc(item.domain)} · ${esc(item.publisher)} · ${item.readMinutes} min</div>
                <h2 style="font-size:21px;line-height:1.25;margin:0 0 12px">${esc(item.title)}</h2>
                ${item.coverageNote ? `<div style="border-left:2px solid var(--cc-gold);padding:8px 10px;background:var(--cc-gold-soft);font-size:12px;color:#f3d893;margin-bottom:14px">${esc(item.coverageNote)}</div>` : ""}
                <p style="color:#fff;font-size:14.5px;margin:0 0 14px">${esc(item.briefSummary)}</p>
                <details style="margin-bottom:16px">
                  <summary style="cursor:pointer;color:var(--cc-kyber);font-size:12.5px">Read detailed explanation</summary>
                  <div style="margin-top:10px;color:var(--cc-ink-2);font-size:13.5px">${item.detailedSummary.split(/\n{2,}/).map((para) => `<p>${esc(para)}</p>`).join("")}</div>
                </details>
                <div style="font-family:var(--cc-mono);font-size:10px;color:var(--cc-ink-3);text-transform:uppercase;margin:14px 0 8px">Takeaways</div>
                ${item.takeaways.map((t) => `
                  <div style="padding:7px 0;border-top:1px solid var(--cc-edge);font-size:13px">
                    <span style="font-family:var(--cc-mono);font-size:10px;text-transform:uppercase;color:${t.kind === "claim" ? "var(--cc-ok)" : t.kind === "application" ? "var(--cc-gold)" : "var(--cc-kyber)"};margin-right:8px">${esc(t.kind)}</span>
                    ${esc(t.text)}
                  </div>
                `).join("")}
                <div style="font-family:var(--cc-mono);font-size:10px;color:var(--cc-ink-3);text-transform:uppercase;margin:16px 0 8px">Claims → click to open Original pane</div>
                ${item.claims.map((c) => `
                  <button type="button" class="cc-btn ghost" style="width:100%;justify-content:space-between;text-align:left;padding:8px 6px;border-bottom:1px solid var(--cc-edge);border-radius:0;white-space:normal" data-cc-cite="${item.id}:${c.passageId}">
                    <span>${esc(c.text)}</span>
                    <span style="font-family:var(--cc-mono);font-size:10.5px;color:var(--cc-kyber);flex-shrink:0">#${c.passageId} →</span>
                  </button>
                `).join("")}
                <div style="font-family:var(--cc-mono);font-size:10px;color:var(--cc-ink-3);text-transform:uppercase;margin:16px 0 8px">Connected Topics → open Topic pane</div>
                <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:16px">
                  ${item.topics.map((t) => {
                    const kp = store.getTopicPage(t);
                    return kp ? `<button type="button" class="cc-btn xs" data-cc-open-topic="${kp.id}">⟠ ${esc(t)} →</button>` : "";
                  }).join("")}
                </div>
                <div style="font-family:var(--cc-mono);font-size:10px;color:var(--cc-ink-3);text-transform:uppercase;margin-bottom:6px">Personal Note (Local Only)</div>
                <textarea class="cc-textarea" rows="3" data-cc-note="${item.id}" placeholder="Kept strictly local…">${esc(item.privateNote || "")}</textarea>
              </div>
            </section>
          `;
        }

        if (p.type === "original") {
          const item = store.getItem(p.id);
          if (!item) return "";
          return `
            <section class="cc-pane ${mobActive}">
              <div class="cc-pane-head">
                <span style="font-family:var(--cc-mono);font-size:10.5px;color:var(--cc-gold)">RETAINED ORIGINAL · ${item.passages.length} passages</span>
                <button type="button" class="cc-btn xs ghost" data-cc-close-pane="${idx}">×</button>
              </div>
              <div class="cc-pane-body">
                ${item.passages.map((pass) => `
                  <div class="cc-passage-card ${p.passageId === pass.id ? "is-spotlit" : ""}" data-cc-passage="${pass.id}">
                    <span style="font-family:var(--cc-mono);font-size:11px;color:var(--cc-ink-3)">#${pass.id}</span>
                    <span>${esc(pass.text)}</span>
                  </div>
                `).join("")}
              </div>
            </section>
          `;
        }

        // topic pane
        const kp = store.getKnowledgePage(p.id);
        if (!kp) return "";
        return `
          <section class="cc-pane ${mobActive}">
            <div class="cc-pane-head">
              <span style="font-family:var(--cc-mono);font-size:10.5px;color:var(--cc-ok)">KNOWLEDGE PAGE</span>
              <button type="button" class="cc-btn xs ghost" data-cc-close-pane="${idx}">×</button>
            </div>
            <div class="cc-pane-body">
              <h2 style="font-size:20px;margin:0 0 8px">${esc(kp.topic)}</h2>
              <p style="color:var(--cc-ink-2);font-size:13.5px">${esc(kp.summary)}</p>
              ${kp.disagreement ? `
                <div style="border-left:2px solid var(--cc-gold);background:var(--cc-gold-soft);padding:10px 12px;border-radius:4px;margin:14px 0;font-size:12.5px">
                  <strong style="color:var(--cc-gold)">${esc(kp.disagreement.title)}</strong>
                  <p style="margin:6px 0"><strong>${esc(kp.disagreement.sideA.label)}:</strong> ${esc(kp.disagreement.sideA.position)}</p>
                  <p style="margin:6px 0"><strong>${esc(kp.disagreement.sideB.label)}:</strong> ${esc(kp.disagreement.sideB.position)}</p>
                </div>
              ` : ""}
              <div style="font-family:var(--cc-mono);font-size:10px;color:var(--cc-ink-3);text-transform:uppercase;margin:14px 0 6px">Connected Sources</div>
              ${kp.sourceIds.map((sid) => {
                const s = store.getItem(sid);
                return s ? `<button type="button" class="cc-btn ghost" style="width:100%;justify-content:flex-start;border-bottom:1px solid var(--cc-edge);border-radius:0;padding:8px 4px;white-space:normal;text-align:left" data-cc-open-source="${s.id}">↗ ${esc(s.title)}</button>` : "";
              }).join("")}
            </div>
          </section>
        `;
      }).join("");

      return `
        <div class="cc-trail">
          <button type="button" class="cc-btn xs ghost" data-chamber="today">← Today</button>
          ${trail}
        </div>
        <div class="cc-stack-tabs-mob">
          ${ui.panes.map((p, idx) => `
            <button type="button" class="cc-btn xs ${idx === ui.mobActivePaneIdx ? "primary" : ""}" data-cc-focus-pane="${idx}">
              ${p.type === "source" ? "Synthesis" : p.type === "original" ? "Original" : "Topic"}
            </button>
          `).join("")}
        </div>
        <div class="cc-stack">${panesHtml}</div>
      `;
    }

    function renderConstellation() {
      const state = store.getState();
      const topicPos = {
        "kp-verification": { x: 185, y: 120 },
        "kp-security": { x: 510, y: 120 },
        "kp-local-first": { x: 510, y: 315 },
        "kp-economics": { x: 185, y: 315 },
      };
      const sourcePos = {
        "src-1": { x: 95, y: 65 },
        "src-9": { x: 255, y: 45 },
        "src-7": { x: 350, y: 135 },
        "src-2": { x: 615, y: 68 },
        "src-10": { x: 615, y: 175 },
        "src-3": { x: 615, y: 270 },
        "src-6": { x: 605, y: 375 },
        "src-8": { x: 425, y: 375 },
        "src-4": { x: 95, y: 370 },
        "src-5": { x: 215, y: 225 },
      };

      const lines = [];
      state.knowledgePages.forEach((kp) => {
        const tp = topicPos[kp.id];
        kp.sourceIds.forEach((sid) => {
          const sp = sourcePos[sid];
          if (tp && sp) {
            lines.push(`<line x1="${tp.x}" y1="${tp.y}" x2="${sp.x}" y2="${sp.y}" stroke="rgba(180,210,255,0.18)" stroke-width="1"/>`);
          }
        });
        kp.relationships.forEach((r) => {
          const a = sourcePos[r.from];
          const b = sourcePos[r.to];
          if (a && b) {
            const isDis = r.type === "Unresolved disagreement";
            lines.push(`<line x1="${a.x}" y1="${a.y}" x2="${b.x}" y2="${b.y}" stroke="${isDis ? "#e6c068" : "#5ad2f4"}" stroke-width="${isDis ? 1.8 : 1.3}" stroke-dasharray="${isDis ? "5 4" : "none"}" opacity="0.72"/>`);
          }
        });
      });

      const selectedKp = state.knowledgePages.find((k) => k.id === ui.selectedNodeId) || null;
      const selectedItem = !selectedKp ? store.getItem(ui.selectedNodeId) : null;

      return `
        <div class="cc-constellation-wrap">
          <div class="cc-svg-box">
            <div style="display:flex;justify-content:space-between;align-items:center;padding:4px 8px 10px;font-family:var(--cc-mono);font-size:10.5px;color:var(--cc-ink-3)">
              <span>CONSTELLATION · click any topic or source</span>
              <span><span style="color:var(--cc-kyber)">— supported</span> &nbsp; <span style="color:var(--cc-gold)">-- disagreement</span></span>
            </div>
            <svg viewBox="0 0 700 420" role="img" aria-label="Interactive Holocron knowledge constellation">
              ${lines.join("")}
              ${state.knowledgePages.map((kp) => {
                const pos = topicPos[kp.id];
                const isSel = ui.selectedNodeId === kp.id;
                return `
                  <g class="cc-node" data-cc-node="${kp.id}">
                    <circle cx="${pos.x}" cy="${pos.y}" r="${isSel ? 24 : 20}" fill="${isSel ? "rgba(90,210,244,0.22)" : "#0e1526"}" stroke="${kp.disagreement ? "#e6c068" : "#5ad2f4"}" stroke-width="${isSel ? 2.4 : 1.5}"/>
                    <text x="${pos.x}" y="${pos.y + 34}" text-anchor="middle" fill="#eef2fa" font-size="11" font-weight="600">${esc(kp.topic.split(" & ")[0])}</text>
                  </g>
                `;
              }).join("")}
              ${state.items.map((it) => {
                const pos = sourcePos[it.id];
                if (!pos) return "";
                const isSel = ui.selectedNodeId === it.id;
                const fill = it.status === "ready" ? "#34d399" : it.status === "needs_fix" ? "#e6c068" : "#5ad2f4";
                return `
                  <g class="cc-node" data-cc-node="${it.id}">
                    <circle cx="${pos.x}" cy="${pos.y}" r="${isSel ? 9 : 7}" fill="${fill}" opacity="0.9"/>
                    <text x="${pos.x}" y="${pos.y + 19}" text-anchor="middle" fill="#a4b1c9" font-size="9.5">${esc(it.title.slice(0, 18))}…</text>
                  </g>
                `;
              }).join("")}
            </svg>
          </div>
          <aside class="cc-facet">
            ${selectedKp ? `
              <p class="cc-eyebrow">Topic Knowledge Page</p>
              <h2 style="font-size:20px;margin:0 0 8px">${esc(selectedKp.topic)}</h2>
              <p style="font-size:13px;color:var(--cc-ink-2);line-height:1.55">${esc(selectedKp.summary)}</p>
              ${selectedKp.disagreement ? `
                <div style="border-left:2px solid var(--cc-gold);padding:10px;background:var(--cc-gold-soft);font-size:12px;margin:12px 0">
                  <strong style="color:var(--cc-gold)">${esc(selectedKp.disagreement.title)}</strong>
                  <p style="margin:6px 0">${esc(selectedKp.disagreement.sideA.label)} vs. ${esc(selectedKp.disagreement.sideB.label)}</p>
                </div>
              ` : ""}
              <button type="button" class="cc-btn primary" style="margin-top:8px" data-cc-open-topic="${selectedKp.id}">Open as Stacked Pane →</button>
            ` : selectedItem ? `
              <p class="cc-eyebrow">Source Item</p>
              <h2 style="font-size:19px;margin:0 0 8px">${esc(selectedItem.title)}</h2>
              <p style="font-size:12.5px;color:var(--cc-ink-2)">${esc(selectedItem.status === "ready" ? selectedItem.briefSummary : selectedItem.blockerHeadline || selectedItem.stageLabel)}</p>
              <button type="button" class="cc-btn primary" style="margin-top:10px" data-cc-open-source="${selectedItem.id}">Open Source Pane →</button>
            ` : ""}
          </aside>
        </div>
      `;
    }

    function renderLibrary() {
      const items = store.searchLibrary("", { status: ui.libFilter });
      return `
        <div class="cc-facet">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:16px">
            <div>
              <p class="cc-eyebrow">Source Library</p>
              <h1 class="cc-h1" style="font-size:26px">All Captured Sources</h1>
            </div>
            <div style="display:flex;gap:6px">
              ${[["all", "All"], ["ready", "Ready"], ["working", "Working"], ["needs_fix", "Needs Fix"]].map(([k, l]) => `
                <button type="button" class="cc-btn xs ${ui.libFilter === k ? "primary" : ""}" data-cc-libfilter="${k}">${l}</button>
              `).join("")}
            </div>
          </div>
          ${items.map((item) => `
            <div class="cc-lib-row">
              <div>
                <button type="button" class="cc-prism-title" style="font-size:15.5px;margin:0" data-cc-open-source="${item.id}">${esc(item.title)}</button>
                <div style="font-size:11.5px;color:var(--cc-ink-3)">${esc(item.publisher)} · ${esc(item.domain)}</div>
              </div>
              <span style="font-family:var(--cc-mono);font-size:11px;color:${item.status === "ready" ? "var(--cc-ok)" : item.status === "needs_fix" ? "var(--cc-gold)" : "var(--cc-kyber)"}">${esc(item.status.replace(/_/g, " "))}</span>
              <span style="font-family:var(--cc-mono);font-size:11px;color:${item.coverage === "full" ? "var(--cc-ink-2)" : "var(--cc-gold)"}">${esc(item.coverage === "none" ? "pending" : item.coverage)}</span>
              <span class="tabular" style="font-family:var(--cc-mono);font-size:12px;text-align:right">${item.rating ? item.rating.overall.toFixed(1) : "—"}</span>
            </div>
          `).join("")}
        </div>
      `;
    }

    function renderEngine() {
      const state = store.getState();
      const eng = state.engine;
      const usage = store.getUsageSummary();
      return `
        <div class="cc-facet">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px;margin-bottom:20px">
            <div>
              <p class="cc-eyebrow">Control Deck</p>
              <h1 class="cc-h1" style="font-size:28px">Engine &amp; Providers</h1>
            </div>
            <div style="display:flex;gap:8px">
              <button type="button" class="cc-btn" data-cc-refresh>${eng.modelRefreshState === "loading" ? "Refreshing…" : "Refresh models"}</button>
              <button type="button" class="cc-btn ${eng.analysisEnabled ? "" : "primary"}" data-cc-toggle-an>${eng.analysisEnabled ? "Pause analysis" : "Resume analysis"}</button>
            </div>
          </div>
          <div class="cc-grid-2" style="margin-bottom:20px">
            ${Object.values(PROVIDERS).map((prov) => {
              const ps = eng.providerState[prov.id];
              const active = eng.provider === prov.id;
              return `
                <div class="cc-facet" style="border-color:${active ? "var(--cc-kyber)" : "var(--cc-edge)"};background:var(--cc-bg)">
                  <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px">
                    <strong style="font-size:16px">${esc(prov.name)}</strong>
                    ${active ? `<span style="font-family:var(--cc-mono);font-size:10px;color:var(--cc-kyber)">ACTIVE</span>` : `<button type="button" class="cc-btn xs" data-cc-provider="${prov.id}">Activate</button>`}
                  </div>
                  <div style="font-size:11.5px;color:var(--cc-ink-3);margin-bottom:10px">${esc(prov.routeLabel)}</div>
                  <select class="cc-select" style="margin-bottom:10px" data-cc-model="${prov.id}">
                    ${prov.models.map((m) => `<option value="${m.slug}" ${ps.selectedModel === m.slug ? "selected" : ""}>${esc(m.slug)} · ${esc(m.tier)}</option>`).join("")}
                  </select>
                  <div style="font-size:11.5px;color:var(--cc-ink-2)">${esc(prov.usageModeLabel)}</div>
                </div>
              `;
            }).join("")}
          </div>
          <div class="cc-grid-2">
            <div class="cc-facet" style="background:var(--cc-bg)">
              <div style="font-family:var(--cc-mono);font-size:10px;color:var(--cc-ink-3);margin-bottom:10px">HONEST USAGE</div>
              <div style="font-size:13px;margin:4px 0">ChatGPT measured: <strong>${(usage.measuredIn + usage.measuredOut).toLocaleString()} tok</strong></div>
              <div style="font-size:13px;margin:4px 0">Antigravity estimate: <strong>~${(usage.estIn + usage.estOut).toLocaleString()} tok</strong></div>
              <div style="font-size:13px;margin:4px 0;color:var(--cc-gold)">Unavailable attempts: <strong>${usage.unavailableCount}</strong></div>
            </div>
            <div class="cc-facet" style="background:var(--cc-bg)">
              <div style="font-family:var(--cc-mono);font-size:10px;color:var(--cc-ink-3);margin-bottom:10px">PREFERENCES</div>
              <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
                <span>Explanation depth</span>
                <select class="cc-select" style="width:auto" data-cc-depth>${Object.values(DEPTH_PROFILES).map((d) => `<option value="${d.key}" ${eng.depth === d.key ? "selected" : ""}>${d.label}</option>`).join("")}</select>
              </div>
              <div style="display:flex;justify-content:space-between;align-items:center">
                <span>Auto-approve HTTPS</span>
                <button type="button" class="cc-btn xs" data-cc-policy="autoApprovePersonalLinks">${eng.autoApprovePersonalLinks ? "On" : "Off"}</button>
              </div>
            </div>
          </div>
        </div>
      `;
    }

    function renderMobileNav() {
      const c = store.getCounts();
      return `
        <nav class="cc-mob-nav" aria-label="Mobile chambers">
          <button type="button" class="cc-mob-tab ${ui.chamber === "today" || ui.chamber === "stack" ? "is-active" : ""}" data-chamber="today">Today</button>
          <button type="button" class="cc-mob-tab ${ui.chamber === "library" ? "is-active" : ""}" data-chamber="library">Library</button>
          <button type="button" class="cc-mob-tab ${ui.chamber === "constellation" ? "is-active" : ""}" data-chamber="constellation">Map</button>
          <button type="button" class="cc-mob-tab ${ui.chamber === "engine" ? "is-active" : ""}" data-chamber="engine">Engine${c.needsFix ? ` · ${c.needsFix}` : ""}</button>
        </nav>
      `;
    }

    function render() {
      let body = "";
      if (ui.chamber === "today") body = renderToday();
      else if (ui.chamber === "stack") body = renderStack();
      else if (ui.chamber === "constellation") body = renderConstellation();
      else if (ui.chamber === "library") body = renderLibrary();
      else if (ui.chamber === "engine") body = renderEngine();

      root.innerHTML = `
        <div class="cc-shell">
          ${renderTop()}
          <main class="cc-main">${body}</main>
          ${renderMobileNav()}
        </div>
      `;
      bindEvents();
    }

    function bindEvents() {
      root.querySelectorAll("[data-chamber]").forEach((btn) => btn.addEventListener("click", () => {
        ui.chamber = btn.dataset.chamber;
        ui.omniOpen = false;
        render();
        window.scrollTo({ top: 0, behavior: "instant" });
      }));

      // Omni-Lens
      const trig = root.querySelector("[data-cc-omni-trigger]");
      if (trig) trig.addEventListener("focus", () => { if (!ui.omniOpen) { ui.omniOpen = true; render(); const ta = root.querySelector("[data-cc-omni-ta]"); if (ta) ta.focus(); } });
      const openBtn = root.querySelector("[data-cc-omni-open]");
      if (openBtn) openBtn.addEventListener("click", () => { ui.omniOpen = !ui.omniOpen; render(); });
      const closeBtn = root.querySelector("[data-cc-omni-close]");
      if (closeBtn) closeBtn.addEventListener("click", () => { ui.omniOpen = false; render(); });

      root.querySelectorAll("[data-cc-preset]").forEach((btn) => btn.addEventListener("click", () => {
        const pr = CAPTURE_PRESETS.find((x) => x.id === btn.dataset.ccPreset);
        if (pr) { ui.omniRaw = pr.value; render(); }
      }));

      const ta = root.querySelector("[data-cc-omni-ta]");
      if (ta) ta.addEventListener("input", () => {
        const pos = ta.selectionStart;
        ui.omniRaw = ta.value;
        render();
        const next = root.querySelector("[data-cc-omni-ta]");
        if (next) { next.focus(); next.setSelectionRange(pos, pos); }
      });

      const omniNote = root.querySelector("[data-cc-omni-note]");
      if (omniNote) omniNote.addEventListener("input", () => { ui.omniNote = omniNote.value; });

      root.querySelectorAll("[data-cc-scope]").forEach((btn) => btn.addEventListener("click", () => { ui.omniScope = btn.dataset.ccScope; render(); }));
      root.querySelectorAll("[data-cc-field]").forEach((el) => {
        el.addEventListener("change", () => { ui[el.dataset.ccField] = el.value; });
        el.addEventListener("input", () => { ui[el.dataset.ccField] = el.value; });
      });

      root.querySelectorAll("[data-cc-submit]").forEach((btn) => btn.addEventListener("click", () => {
        const mode = btn.dataset.ccSubmit;
        if (mode === "single") {
          const check = analyzeCaptureInput(ui.omniRaw, store.getState().items);
          if (check.duplicate) { openSourceStack(check.duplicate.id); return; }
          store.submitSingleUrl(ui.omniRaw, ui.omniNote);
          ui.omniRaw = ""; ui.omniNote = ""; ui.omniOpen = false; render();
        } else if (mode === "batch") {
          const r = store.submitBatch(ui.omniRaw, ui.omniNote);
          if (r.ok) {
            ui.omniRaw = r.rejected.map((l) => l.raw).join("\n");
            if (!ui.omniRaw) ui.omniOpen = false;
            render();
          }
        } else if (mode === "social") {
          const r = store.submitSocialPost({ text: ui.omniRaw, scope: ui.omniScope, destinationUrl: ui.omniDestUrl, coverage: ui.omniCoverage, privateNote: ui.omniNote });
          if (r.ok) { ui.omniRaw = ""; ui.omniNote = ""; ui.omniOpen = false; render(); }
        } else if (mode === "prose") {
          const r = store.submitPastedText({ text: ui.omniRaw, title: ui.omniTitle, coverage: ui.omniCoverage, privateNote: ui.omniNote });
          if (r.ok) { ui.omniRaw = ""; ui.omniNote = ""; ui.omniOpen = false; render(); }
        }
      }));

      // Sources & Stacked Panes
      root.querySelectorAll("[data-cc-open-source]").forEach((btn) => btn.addEventListener("click", () => openSourceStack(btn.dataset.ccOpenSource)));
      root.querySelectorAll("[data-cc-open-orig]").forEach((btn) => btn.addEventListener("click", () => pushPane({ type: "original", id: btn.dataset.ccOpenOrig })));
      root.querySelectorAll("[data-cc-cite]").forEach((btn) => btn.addEventListener("click", () => {
        const [id, pid] = btn.dataset.ccCite.split(":");
        pushPane({ type: "original", id, passageId: Number(pid) });
      }));
      root.querySelectorAll("[data-cc-open-topic]").forEach((btn) => btn.addEventListener("click", () => pushPane({ type: "topic", id: btn.dataset.ccOpenTopic })));
      root.querySelectorAll("[data-cc-close-pane]").forEach((btn) => btn.addEventListener("click", () => {
        const idx = Number(btn.dataset.ccClosePane);
        ui.panes.splice(idx, 1);
        ui.mobActivePaneIdx = Math.max(0, ui.panes.length - 1);
        if (!ui.panes.length) ui.chamber = "today";
        render();
      }));
      root.querySelectorAll("[data-cc-focus-pane]").forEach((btn) => btn.addEventListener("click", () => {
        ui.mobActivePaneIdx = Number(btn.dataset.ccFocusPane);
        render();
      }));

      root.querySelectorAll("[data-cc-dismiss]").forEach((btn) => btn.addEventListener("click", () => { store.dismissFromToday(btn.dataset.ccDismiss); render(); }));
      root.querySelectorAll("[data-cc-retry]").forEach((btn) => btn.addEventListener("click", () => { store.retryOversizeOnce(btn.dataset.ccRetry); render(); }));
      root.querySelectorAll("[data-cc-process-now]").forEach((btn) => btn.addEventListener("click", () => { store.processNow(btn.dataset.ccProcessNow); render(); }));
      root.querySelectorAll("[data-cc-unblock-inp]").forEach((inp) => inp.addEventListener("input", () => { ui.unblockDrafts[inp.dataset.ccUnblockInp] = inp.value; }));
      root.querySelectorAll("[data-cc-unblock-go]").forEach((btn) => btn.addEventListener("click", () => {
        const id = btn.dataset.ccUnblockGo;
        if (store.unblockWithInput(id, ui.unblockDrafts[id] || "").ok) { delete ui.unblockDrafts[id]; render(); }
      }));

      const noteEl = root.querySelector("[data-cc-note]");
      if (noteEl) noteEl.addEventListener("input", () => store.savePrivateNote(noteEl.dataset.ccNote, noteEl.value));

      root.querySelectorAll("[data-cc-node]").forEach((g) => g.addEventListener("click", () => { ui.selectedNodeId = g.dataset.ccNode; render(); }));
      root.querySelectorAll("[data-cc-libfilter]").forEach((btn) => btn.addEventListener("click", () => { ui.libFilter = btn.dataset.ccLibfilter; render(); }));

      // Engine
      const tog = root.querySelector("[data-cc-toggle-an]");
      if (tog) tog.addEventListener("click", () => { store.toggleAnalysis(); render(); });
      const ref = root.querySelector("[data-cc-refresh]");
      if (ref) ref.addEventListener("click", () => { store.refreshModels(); render(); });
      root.querySelectorAll("[data-cc-provider]").forEach((btn) => btn.addEventListener("click", () => { store.selectProvider(btn.dataset.ccProvider); render(); }));
      root.querySelectorAll("[data-cc-model]").forEach((sel) => sel.addEventListener("change", () => {
        if (store.getState().engine.provider !== sel.dataset.ccModel) store.selectProvider(sel.dataset.ccModel);
        store.selectModel(sel.value);
        render();
      }));
      const dep = root.querySelector("[data-cc-depth]");
      if (dep) dep.addEventListener("change", () => { store.setDepth(dep.value); render(); });
      root.querySelectorAll("[data-cc-policy]").forEach((btn) => btn.addEventListener("click", () => { store.toggleCapturePolicy(btn.dataset.ccPolicy); render(); }));
    }

    function onKeyDown(e) {
      const t = e.target;
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "/") {
        e.preventDefault();
        ui.omniOpen = true;
        render();
        const ta = root.querySelector("[data-cc-omni-ta]");
        if (ta) ta.focus();
      } else if (e.key === "Escape" && ui.omniOpen) {
        ui.omniOpen = false;
        render();
      }
    }

    const unsub = store.subscribe((kind) => {
      if (kind === "tick") {
        const active = document.activeElement;
        if (ui.omniOpen || (active && active.matches("textarea, input"))) {
          const c = store.getCounts();
          const chip = root.querySelector("[data-cc-engine-chip]");
          if (chip) chip.textContent = c.analyzing > 0 ? `Analyzing ${c.analyzing}` : `${store.getActiveProvider().shortLabel} · ${store.getActiveProvider().activeModel}`;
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
      onReset: () => { ui.chamber = "today"; ui.panes = []; render(); },
      destroy: () => {
        unsub();
        document.removeEventListener("keydown", onKeyDown);
      },
    };
  };
})();
