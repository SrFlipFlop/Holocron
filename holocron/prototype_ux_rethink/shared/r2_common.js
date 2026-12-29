/* Shared Round 2 reusable helpers & sub-renderers (used across R2-A, R2-B, R2-C).
 * Combines C's simplicity & clarity with B's complete usability and controls.
 * Does NOT force layout — each Round 2 concept decides its own reading, library, and home geometry.
 */
(function () {
  "use strict";

  const { escapeHtml: esc, analyzeCaptureInput, formatBytes } = window.HolocronEngine;
  const { PROVIDERS, DEPTH_PROFILES, CAPTURE_PRESETS } = window.HolocronData;

  function holocronMark(active, accent) {
    const c1 = accent || "#5ad2f4";
    const c2 = "#e6b84c";
    return `
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" class="${active ? "proto-spin-slow" : ""}" aria-hidden="true">
        <polygon points="12,1.8 21.2,7 21.2,17 12,22.2 2.8,17 2.8,7" stroke="${c1}" stroke-width="1.45" fill="rgba(90,210,244,0.08)"/>
        <polygon points="12,6.5 17,9.5 17,14.5 12,17.5 7,14.5 7,9.5" stroke="${c2}" stroke-width="1.15" fill="rgba(230,184,76,0.06)"/>
        <circle cx="12" cy="12" r="1.9" fill="${c1}"/>
      </svg>
    `;
  }

  function renderOmniDropdown(ui, store) {
    if (!ui.omniOpen) return "";
    const check = analyzeCaptureInput(ui.omniRaw, store.getState().items);
    const trimmed = String(ui.omniRaw || "").trim();
    const isSearch =
      trimmed &&
      (check.kind === "too_short" ||
        (!/https?:\/\//i.test(trimmed) && !trimmed.includes("\n") && trimmed.length < 48));

    let body = "";
    if (!trimmed) {
      body = `
        <div class="r2-omni-kicker">Universal Capture Presets — or type to search all ${store.getCounts().total.toLocaleString()} items</div>
        <div class="r2-omni-presets">
          ${CAPTURE_PRESETS.map((pr) => `<button type="button" class="r2-chip" data-r2-preset="${pr.id}"><strong>${esc(pr.label)}</strong> <span>· ${esc(pr.hint)}</span></button>`).join("")}
        </div>
        <div class="r2-omni-hint">Paste a single URL, multiline batch, LinkedIn/X post with links, or source excerpt. Or type a phrase like <em>depreciation</em> or <em>latency</em> to search.</div>
      `;
    } else if (check.kind === "single_url") {
      body = `
        <div class="r2-omni-row">
          <span>${check.duplicate ? `Already saved: <strong>${esc(check.duplicate.title)}</strong>` : `Single public URL ready: <code>${esc(check.url)}</code>`}</span>
          <button type="button" class="r2-btn primary sm" data-r2-submit="single">${check.duplicate ? "Open page" : "Save & queue"}</button>
        </div>
      `;
    } else if (check.kind === "batch") {
      body = `
        <div class="r2-omni-row" style="margin-bottom:8px">
          <span class="r2-mono">${check.validCount} valid · ${check.duplicateCount} duplicate · ${check.invalidCount} invalid</span>
          <button type="button" class="r2-btn primary sm" data-r2-submit="batch" ${check.validCount === 0 ? "disabled" : ""}>Queue ${check.validCount} valid</button>
        </div>
        <div class="r2-batch-list">
          ${check.lines.map((l) => `
            <div class="r2-batch-line">
              <code>${esc(l.raw)}</code>
              <span class="is-${l.status}">${esc(l.reason)}</span>
            </div>
          `).join("")}
        </div>
        ${check.invalidCount ? `<div class="r2-omni-hint">Invalid lines remain editable after submission — valid links are never resubmitted.</div>` : ""}
      `;
    } else if (check.kind === "social_post_with_links") {
      if (!ui.omniDestUrl || !check.links.includes(ui.omniDestUrl)) ui.omniDestUrl = check.links[0];
      body = `
        <div class="r2-omni-kicker is-gold">Social post with ${check.links.length} detected link${check.links.length === 1 ? "" : "s"} — choose evidence scope</div>
        <div class="r2-omni-scopes">
          ${[
            ["article", "Article only", "Keep post as discovery context"],
            ["post", "Post only", "Analyze supplied words only"],
            ["both", "Both items", "Separate provenance & citations"],
          ].map(([k, title, sub]) => `
            <button type="button" class="r2-scope-btn ${ui.omniScope === k ? "is-active" : ""}" data-r2-scope="${k}">
              <strong>${title}</strong><span>${sub}</span>
            </button>
          `).join("")}
        </div>
        <div class="r2-omni-fields">
          ${ui.omniScope !== "post" ? `
            <select class="r2-select" data-r2-field="omniDestUrl">
              ${check.links.map((u) => `<option value="${esc(u)}" ${u === ui.omniDestUrl ? "selected" : ""}>${esc(u)}</option>`).join("")}
            </select>
          ` : ""}
          <select class="r2-select" style="width:auto" data-r2-field="omniCoverage">
            <option value="full" ${ui.omniCoverage === "full" ? "selected" : ""}>full coverage</option>
            <option value="excerpt" ${ui.omniCoverage === "excerpt" ? "selected" : ""}>excerpt only</option>
            <option value="abstract-only" ${ui.omniCoverage === "abstract-only" ? "selected" : ""}>abstract-only</option>
          </select>
          <input class="r2-input" style="max-width:180px" data-r2-field="omniAttribution" value="${esc(ui.omniAttribution || "")}" placeholder="Author (optional)" />
          <button type="button" class="r2-btn primary sm" data-r2-submit="social">Confirm &amp; save</button>
        </div>
      `;
    } else if (check.kind === "plain_prose" && !isSearch) {
      body = `
        <div class="r2-omni-kicker">Owner-supplied source text</div>
        <div class="r2-omni-fields">
          <input class="r2-input" data-r2-field="omniTitle" value="${esc(ui.omniTitle || "")}" placeholder="Title (optional)" />
          <input class="r2-input" style="max-width:180px" data-r2-field="omniAttribution" value="${esc(ui.omniAttribution || "")}" placeholder="Author (optional)" />
          <select class="r2-select" style="width:auto" data-r2-field="omniCoverage">
            <option value="full" ${ui.omniCoverage === "full" ? "selected" : ""}>full</option>
            <option value="excerpt" ${ui.omniCoverage === "excerpt" ? "selected" : ""}>excerpt</option>
            <option value="abstract-only" ${ui.omniCoverage === "abstract-only" ? "selected" : ""}>abstract-only</option>
          </select>
          <button type="button" class="r2-btn primary sm" data-r2-submit="prose">Retain text</button>
        </div>
      `;
    } else if (check.kind === "oversize_text") {
      body = `<div class="r2-warn-line">Exceeds ${check.maxChars.toLocaleString()} characters (${check.charCount.toLocaleString()} entered). Nothing was clipped or saved.</div>`;
    } else {
      const hits = store.searchLibrary(trimmed, { sort: "rating" });
      body = `
        <div class="r2-omni-kicker">${hits.length.toLocaleString()} match${hits.length === 1 ? "" : "es"} across ${store.getCounts().total.toLocaleString()} sources</div>
        <div class="r2-search-hits">
          ${hits.slice(0, 8).map((h) => `
            <button type="button" class="r2-hit-row" data-r2-open-item="${h.id}">
              <div>
                <strong>${esc(h.title)}</strong>
                <span>${esc(h.domain)} · ${esc(h.topics[0] || "")} · ${esc(h.coverage)}</span>
              </div>
              <span class="r2-mono">${h.rating ? h.rating.overall.toFixed(1) : "—"}</span>
            </button>
          `).join("") || `<div class="r2-omni-hint">No matches. Paste a URL or longer text to capture it.</div>`}
        </div>
      `;
    }

    return `
      <div class="r2-omni-panel" role="dialog" aria-label="Search and universal capture">
        <textarea class="r2-textarea" rows="${ui.omniRaw.includes("\n") ? 4 : 2}" data-r2-omni-ta placeholder="Search titles, passages, topics — or paste a URL, batch, LinkedIn post, or excerpt…">${esc(ui.omniRaw)}</textarea>
        <div class="r2-omni-body">${body}</div>
        <div class="r2-omni-foot">
          <input class="r2-input r2-note-input" data-r2-omni-note value="${esc(ui.omniNote || "")}" placeholder="Private note (local only — never sent to inference)" />
          <div style="display:flex;gap:6px">
            ${trimmed ? `<button type="button" class="r2-btn ghost sm" data-r2-omni-clear>Clear</button>` : ""}
            <button type="button" class="r2-btn ghost sm" data-r2-omni-close>Close</button>
          </div>
        </div>
      </div>
    `;
  }

  function bindOmniEvents(root, ui, store, cbs) {
    const trigger = root.querySelector("[data-r2-omni-trigger]");
    if (trigger) {
      trigger.addEventListener("focus", () => {
        if (!ui.omniOpen) {
          ui.omniOpen = true;
          cbs.render();
          const ta = root.querySelector("[data-r2-omni-ta]");
          if (ta) ta.focus();
        }
      });
    }
    const openBtn = root.querySelector("[data-r2-omni-open]");
    if (openBtn) openBtn.addEventListener("click", () => { ui.omniOpen = !ui.omniOpen; cbs.render(); });
    const closeBtn = root.querySelector("[data-r2-omni-close]");
    if (closeBtn) closeBtn.addEventListener("click", () => { ui.omniOpen = false; cbs.render(); });
    const clearBtn = root.querySelector("[data-r2-omni-clear]");
    if (clearBtn) clearBtn.addEventListener("click", () => { ui.omniRaw = ""; cbs.render(); });

    root.querySelectorAll("[data-r2-preset]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const pr = CAPTURE_PRESETS.find((x) => x.id === btn.dataset.r2Preset);
        if (pr) { ui.omniRaw = pr.value; cbs.render(); }
      });
    });

    const ta = root.querySelector("[data-r2-omni-ta]");
    if (ta) {
      ta.addEventListener("input", () => {
        const pos = ta.selectionStart;
        ui.omniRaw = ta.value;
        cbs.render();
        const next = root.querySelector("[data-r2-omni-ta]");
        if (next) { next.focus(); next.setSelectionRange(pos, pos); }
      });
    }
    const note = root.querySelector("[data-r2-omni-note]");
    if (note) note.addEventListener("input", () => { ui.omniNote = note.value; });

    root.querySelectorAll("[data-r2-scope]").forEach((btn) => {
      btn.addEventListener("click", () => { ui.omniScope = btn.dataset.r2Scope; cbs.render(); });
    });
    root.querySelectorAll("[data-r2-field]").forEach((el) => {
      el.addEventListener("change", () => { ui[el.dataset.r2Field] = el.value; });
      el.addEventListener("input", () => { ui[el.dataset.r2Field] = el.value; });
    });
    root.querySelectorAll("[data-r2-open-item]").forEach((btn) => {
      btn.addEventListener("click", () => {
        ui.omniOpen = false;
        cbs.openItem(btn.dataset.r2OpenItem);
      });
    });
    root.querySelectorAll("[data-r2-submit]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const mode = btn.dataset.r2Submit;
        if (mode === "single") {
          const check = analyzeCaptureInput(ui.omniRaw, store.getState().items);
          if (check.duplicate) { ui.omniOpen = false; cbs.openItem(check.duplicate.id); return; }
          store.submitSingleUrl(ui.omniRaw, ui.omniNote);
          ui.omniRaw = ""; ui.omniNote = ""; ui.omniOpen = false; cbs.render();
        } else if (mode === "batch") {
          const r = store.submitBatch(ui.omniRaw, ui.omniNote);
          if (r.ok) {
            ui.omniRaw = r.rejected.map((l) => l.raw).join("\n");
            if (!ui.omniRaw) ui.omniOpen = false;
            cbs.render();
          }
        } else if (mode === "social") {
          const r = store.submitSocialPost({
            text: ui.omniRaw,
            scope: ui.omniScope,
            destinationUrl: ui.omniDestUrl,
            attribution: ui.omniAttribution,
            coverage: ui.omniCoverage,
            privateNote: ui.omniNote,
          });
          if (r.ok) { ui.omniRaw = ""; ui.omniNote = ""; ui.omniOpen = false; cbs.render(); }
        } else if (mode === "prose") {
          const r = store.submitPastedText({
            text: ui.omniRaw,
            title: ui.omniTitle,
            attribution: ui.omniAttribution,
            coverage: ui.omniCoverage,
            privateNote: ui.omniNote,
          });
          if (r.ok) { ui.omniRaw = ""; ui.omniNote = ""; ui.omniOpen = false; cbs.render(); }
        }
      });
    });
  }

  /** Full B-grade Engine settings & telemetry console styled with C's visual calm. */
  function renderFullEngineBody(store) {
    const state = store.getState();
    const eng = state.engine;
    const usage = store.getUsageSummary();
    const counts = store.getCounts();
    const activeP = store.getActiveProvider();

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

        <div class="r2-eng-settings-grid">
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
      </div>
    `;
  }

  function bindFullEngineEvents(root, store, onUpdate) {
    const ref = root.querySelector("[data-r2e-refresh]");
    if (ref) ref.addEventListener("click", () => { store.refreshModels(); onUpdate(); });
    const tog = root.querySelector("[data-r2e-toggle-analysis]");
    if (tog) tog.addEventListener("click", () => { store.toggleAnalysis(); onUpdate(); });
    root.querySelectorAll("[data-r2e-provider]").forEach((btn) => btn.addEventListener("click", () => { store.selectProvider(btn.dataset.r2eProvider); onUpdate(); }));
    root.querySelectorAll("[data-r2e-conn]").forEach((btn) => btn.addEventListener("click", () => { store.toggleConnection(btn.dataset.r2eConn); onUpdate(); }));
    root.querySelectorAll("[data-r2e-consent]").forEach((btn) => btn.addEventListener("click", () => { store.toggleConsent(btn.dataset.r2eConsent); onUpdate(); }));
    root.querySelectorAll("[data-r2e-model]").forEach((btn) => btn.addEventListener("click", () => {
      const [provId, slug] = btn.dataset.r2eModel.split(":");
      if (store.getState().engine.provider !== provId) store.selectProvider(provId);
      store.selectModel(slug);
      onUpdate();
    }));
    const dep = root.querySelector("[data-r2e-depth]");
    if (dep) dep.addEventListener("change", () => { store.setDepth(dep.value); onUpdate(); });
    const bud = root.querySelector("[data-r2e-budget]");
    if (bud) bud.addEventListener("change", () => { store.setBudget(bud.value); onUpdate(); });
    root.querySelectorAll("[data-r2e-sched]").forEach((inp) => inp.addEventListener("change", () => {
      const key = inp.dataset.r2eSched;
      store.setSchedule({ [key]: key === "workloadCap" ? Math.max(1, Number(inp.value) || 25) : inp.value });
      onUpdate();
    }));
    root.querySelectorAll("[data-r2e-policy]").forEach((btn) => btn.addEventListener("click", () => { store.toggleCapturePolicy(btn.dataset.r2ePolicy); onUpdate(); }));
    root.querySelectorAll("[data-r2e-revoke]").forEach((btn) => btn.addEventListener("click", () => { store.revokeHost(btn.dataset.r2eRevoke); onUpdate(); }));
  }

  /** Interactive SVG Knowledge Map / Constellation scaling cleanly with topic counts. */
  function renderInteractiveMap(store, selectedNodeId, edgeFilter) {
    const state = store.getState();
    const allItems = store.getAllItems();
    const ef = edgeFilter || "all";

    const topicCounts = {};
    for (const item of allItems) {
      for (const t of item.topics) {
        topicCounts[t] = (topicCounts[t] || 0) + 1;
      }
    }

    const topicPos = {
      "kp-verification": { x: 195, y: 120 },
      "kp-security": { x: 525, y: 120 },
      "kp-local-first": { x: 525, y: 315 },
      "kp-economics": { x: 195, y: 315 },
    };
    const sourcePos = {
      "src-1": { x: 92, y: 62 },
      "src-9": { x: 268, y: 46 },
      "src-7": { x: 360, y: 132 },
      "src-2": { x: 632, y: 64 },
      "src-10": { x: 632, y: 174 },
      "src-3": { x: 632, y: 270 },
      "src-6": { x: 615, y: 376 },
      "src-8": { x: 432, y: 376 },
      "src-4": { x: 92, y: 372 },
      "src-5": { x: 215, y: 222 },
    };

    const lines = [];
    state.knowledgePages.forEach((kp) => {
      const tp = topicPos[kp.id];
      if (ef === "all") {
        kp.sourceIds.forEach((sid) => {
          const sp = sourcePos[sid];
          if (tp && sp) lines.push(`<line x1="${tp.x}" y1="${tp.y}" x2="${sp.x}" y2="${sp.y}" stroke="rgba(180,210,255,0.17)" stroke-width="1"/>`);
        });
      }
      kp.relationships.forEach((r) => {
        const isDis = r.type === "Unresolved disagreement";
        if (ef === "disagreement" && !isDis) return;
        if (ef === "supported" && r.type !== "Source-supported") return;
        const a = sourcePos[r.from];
        const b = sourcePos[r.to];
        if (a && b) {
          lines.push(`<line x1="${a.x}" y1="${a.y}" x2="${b.x}" y2="${b.y}" stroke="${isDis ? "#e6b84c" : "#5ad2f4"}" stroke-width="${isDis ? 2 : 1.4}" stroke-dasharray="${isDis ? "5 4" : "none"}" opacity="0.8"/>`);
        }
      });
    });

    const selectedKp = state.knowledgePages.find((k) => k.id === selectedNodeId) || null;
    const selectedItem = !selectedKp ? store.getItem(selectedNodeId) : null;

    return `
      <div class="r2-map-grid">
        <div class="r2-map-stage">
          <div class="r2-map-toolbar">
            <span class="r2-mono r2-muted">KNOWLEDGE MAP · ${allItems.length.toLocaleString()} indexed sources</span>
            <div style="display:flex;gap:5px;flex-wrap:wrap">
              ${[["all", "All edges"], ["supported", "Supported"], ["disagreement", "Disagreements"]].map(([k, l]) => `
                <button type="button" class="r2-chip ${ef === k ? "is-active" : ""}" data-r2m-edge="${k}">${l}</button>
              `).join("")}
            </div>
          </div>
          <svg viewBox="0 0 720 426" role="img" aria-label="Interactive Holocron knowledge map">
            ${lines.join("")}
            ${state.knowledgePages.map((kp) => {
              const pos = topicPos[kp.id];
              const isSel = selectedNodeId === kp.id;
              const cnt = topicCounts[kp.topic] || kp.sourceIds.length;
              const radius = Math.min(34, 20 + Math.sqrt(cnt) * 0.8);
              return `
                <g class="r2-map-node" data-r2m-node="${kp.id}">
                  <circle cx="${pos.x}" cy="${pos.y}" r="${isSel ? radius + 3 : radius}" fill="${isSel ? "rgba(90,210,244,0.22)" : "#0f1524"}" stroke="${kp.disagreement ? "#e6b84c" : "#5ad2f4"}" stroke-width="${isSel ? 2.4 : 1.6}"/>
                  <text x="${pos.x}" y="${pos.y + 4}" text-anchor="middle" fill="#eef2fa" font-size="11" font-family="JetBrains Mono, monospace">${cnt}</text>
                  <text x="${pos.x}" y="${pos.y + radius + 16}" text-anchor="middle" fill="#eef2fa" font-size="11" font-weight="600">${esc(kp.topic.split(" & ")[0])}</text>
                </g>
              `;
            }).join("")}
            ${state.items.map((it) => {
              const pos = sourcePos[it.id];
              if (!pos) return "";
              const isSel = selectedNodeId === it.id;
              const fill = it.status === "ready" ? "#34d399" : it.status === "needs_fix" ? "#e6b84c" : "#5ad2f4";
              return `
                <g class="r2-map-node" data-r2m-node="${it.id}">
                  <circle cx="${pos.x}" cy="${pos.y}" r="${isSel ? 9 : 6.5}" fill="${fill}"/>
                  <text x="${pos.x}" y="${pos.y + 18}" text-anchor="middle" fill="#a5b1c7" font-size="9.5">${esc(it.title.slice(0, 18))}…</text>
                </g>
              `;
            }).join("")}
          </svg>
        </div>

        <aside class="r2-map-inspector">
          ${selectedKp ? `
            <p class="r2-eyebrow">Topic Cluster · ${topicCounts[selectedKp.topic] || selectedKp.sourceIds.length} items</p>
            <h3>${esc(selectedKp.topic)}</h3>
            <p class="r2-muted">${esc(selectedKp.summary)}</p>
            ${selectedKp.disagreement ? `
              <div class="r2-dis-box">
                <strong>${esc(selectedKp.disagreement.title)}</strong>
                <p>${esc(selectedKp.disagreement.sideA.label)} vs. ${esc(selectedKp.disagreement.sideB.label)}</p>
              </div>
            ` : ""}
            <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:12px">
              <button type="button" class="r2-btn primary sm" data-r2m-open-topic="${selectedKp.id}">Read Topic Page →</button>
              <button type="button" class="r2-btn sm" data-r2m-filter-topic="${esc(selectedKp.topic)}">Filter Library</button>
            </div>
          ` : selectedItem ? `
            <p class="r2-eyebrow">Source Item · ${esc(selectedItem.domain)}</p>
            <h3>${esc(selectedItem.title)}</h3>
            <p class="r2-muted">${esc(selectedItem.status === "ready" ? selectedItem.briefSummary : selectedItem.blockerHeadline || selectedItem.stageLabel)}</p>
            <button type="button" class="r2-btn primary sm" style="margin-top:10px" data-r2m-open-item="${selectedItem.id}">Read Full Page →</button>
          ` : `<p class="r2-muted">Click any topic node or source dot to inspect relationships.</p>`}
        </aside>
      </div>
    `;
  }

  /** Build folder tree summary (Domain -> Topic -> count) scaling smoothly to 1,000+ items. */
  function buildFolderTree(store) {
    const items = store.getAllItems();
    const domains = new Map();
    for (const it of items) {
      if (!domains.has(it.domain)) domains.set(it.domain, { name: it.domain, count: 0, topics: new Map() });
      const d = domains.get(it.domain);
      d.count += 1;
      for (const t of it.topics) {
        d.topics.set(t, (d.topics.get(t) || 0) + 1);
      }
    }
    return [...domains.values()].map((d) => ({
      name: d.name,
      count: d.count,
      topics: [...d.topics.entries()].map(([name, count]) => ({ name, count })).sort((a, b) => b.count - a.count),
    }));
  }

  /** Reusable Wikipedia-style Topic Knowledge Page body. */
  function renderWikipediaTopicPage(kp, store) {
    const allTopicItems = store.searchLibrary("", { topic: kp.topic, sort: "rating" });
    return `
      <article class="r2-wiki-doc">
        <p class="r2-eyebrow">Knowledge Page · ${esc(kp.domain)}</p>
        <h1 class="r2-wiki-title">${esc(kp.topic)}</h1>
        <p class="r2-wiki-lead">${esc(kp.summary)}</p>

        ${kp.disagreement ? `
          <section class="r2-dis-box">
            <h3>${esc(kp.disagreement.title)}</h3>
            <div class="r2-dis-cols">
              <div>
                <strong>${esc(kp.disagreement.sideA.label)}</strong>
                <p>${esc(kp.disagreement.sideA.position)}</p>
                <button type="button" class="r2-cite-link" data-r2-open-item="${kp.disagreement.sideA.sourceId}">Open source →</button>
              </div>
              <div>
                <strong>${esc(kp.disagreement.sideB.label)}</strong>
                <p>${esc(kp.disagreement.sideB.position)}</p>
                <button type="button" class="r2-cite-link" data-r2-open-item="${kp.disagreement.sideB.sourceId}">Open source →</button>
              </div>
            </div>
            <p class="r2-muted" style="margin-top:8px;font-size:12px">${esc(kp.disagreement.note)}</p>
          </section>
        ` : ""}

        <h2 class="r2-wiki-h2">Mapped Relationships</h2>
        <div class="r2-table-scroll">
          <table class="r2-table">
            <thead><tr><th>Type</th><th>Source A</th><th>Source B</th><th>Basis</th></tr></thead>
            <tbody>
              ${kp.relationships.map((r) => {
                const a = store.getItem(r.from);
                const b = store.getItem(r.to);
                return `
                  <tr>
                    <td class="r2-mono" style="color:${r.type === "Unresolved disagreement" ? "#e6b84c" : "#5ad2f4"}">${esc(r.type)}</td>
                    <td><button type="button" class="r2-cite-link" data-r2-open-item="${r.from}">${esc(a ? a.title.slice(0, 34) : r.from)}</button></td>
                    <td><button type="button" class="r2-cite-link" data-r2-open-item="${r.to}">${esc(b ? b.title.slice(0, 34) : r.to)}</button></td>
                    <td>${esc(r.explanation)}</td>
                  </tr>
                `;
              }).join("")}
            </tbody>
          </table>
        </div>

        <h2 class="r2-wiki-h2">Sources in this topic (${allTopicItems.length.toLocaleString()})</h2>
        <div class="r2-wiki-source-list">
          ${allTopicItems.slice(0, 20).map((it) => `
            <div class="r2-wiki-source-row">
              <button type="button" class="r2-cite-link" data-r2-open-item="${it.id}">${esc(it.title)}</button>
              <span class="r2-mono r2-muted">${esc(it.publisher)} · ${esc(it.coverage)} · ${it.rating ? it.rating.overall.toFixed(1) : "—"}</span>
            </div>
          `).join("")}
          ${allTopicItems.length > 20 ? `<p class="r2-muted" style="font-size:12px">Showing top 20 of ${allTopicItems.length.toLocaleString()}. Use Library to filter and paginate all items.</p>` : ""}
        </div>
      </article>
    `;
  }

  window.HolocronR2 = {
    holocronMark,
    renderOmniDropdown,
    bindOmniEvents,
    renderFullEngineBody,
    bindFullEngineEvents,
    renderInteractiveMap,
    buildFolderTree,
    renderWikipediaTopicPage,
    formatBytes,
  };
})();
