/* R3-B · CLEAN DESK — Round 3 minimalist option
 * Persistent shell with targeted in-place DOM patching (zero full-page glitch on ticks).
 * Natural 2-button Capture/Advanced bar, Today Mark Read + Archive + J/K/Enter triage,
 * complete Needs Fix recovery with original links, single-column Wikipedia Reader with
 * inline expandable [1] quote callouts, Cluster Ribbon Library, upgraded Map, and full Engine.
 */
(function () {
  "use strict";

  window.HolocronConcepts = window.HolocronConcepts || {};

  window.HolocronConcepts["R3-B"] = function mountCleanDeskR3(root, store) {
    const { escapeHtml: esc } = window.HolocronEngine;
    const R2 = window.HolocronR2;
    const R3 = window.HolocronR3;

    const ui = {
      view: "today", // today | reader | topic | library | engine
      previousView: "today",
      previousScroll: 0,
      todayTab: "active", // active | archive
      archiveFilter: "all",
      cursorIdx: 0,
      activeItemId: null,
      activeTopicId: null,
      expandedClaimId: null,
      spotlightPassageId: null,
      detailMode: "both",
      // 2-button Capture / Advanced bar
      capQuick: "",
      capSearchOpen: false,
      capDupItemId: null,
      advOpen: false,
      advRaw: "",
      advNote: "",
      advScope: "both",
      advDestUrl: "",
      advTitle: "",
      advAttribution: "",
      advCoverage: "excerpt",
      // Recovery drafts
      inlineManualOpen: {},
      unblockDrafts: {},
      unblockNotes: {},
      unblockCov: {},
      unblockScope: {},
      // Library
      libMode: "list", // list | map
      libQuery: "",
      libDomain: "all",
      libTopic: "all",
      libGroupBy: "topic",
      libSort: "recent",
      libPage: 1,
      // Map
      mapNodeId: "kp-economics",
      mapEdgeFilter: "all",
    };

    const PAGE_SIZE = 30;

    root.innerHTML = `
      <div class="r3b-shell">
        <header class="r3b-top" data-r3-header></header>
        <main class="r3b-main" data-r3-main></main>
        <nav class="r3b-mob-nav" data-r3-mobnav aria-label="Mobile navigation"></nav>
      </div>
    `;
    const headerEl = root.querySelector("[data-r3-header]");
    const mainEl = root.querySelector("[data-r3-main]");
    const mobNavEl = root.querySelector("[data-r3-mobnav]");

    function chipText() {
      const c = store.getCounts();
      const p = store.getActiveProvider();
      return c.analyzing > 0 ? `Analyzing ${c.analyzing}` : `${p.shortLabel} · ${p.activeModel}`;
    }

    function navKey() {
      if (ui.view === "library" && ui.libMode === "map") return "map";
      return ui.view;
    }

    function updateHeaderStatus() {
      const c = store.getCounts();
      const p = store.getActiveProvider();
      const dot = headerEl.querySelector("[data-live-chip-dot]");
      if (dot) dot.className = `r2-dot ${c.analyzing > 0 ? "working proto-dot-pulse" : !p.canRunAnalysis ? "gold" : "ok"}`;
      const txt = headerEl.querySelector("[data-live-chip-text]");
      if (txt) txt.textContent = chipText();
      const libBtn = headerEl.querySelector('[data-nav="library"]');
      if (libBtn) libBtn.textContent = `Library${c.total > 50 ? ` (${c.total})` : ""}`;
      const activeKey = navKey();
      headerEl.querySelectorAll("[data-nav]").forEach((b) => b.classList.toggle("is-active", b.dataset.nav === activeKey));
      mobNavEl.querySelectorAll("[data-nav]").forEach((b) => b.classList.toggle("is-active", b.dataset.nav === activeKey));
    }

    function captureCbs() {
      return {
        openItem,
        filterLibrary: (q) => {
          ui.libQuery = q;
          ui.libDomain = "all";
          ui.libTopic = "all";
          ui.libMode = "list";
          ui.libPage = 1;
          navigate("library");
        },
        onCaptured: () => {
          updateHeaderStatus();
          if (ui.view === "today") patchQueueZone();
          else if (ui.view === "library" && ui.libMode === "list") patchLibResults();
        },
      };
    }

    function renderHeader() {
      const c = store.getCounts();
      const p = store.getActiveProvider();
      const activeKey = navKey();
      headerEl.innerHTML = `
        <div class="r3b-top-row">
          <div class="r3b-brand-group">
            <button type="button" class="r3b-brand" data-nav="today">
              ${R2.holocronMark(c.analyzing > 0, "#4cc9f0")}
              <span>Holocron</span>
            </button>
            <nav class="r3b-nav" aria-label="Primary">
              <button type="button" class="${activeKey === "today" ? "is-active" : ""}" data-nav="today">Today</button>
              <button type="button" class="${activeKey === "library" ? "is-active" : ""}" data-nav="library">Library${c.total > 50 ? ` (${c.total})` : ""}</button>
              <button type="button" class="${activeKey === "map" ? "is-active" : ""}" data-nav="map">Map</button>
              <button type="button" class="${activeKey === "engine" ? "is-active" : ""}" data-nav="engine">Engine</button>
            </nav>
          </div>
          ${R3.renderCaptureBar(ui, store)}
          <button type="button" class="r3b-engine-btn" data-nav="engine">
            <span class="r2-dot ${c.analyzing > 0 ? "working proto-dot-pulse" : !p.canRunAnalysis ? "gold" : "ok"}" data-live-chip-dot></span>
            <span data-live-chip-text>${esc(chipText())}</span>
          </button>
        </div>
      `;
      mobNavEl.innerHTML = `
        <button type="button" class="${activeKey === "today" ? "is-active" : ""}" data-nav="today">Today</button>
        <button type="button" class="${activeKey === "library" ? "is-active" : ""}" data-nav="library">Library</button>
        <button type="button" class="${activeKey === "map" ? "is-active" : ""}" data-nav="map">Map</button>
        <button type="button" class="${activeKey === "engine" ? "is-active" : ""}" data-nav="engine">Engine</button>
      `;
      headerEl.querySelectorAll("[data-nav]").forEach((b) => b.addEventListener("click", () => navigate(b.dataset.nav)));
      mobNavEl.querySelectorAll("[data-nav]").forEach((b) => b.addEventListener("click", () => navigate(b.dataset.nav)));
      R3.bindCaptureEvents(headerEl, ui, store, captureCbs());
    }

    function navigate(dest) {
      const prevKey = navKey();
      if (dest === "map") { ui.view = "library"; ui.libMode = "map"; }
      else if (dest === "library") { ui.view = "library"; ui.libMode = "list"; }
      else ui.view = dest;
      ui.capSearchOpen = false;
      ui.capDupItemId = null;
      ui.advOpen = false;
      R3.updateCaptureOverlay(headerEl, ui, store, captureCbs());
      updateHeaderStatus();
      renderMain(navKey() !== prevKey);
      window.scrollTo({ top: 0, behavior: "instant" });
    }

    function openItem(id) {
      const it = store.getItem(id);
      if (!it) return;
      if (ui.view !== "reader") { ui.previousView = ui.view; ui.previousScroll = window.scrollY; }
      ui.view = "reader";
      ui.activeItemId = id;
      ui.expandedClaimId = null;
      ui.spotlightPassageId = null;
      ui.capSearchOpen = false;
      ui.advOpen = false;
      if (it.status === "ready") store.markRead(id, true);
      updateHeaderStatus();
      R3.updateCaptureOverlay(headerEl, ui, store, captureCbs());
      renderMain(true);
      window.scrollTo({ top: 0, behavior: "instant" });
    }

    function openTopic(kpId) {
      if (ui.view !== "topic") { ui.previousView = ui.view; ui.previousScroll = window.scrollY; }
      ui.view = "topic";
      ui.activeTopicId = kpId;
      updateHeaderStatus();
      renderMain(true);
      window.scrollTo({ top: 0, behavior: "instant" });
    }

    /* --- TODAY --- */
    function renderQueueZoneHtml() {
      const state = store.getState();
      const needsFix = state.items.filter((i) => i.status === "needs_fix");
      const working = state.items.filter((i) => ["queued", "acquiring", "analyzing", "waiting_for_inference"].includes(i.status));
      return `
        ${needsFix.length ? `
          <section class="r3b-attention" aria-label="Needs attention">
            ${needsFix.map((it) => R3.renderNeedsFixPulseCard(it, ui)).join("")}
          </section>
        ` : ""}
        ${working.map((it) => {
          const pct = Math.min(100, it.progress || 10);
          return `
            <div class="r3b-live-strip" data-live-row="${it.id}">
              <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap">
                <div>
                  <span class="r2-mono" style="color:var(--r2-accent);margin-right:8px" data-live-pct="${it.id}">${pct}%</span>
                  <strong>${esc(it.title)}</strong>
                  <span class="r2-muted" style="font-size:12px;margin-left:8px" data-live-stage="${it.id}">${esc(it.stageLabel)}</span>
                </div>
                ${it.status === "waiting_for_inference" ? `<button type="button" class="r2-btn primary sm" data-proc-now="${it.id}">Process now</button>` : ""}
              </div>
              <div class="r3b-progress-track"><div class="r3b-progress-fill" style="width:${pct}%" data-live-bar="${it.id}"></div></div>
            </div>
          `;
        }).join("")}
      `;
    }

    function renderTodayZoneHtml() {
      const state = store.getState();
      const activeItems = state.items.filter((i) => i.inToday && !i.dismissed && !i.readDone && i.status === "ready");
      const allArchived = state.items.filter((i) => i.inToday && (i.dismissed || i.readDone) && i.status === "ready");
      const readCount = allArchived.filter((i) => i.readDone).length;
      const disCount = allArchived.filter((i) => i.dismissed).length;
      const filteredArchived = ui.archiveFilter === "read"
        ? allArchived.filter((i) => i.readDone)
        : ui.archiveFilter === "dismissed"
          ? allArchived.filter((i) => i.dismissed)
          : allArchived;
      const usedMin = activeItems.reduce((s, i) => s + (i.readMinutes || 4), 0);

      if (ui.cursorIdx >= activeItems.length) ui.cursorIdx = Math.max(0, activeItems.length - 1);

      return `
        <div class="r3-today-head" style="margin-bottom:14px">
          <div>
            <p class="r2-eyebrow">Today · ${usedMin} / ${state.engine.readingBudgetMinutes} min</p>
            <h1 class="r2-h1">${ui.todayTab === "archive" ? "Archive" : "Reading Selection"}</h1>
            <p class="r2-sub">${ui.todayTab === "archive" ? "Everything marked read or dismissed today — restore anytime." : "Keyboard triage: J / K move cursor, Enter opens the clean single-column Wikipedia reader."}</p>
          </div>
          <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
            <div class="r3-seg" role="tablist" aria-label="Today view">
              <button type="button" role="tab" aria-selected="${ui.todayTab === "active"}" class="${ui.todayTab === "active" ? "is-active" : ""}" data-today-tab="active">To Read<span class="r3-seg-count">${activeItems.length}</span></button>
              <button type="button" role="tab" aria-selected="${ui.todayTab === "archive"}" class="${ui.todayTab === "archive" ? "is-active" : ""}" data-today-tab="archive">Archive<span class="r3-seg-count">${allArchived.length}</span></button>
            </div>
            <button type="button" class="r2-btn sm" data-nav="library">Library (${store.getCounts().total.toLocaleString()}) →</button>
          </div>
        </div>

        ${ui.todayTab === "active" ? `
          <div class="r3b-list">
            ${activeItems.length ? activeItems.map((it, idx) => `
              <div class="r3b-row ${idx === ui.cursorIdx ? "is-cursor" : ""}" data-today-row="${idx}">
                <div class="r2-mono" style="color:var(--r2-accent)">${it.readMinutes}m<div style="font-size:10px;color:${it.coverage === "full" ? "var(--r2-ink-3)" : "var(--r2-gold)"}">${esc(it.coverage)}</div></div>
                <div>
                  <div class="r2-mono r2-muted" style="margin-bottom:4px">${esc(it.domain)} · ${esc(it.publisher)} · ${it.rating.overall.toFixed(1)}/5</div>
                  <button type="button" class="r3b-row-title" data-open-item="${it.id}">${esc(it.title)}</button>
                  <p style="font-size:13.5px;color:var(--r2-ink-2);margin:0 0 6px;line-height:1.52">${esc(it.briefSummary)}</p>
                  <div style="font-size:11.5px;color:var(--r2-ink-3)">${esc(it.whySelected)}</div>
                </div>
                <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">
                  <button type="button" class="r2-btn primary sm" data-open-item="${it.id}">Read</button>
                  <button type="button" class="r2-btn r3-btn-read sm" data-mark-read="${it.id}">✓ Mark read</button>
                  <button type="button" class="r2-btn ghost sm" data-dismiss="${it.id}">Dismiss</button>
                </div>
              </div>
            `).join("") : `
              <div class="r3-empty-box" style="border-top:0">All clear for today! ${allArchived.length ? `See <button type="button" class="r2-cite-link" data-today-tab="archive">Archive (${allArchived.length})</button>.` : ""}</div>
            `}
          </div>
        ` : `
          <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:12px">
            <button type="button" class="r2-chip ${ui.archiveFilter === "all" ? "is-active" : ""}" data-arch-filter="all">All (${allArchived.length})</button>
            <button type="button" class="r2-chip ${ui.archiveFilter === "read" ? "is-active" : ""}" data-arch-filter="read">Read (${readCount})</button>
            <button type="button" class="r2-chip ${ui.archiveFilter === "dismissed" ? "is-active" : ""}" data-arch-filter="dismissed">Dismissed (${disCount})</button>
          </div>
          <div class="r3b-list">
            ${filteredArchived.length ? filteredArchived.map((it) => `
              <div class="r3b-row">
                <div class="r2-mono r2-muted">${it.readMinutes}m</div>
                <div>
                  <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:5px">
                    <span class="r3-arch-badge ${it.readDone ? "is-read" : "is-dismissed"}">${it.readDone ? "✓ Read" : "Dismissed"}${it.archivedAt ? ` · ${esc(it.archivedAt)}` : ""}</span>
                    <span class="r2-mono r2-muted">${esc(it.domain)} · ${esc(it.publisher)}</span>
                  </div>
                  <button type="button" class="r3b-row-title" style="font-size:16px" data-open-item="${it.id}">${esc(it.title)}</button>
                  <p style="font-size:13px;color:var(--r2-ink-2);margin:0;line-height:1.5">${esc(it.briefSummary)}</p>
                </div>
                <div style="display:flex;gap:6px;align-items:center">
                  <button type="button" class="r2-btn sm" data-restore="${it.id}">Restore to Today</button>
                </div>
              </div>
            `).join("") : `
              <div class="r3-empty-box" style="border-top:0">No ${ui.archiveFilter === "all" ? "archived" : esc(ui.archiveFilter)} items yet.</div>
            `}
          </div>
        `}
      `;
    }

    function bindQueueZone(zone) {
      zone.querySelectorAll("[data-open-item]").forEach((b) => b.addEventListener("click", () => openItem(b.dataset.openItem)));
      zone.querySelectorAll("[data-proc-now]").forEach((b) => b.addEventListener("click", () => {
        store.processNow(b.dataset.procNow);
        patchQueueZone();
      }));
      R3.bindNeedsFixEvents(zone, ui, store, {
        afterAction: () => { patchQueueZone(); updateHeaderStatus(); },
      });
    }

    function bindTodayZone(zone) {
      zone.querySelectorAll("[data-nav]").forEach((b) => b.addEventListener("click", () => navigate(b.dataset.nav)));
      zone.querySelectorAll("[data-today-tab]").forEach((b) => b.addEventListener("click", () => { ui.todayTab = b.dataset.todayTab; patchTodayZone(); }));
      zone.querySelectorAll("[data-arch-filter]").forEach((b) => b.addEventListener("click", () => { ui.archiveFilter = b.dataset.archFilter; patchTodayZone(); }));
      zone.querySelectorAll("[data-open-item]").forEach((b) => b.addEventListener("click", () => openItem(b.dataset.openItem)));
      zone.querySelectorAll("[data-mark-read]").forEach((b) => b.addEventListener("click", () => { store.markTodayRead(b.dataset.markRead); patchTodayZone(); }));
      zone.querySelectorAll("[data-dismiss]").forEach((b) => b.addEventListener("click", () => { store.dismissFromToday(b.dataset.dismiss); patchTodayZone(); }));
      zone.querySelectorAll("[data-restore]").forEach((b) => b.addEventListener("click", () => { store.restoreToToday(b.dataset.restore); patchTodayZone(); }));
    }

    function patchQueueZone() {
      const z = mainEl.querySelector("[data-r3-queue-zone]");
      if (!z) return;
      z.innerHTML = renderQueueZoneHtml();
      bindQueueZone(z);
    }

    function patchTodayZone() {
      const z = mainEl.querySelector("[data-r3-today-zone]");
      if (!z) return;
      z.innerHTML = renderTodayZoneHtml();
      bindTodayZone(z);
    }

    /* --- READER --- */
    function renderReaderHtml() {
      const it = store.getItem(ui.activeItemId);
      if (!it) return `<p>Source not found.</p>`;
      if (it.status === "needs_fix") return R3.renderNeedsFixWorkbench(it, ui);
      if (it.status !== "ready") {
        return `
          <div class="r3b-reader-wrap">
            <button type="button" class="r2-btn ghost sm" data-back>← Back</button>
            <h1 class="r2-wiki-title">${esc(it.title)}</h1>
            <p class="r2-sub">${esc(it.stageLabel)}</p>
            <div class="r3b-progress-track" style="margin:14px 0"><div class="r3b-progress-fill" style="width:${Math.min(100, it.progress || 10)}%"></div></div>
            ${it.url ? `<a class="r2-btn sm" href="${esc(it.url)}" target="_blank" rel="noopener noreferrer">Open original ↗</a>` : ""}
          </div>
        `;
      }

      return `
        <div class="r3b-reader-wrap">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
            <button type="button" class="r2-btn ghost sm" data-back>← Back to ${esc(ui.previousView)}</button>
            <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
              ${it.inToday ? (it.readDone
                ? `<button type="button" class="r2-btn sm" data-reader-restore="${it.id}">✓ Read · Restore</button>`
                : `<button type="button" class="r2-btn r3-btn-read sm" data-reader-read="${it.id}">✓ Mark read</button>`) : ""}
              ${it.url ? `<a class="r2-btn sm" href="${esc(it.url)}" target="_blank" rel="noopener noreferrer">Open original ↗</a>` : ""}
            </div>
          </div>

          <h1 class="r2-wiki-title" style="margin-top:12px">${esc(it.title)}</h1>

          <div class="r3b-meta-strip">
            <span><strong>${esc(it.publisher)}</strong> · ${esc(it.authors)} · ${esc(it.publishedAt || "Undated")}</span>
            <span class="r2-mono" style="color:${it.coverage === "full" ? "#34d399" : "var(--r2-gold)"}">${esc(it.coverage)} · ${it.readMinutes}m · ${it.rating.overall.toFixed(1)}/5</span>
          </div>

          ${it.coverageNote ? `<div class="r2-dis-box"><strong>Coverage limit:</strong> ${esc(it.coverageNote)}</div>` : ""}
          ${it.discoveryContext && it.discoveryContext.commentary ? `
            <div style="border-left:2px solid var(--r2-accent);background:rgba(76,201,240,0.07);padding:9px 13px;font-size:13px;margin-bottom:16px">
              <span class="r2-mono" style="color:var(--r2-accent);font-size:10px">DISCOVERY POST · ${esc(it.discoveryContext.author)}</span>
              <div style="margin-top:3px">“${esc(it.discoveryContext.commentary)}”</div>
            </div>
          ` : ""}

          <nav class="r3b-jumpbar" aria-label="Section jumps">
            ${[["b-summary", "Summary"], ["b-takeaways", "Takeaways"], ["b-claims", "Claims"], ["b-original", `Original (${it.passages.length})`], ["b-notes", "Notes & Related"]].map(([id, lbl]) => `<button type="button" class="r2-chip" data-scroll-to="${id}">${lbl}</button>`).join("")}
            <div style="flex:1"></div>
            <button type="button" class="r2-chip ${ui.detailMode === "brief" ? "is-active" : ""}" data-detail-mode="brief">Brief</button>
            <button type="button" class="r2-chip ${ui.detailMode === "detailed" ? "is-active" : ""}" data-detail-mode="detailed">Detailed</button>
            <button type="button" class="r2-chip ${ui.detailMode === "both" ? "is-active" : ""}" data-detail-mode="both">Both</button>
          </nav>

          <section id="b-summary" data-r3b-summary>
            ${ui.detailMode !== "detailed" ? `<p class="r2-wiki-lead">${esc(it.briefSummary)}</p>` : ""}
            ${ui.detailMode !== "brief" ? it.detailedSummary.split(/\n{2,}/).map((p) => `<p style="font-size:15px;line-height:1.7;color:#dbe2ed;margin:0 0 14px">${esc(p)}</p>`).join("") : ""}
          </section>

          <section id="b-takeaways">
            <h2 class="r2-wiki-h2">Takeaways</h2>
            <ul style="padding-left:18px;margin:0">
              ${it.takeaways.map((t) => `
                <li style="margin:8px 0;line-height:1.58">
                  <span class="r2-mono" style="font-size:10px;text-transform:uppercase;color:${t.kind === "claim" ? "#34d399" : t.kind === "application" ? "var(--r2-gold)" : "var(--r2-accent)"};margin-right:6px">[${esc(t.kind)}]</span>
                  ${esc(t.text)}
                </li>
              `).join("")}
            </ul>
          </section>

          <section id="b-claims">
            <h2 class="r2-wiki-h2">Claims — click citation to preview passage inline</h2>
            <ol style="padding-left:20px;margin:0">
              ${it.claims.map((c) => {
                const isOpen = ui.expandedClaimId === c.id;
                const pass = it.passages.find((p) => p.id === c.passageId);
                return `
                  <li style="margin:11px 0;line-height:1.58">
                    ${esc(c.text)}
                    <button type="button" class="r2-cite-sup" data-toggle-claim="${c.id}">[${c.passageId}]</button>
                    ${isOpen && pass ? `
                      <div class="r3b-inline-quote">
                        <div style="margin-bottom:4px">“${esc(pass.text)}”</div>
                        <button type="button" class="r2-cite-link r2-mono" style="font-size:11px" data-jump-passage="${pass.id}">Scroll to Passage #${pass.id} in Original ↓</button>
                      </div>
                    ` : ""}
                  </li>
                `;
              }).join("")}
            </ol>
          </section>

          <section id="b-original">
            <h2 class="r2-wiki-h2">Original Source (${it.passages.length} passages)</h2>
            ${it.passages.map((p) => `
              <div class="r2-passage-row ${ui.spotlightPassageId === p.id ? "is-spotlit" : ""}" id="r3b-p-${p.id}">
                <span class="r2-mono r2-muted">#${p.id}</span>
                <span>${esc(p.text)}</span>
              </div>
            `).join("")}
          </section>

          <section id="b-notes">
            <h2 class="r2-wiki-h2">Related Topics &amp; Personal Note</h2>
            <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px">
              ${it.topics.map((t) => {
                const kp = store.getTopicPage(t);
                return kp
                  ? `<button type="button" class="r2-btn sm" data-open-topic="${kp.id}">⟠ ${esc(t)}</button>`
                  : `<button type="button" class="r2-btn sm" data-lib-topic="${esc(t)}">${esc(t)}</button>`;
              }).join("")}
            </div>
            <textarea class="r2-textarea" rows="4" data-note="${it.id}" placeholder="Personal note (local only — excluded from inference)…">${esc(it.privateNote || "")}</textarea>
          </section>
        </div>
      `;
    }

    /* --- LIBRARY (targeted results patching) --- */
    function renderLibResultsHtml() {
      const matched = store.searchLibrary(ui.libQuery, {
        domain: ui.libDomain,
        topic: ui.libTopic,
        sort: ui.libSort,
      });
      const totalPages = Math.max(1, Math.ceil(matched.length / PAGE_SIZE));
      if (ui.libPage > totalPages) ui.libPage = totalPages;
      const start = (ui.libPage - 1) * PAGE_SIZE;
      const pageItems = matched.slice(start, start + PAGE_SIZE);

      let groupedHtml = "";
      if (ui.libGroupBy === "flat") {
        groupedHtml = pageItems.map((it) => `
          <div class="r3b-row" style="grid-template-columns:minmax(0,1fr) 150px 96px 56px;padding:12px 16px">
            <div>
              <button type="button" class="r2-cite-link" style="color:var(--r2-ink);text-decoration:none;font-weight:500" data-open-item="${it.id}">${esc(it.title)}</button>
              ${it.status === "needs_fix" && it.url ? `<div style="margin-top:2px"><a class="r2-cite-link" style="font-size:11px" href="${esc(it.url)}" target="_blank" rel="noopener noreferrer">Open original ↗</a></div>` : ""}
            </div>
            <span class="r2-muted" style="font-size:12px">${esc(it.topics[0] || "")}</span>
            <span class="r2-mono" style="color:${it.coverage === "full" ? "#34d399" : "var(--r2-gold)"}">${esc(it.coverage === "none" ? R3.statusLabel(it.status) : it.coverage)}</span>
            <span class="r2-mono" style="text-align:right">${it.rating ? it.rating.overall.toFixed(1) : "—"}</span>
          </div>
        `).join("");
      } else {
        const groups = new Map();
        for (const it of pageItems) {
          const k = ui.libGroupBy === "domain" ? it.domain : ui.libGroupBy === "status" ? R3.statusLabel(it.status) : (it.topics[0] || it.domain);
          if (!groups.has(k)) groups.set(k, []);
          groups.get(k).push(it);
        }
        groupedHtml = [...groups.entries()].map(([k, list]) => `
          <div class="r3b-group-head"><span>${esc(k)}</span><span>${list.length} shown</span></div>
          ${list.map((it) => `
            <div class="r3b-row" style="grid-template-columns:minmax(0,1fr) 110px 56px;padding:11px 16px">
              <div>
                <button type="button" class="r2-cite-link" style="color:var(--r2-ink);text-decoration:none;font-weight:500" data-open-item="${it.id}">${esc(it.title)}</button>
                <div class="r2-muted" style="font-size:11px">
                  ${esc(it.publisher)} · ${esc(it.publishedAt || "pending")}
                  ${it.status === "needs_fix" && it.url ? ` · <a class="r2-cite-link" style="font-size:11px" href="${esc(it.url)}" target="_blank" rel="noopener noreferrer">Open original ↗</a>` : ""}
                </div>
              </div>
              <span class="r2-mono" style="color:${it.coverage === "full" ? "#34d399" : "var(--r2-gold)"}">${esc(it.coverage === "none" ? R3.statusLabel(it.status) : it.coverage)}</span>
              <span class="r2-mono" style="text-align:right">${it.rating ? it.rating.overall.toFixed(1) : "—"}</span>
            </div>
          `).join("")}
        `).join("");
      }

      return `
        <div class="r3b-list">${groupedHtml || `<div class="r3-empty-box" style="border-top:0">No matches found.</div>`}</div>
        <div class="r2-pager">
          <span class="r2-mono r2-muted">Showing ${matched.length ? start + 1 : 0}–${Math.min(start + PAGE_SIZE, matched.length)} of ${matched.length.toLocaleString()}</span>
          <div style="display:flex;gap:6px">
            <button type="button" class="r2-btn sm" data-lib-page="${ui.libPage - 1}" ${ui.libPage <= 1 ? "disabled" : ""}>← Prev</button>
            <span class="r2-mono" style="padding:4px 8px">Page ${ui.libPage} / ${totalPages}</span>
            <button type="button" class="r2-btn sm" data-lib-page="${ui.libPage + 1}" ${ui.libPage >= totalPages ? "disabled" : ""}>Next →</button>
          </div>
        </div>
      `;
    }

    function patchLibResults() {
      const zone = mainEl.querySelector("[data-r3-lib-results]");
      if (!zone) return;
      zone.innerHTML = renderLibResultsHtml();
      const cnt = mainEl.querySelector("[data-r3-lib-count]");
      if (cnt) {
        const m = store.searchLibrary(ui.libQuery, { domain: ui.libDomain, topic: ui.libTopic, sort: ui.libSort });
        cnt.textContent = `${m.length.toLocaleString()} matches`;
      }
      zone.querySelectorAll("[data-open-item]").forEach((b) => b.addEventListener("click", () => openItem(b.dataset.openItem)));
      zone.querySelectorAll("[data-lib-page]").forEach((b) => b.addEventListener("click", () => {
        ui.libPage = Number(b.dataset.libPage);
        patchLibResults();
        window.scrollTo({ top: 0, behavior: "smooth" });
      }));
    }

    function patchMapZone() {
      const zone = mainEl.querySelector("[data-r3-map-zone]");
      if (!zone) return;
      zone.innerHTML = R3.renderUpgradedMap(store, ui.mapNodeId, ui.mapEdgeFilter);
      R3.bindUpgradedMapEvents(zone, ui, store, {
        patchMap: patchMapZone,
        openItem,
        openTopic,
        filterTopic: (topic) => {
          ui.libDomain = "all"; ui.libTopic = topic; ui.libMode = "list"; ui.libPage = 1; ui.view = "library";
          updateHeaderStatus();
          renderMain(true);
        },
      });
    }

    function renderLibraryHtml() {
      const c = store.getCounts();
      const tree = R2.buildFolderTree(store);
      const scaleOn = store.getScaleMode();
      const matched = store.searchLibrary(ui.libQuery, { domain: ui.libDomain, topic: ui.libTopic, sort: ui.libSort });

      return `
        <div style="display:flex;justify-content:space-between;align-items:flex-end;gap:14px;flex-wrap:wrap;margin-bottom:14px">
          <div>
            <p class="r2-eyebrow">Cluster Explorer · ${c.total.toLocaleString()} indexed</p>
            <h1 class="r2-h1">${ui.libMode === "map" ? "Knowledge Map" : "Library"}</h1>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap">
            <button type="button" class="r2-btn sm ${scaleOn ? "gold" : ""}" data-toggle-scale>${scaleOn ? "✓ 1,000-item scale active" : "Preview 1,000-item scale"}</button>
            <button type="button" class="r2-btn sm ${ui.libMode === "list" ? "primary" : ""}" data-lib-mode="list">List</button>
            <button type="button" class="r2-btn sm ${ui.libMode === "map" ? "primary" : ""}" data-lib-mode="map">Map</button>
          </div>
        </div>

        ${ui.libMode === "map"
          ? `<div data-r3-map-zone>${R3.renderUpgradedMap(store, ui.mapNodeId, ui.mapEdgeFilter)}</div>`
          : `
            <div class="r3b-ribbon">
              <button type="button" class="r2-chip ${ui.libDomain === "all" && ui.libTopic === "all" ? "is-active" : ""}" data-cluster="all:all">All (${c.total.toLocaleString()})</button>
              ${tree.map((d) => `<button type="button" class="r2-chip ${ui.libDomain === d.name ? "is-active" : ""}" data-cluster="${esc(d.name)}:all">${esc(d.name)} (${d.count})</button>`).join("")}
            </div>

            <div class="r3b-lib-bar">
              <input class="r2-input" style="max-width:300px" type="search" data-lib-query value="${esc(ui.libQuery)}" placeholder="Filter library…" />
              <select class="r2-select" style="width:auto" data-lib-groupby>
                <option value="topic" ${ui.libGroupBy === "topic" ? "selected" : ""}>Group by: Topic</option>
                <option value="domain" ${ui.libGroupBy === "domain" ? "selected" : ""}>Group by: Domain</option>
                <option value="status" ${ui.libGroupBy === "status" ? "selected" : ""}>Group by: Status</option>
                <option value="flat" ${ui.libGroupBy === "flat" ? "selected" : ""}>Flat list</option>
              </select>
              <select class="r2-select" style="width:auto" data-lib-sort>
                <option value="recent" ${ui.libSort === "recent" ? "selected" : ""}>Sort: Recent</option>
                <option value="rating" ${ui.libSort === "rating" ? "selected" : ""}>Sort: Rating</option>
                <option value="shortest" ${ui.libSort === "shortest" ? "selected" : ""}>Sort: Shortest</option>
                <option value="title" ${ui.libSort === "title" ? "selected" : ""}>Sort: Title</option>
              </select>
              <span class="r2-mono r2-muted" style="margin-left:auto" data-r3-lib-count>${matched.length.toLocaleString()} matches</span>
            </div>
            <div data-r3-lib-results>${renderLibResultsHtml()}</div>
          `}
      `;
    }

    function renderMain(animateView) {
      let body = "";
      if (ui.view === "today") {
        body = `<div data-r3-queue-zone>${renderQueueZoneHtml()}</div><div data-r3-today-zone>${renderTodayZoneHtml()}</div>`;
      } else if (ui.view === "reader") {
        body = renderReaderHtml();
      } else if (ui.view === "topic") {
        const kp = store.getKnowledgePage(ui.activeTopicId);
        body = `<button type="button" class="r2-btn ghost sm" data-back style="margin-bottom:12px">← Back</button><div class="r3b-list" style="padding:24px">${kp ? R2.renderWikipediaTopicPage(kp, store) : "Not found"}</div>`;
      } else if (ui.view === "library") {
        body = renderLibraryHtml();
      } else if (ui.view === "engine") {
        body = R3.renderFullEngineBody(store);
      }

      mainEl.innerHTML = body;
      if (animateView) {
        mainEl.classList.remove("r3-view-enter");
        void mainEl.offsetWidth;
        mainEl.classList.add("r3-view-enter");
      }
      bindMainEvents();
    }

    function bindMainEvents() {
      if (ui.view === "today") {
        const qz = mainEl.querySelector("[data-r3-queue-zone]");
        const tz = mainEl.querySelector("[data-r3-today-zone]");
        if (qz) bindQueueZone(qz);
        if (tz) bindTodayZone(tz);
        return;
      }
      if (ui.view === "engine") {
        R3.bindFullEngineEvents(mainEl, store, () => { updateHeaderStatus(); renderMain(false); });
        return;
      }
      if (ui.view === "library") {
        const st = mainEl.querySelector("[data-toggle-scale]");
        if (st) st.addEventListener("click", () => {
          store.setScaleMode(!store.getScaleMode());
          ui.libPage = 1;
          updateHeaderStatus();
          renderMain(false);
        });
        mainEl.querySelectorAll("[data-lib-mode]").forEach((b) => b.addEventListener("click", () => {
          ui.libMode = b.dataset.libMode;
          updateHeaderStatus();
          renderMain(true);
        }));
        if (ui.libMode === "map") {
          patchMapZone();
          return;
        }
        mainEl.querySelectorAll("[data-cluster]").forEach((b) => b.addEventListener("click", () => {
          const [d, t] = b.dataset.cluster.split(":");
          ui.libDomain = d; ui.libTopic = t; ui.libPage = 1;
          mainEl.querySelectorAll("[data-cluster]").forEach((c) => c.classList.toggle("is-active", c === b));
          patchLibResults();
        }));
        const q = mainEl.querySelector("[data-lib-query]");
        if (q) q.addEventListener("input", () => { ui.libQuery = q.value; ui.libPage = 1; patchLibResults(); });
        const gb = mainEl.querySelector("[data-lib-groupby]");
        if (gb) gb.addEventListener("change", () => { ui.libGroupBy = gb.value; patchLibResults(); });
        const srt = mainEl.querySelector("[data-lib-sort]");
        if (srt) srt.addEventListener("change", () => { ui.libSort = srt.value; patchLibResults(); });
        mainEl.querySelectorAll("[data-open-item]").forEach((b) => b.addEventListener("click", () => openItem(b.dataset.openItem)));
        mainEl.querySelectorAll("[data-lib-page]").forEach((b) => b.addEventListener("click", () => {
          ui.libPage = Number(b.dataset.libPage);
          patchLibResults();
          window.scrollTo({ top: 0, behavior: "smooth" });
        }));
        return;
      }

      // Reader & Topic
      const back = mainEl.querySelector("[data-back]");
      if (back) back.addEventListener("click", () => {
        ui.view = ui.previousView || "today";
        updateHeaderStatus();
        renderMain(true);
        requestAnimationFrame(() => window.scrollTo({ top: ui.previousScroll || 0, behavior: "instant" }));
      });
      mainEl.querySelectorAll("[data-open-item],[data-r2-open-item]").forEach((b) => b.addEventListener("click", () => openItem(b.dataset.openItem || b.dataset.r2OpenItem)));
      mainEl.querySelectorAll("[data-open-topic]").forEach((b) => b.addEventListener("click", () => openTopic(b.dataset.openTopic)));
      mainEl.querySelectorAll("[data-lib-topic]").forEach((b) => b.addEventListener("click", () => {
        ui.libDomain = "all"; ui.libTopic = b.dataset.libTopic; ui.libMode = "list"; ui.libPage = 1; ui.view = "library";
        updateHeaderStatus();
        renderMain(true);
      }));

      if (ui.view === "reader") {
        const it = store.getItem(ui.activeItemId);
        if (it && it.status === "needs_fix") {
          R3.bindNeedsFixEvents(mainEl, ui, store, { afterAction: () => { updateHeaderStatus(); renderMain(false); } });
          return;
        }
      }

      const rRead = mainEl.querySelector("[data-reader-read]");
      if (rRead) rRead.addEventListener("click", () => { store.markTodayRead(rRead.dataset.readerRead); renderMain(false); });
      const rRest = mainEl.querySelector("[data-reader-restore]");
      if (rRest) rRest.addEventListener("click", () => { store.restoreToToday(rRest.dataset.readerRestore); renderMain(false); });

      mainEl.querySelectorAll("[data-scroll-to]").forEach((b) => b.addEventListener("click", () => {
        const el = document.getElementById(b.dataset.scrollTo);
        if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
      }));
      mainEl.querySelectorAll("[data-detail-mode]").forEach((b) => b.addEventListener("click", () => {
        ui.detailMode = b.dataset.detailMode;
        const it = store.getItem(ui.activeItemId);
        const sec = mainEl.querySelector("[data-r3b-summary]");
        if (sec && it) {
          sec.innerHTML = `${ui.detailMode !== "detailed" ? `<p class="r2-wiki-lead">${esc(it.briefSummary)}</p>` : ""}${ui.detailMode !== "brief" ? it.detailedSummary.split(/\n{2,}/).map((p) => `<p style="font-size:15px;line-height:1.7;color:#dbe2ed;margin:0 0 14px">${esc(p)}</p>`).join("") : ""}`;
        }
        mainEl.querySelectorAll("[data-detail-mode]").forEach((x) => x.classList.toggle("is-active", x.dataset.detailMode === ui.detailMode));
      }));
      mainEl.querySelectorAll("[data-toggle-claim]").forEach((b) => b.addEventListener("click", () => {
        ui.expandedClaimId = ui.expandedClaimId === b.dataset.toggleClaim ? null : b.dataset.toggleClaim;
        renderMain(false);
      }));
      mainEl.querySelectorAll("[data-jump-passage]").forEach((b) => b.addEventListener("click", () => {
        ui.spotlightPassageId = Number(b.dataset.jumpPassage);
        mainEl.querySelectorAll(".r2-passage-row").forEach((r) => r.classList.remove("is-spotlit"));
        const el = document.getElementById(`r3b-p-${ui.spotlightPassageId}`);
        if (el) {
          void el.offsetWidth;
          el.classList.add("is-spotlit");
          el.scrollIntoView({ behavior: "smooth", block: "center" });
        }
      }));
      const noteEl = mainEl.querySelector("[data-note]");
      if (noteEl) noteEl.addEventListener("input", () => store.savePrivateNote(noteEl.dataset.note, noteEl.value));
    }

    function patchLiveTick(detail) {
      updateHeaderStatus();
      const transitions = (detail && detail.transitions) || [];
      if (ui.view === "today") {
        if (transitions.length === 0) {
          for (const it of store.getState().items) {
            if (!["queued", "acquiring", "analyzing", "waiting_for_inference"].includes(it.status)) continue;
            const pct = Math.min(100, it.progress || 10);
            const pctEl = mainEl.querySelector(`[data-live-pct="${it.id}"]`);
            if (pctEl) pctEl.textContent = `${pct}%`;
            const barEl = mainEl.querySelector(`[data-live-bar="${it.id}"]`);
            if (barEl) barEl.style.width = `${pct}%`;
            const stEl = mainEl.querySelector(`[data-live-stage="${it.id}"]`);
            if (stEl) stEl.textContent = it.stageLabel;
          }
          return;
        }
        const active = document.activeElement;
        const editingInQueue = active && active.closest && active.closest("[data-r3-queue-zone]") && active.matches("input, textarea, select");
        if (!editingInQueue) patchQueueZone();
        if (transitions.some((t) => {
          const it = store.getItem(t.id);
          return it && it.inToday && t.to === "ready";
        })) patchTodayZone();
        return;
      }
      if (ui.view === "reader") {
        if (transitions.some((t) => t.id === ui.activeItemId)) renderMain(false);
        return;
      }
      if (ui.view === "engine") {
        if (transitions.length > 0) R3.patchEngineUsageZone(mainEl, store);
      }
    }

    function onKeyDown(e) {
      const t = e.target;
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "/") {
        e.preventDefault();
        const inp = headerEl.querySelector("[data-r3-cap-input]");
        if (inp) inp.focus();
      } else if (e.key === "Escape" && (ui.advOpen || ui.capSearchOpen || ui.capDupItemId)) {
        ui.advOpen = false;
        ui.capSearchOpen = false;
        ui.capDupItemId = null;
        R3.updateCaptureOverlay(headerEl, ui, store, captureCbs());
      } else if (ui.view === "today" && ui.todayTab === "active" && (e.key === "j" || e.key === "k")) {
        const list = store.getState().items.filter((i) => i.inToday && !i.dismissed && !i.readDone && i.status === "ready");
        if (!list.length) return;
        ui.cursorIdx = e.key === "j" ? Math.min(list.length - 1, ui.cursorIdx + 1) : Math.max(0, ui.cursorIdx - 1);
        mainEl.querySelectorAll("[data-today-row]").forEach((row) => {
          row.classList.toggle("is-cursor", Number(row.dataset.todayRow) === ui.cursorIdx);
        });
      } else if (ui.view === "today" && ui.todayTab === "active" && e.key === "Enter") {
        const list = store.getState().items.filter((i) => i.inToday && !i.dismissed && !i.readDone && i.status === "ready");
        if (list[ui.cursorIdx]) openItem(list[ui.cursorIdx].id);
      }
    }

    function onDocClick(e) {
      if (!ui.capSearchOpen && !ui.capDupItemId) return;
      const wrap = headerEl.querySelector("[data-r3-cap-wrap]");
      if (wrap && !wrap.contains(e.target)) {
        ui.capSearchOpen = false;
        ui.capDupItemId = null;
        R3.updateCaptureOverlay(headerEl, ui, store, captureCbs());
      }
    }

    const unsub = store.subscribe((kind, detail) => {
      if (kind === "tick") patchLiveTick(detail);
      else if (kind === "state" && detail && detail.reason === "restore") {
        if (ui.view === "today") patchTodayZone();
        else if (ui.view === "reader") renderMain(false);
      } else if (kind === "engine" || kind === "reset" || kind === "scale") {
        updateHeaderStatus();
        if (kind === "reset") {
          ui.view = "today"; ui.todayTab = "active"; ui.libPage = 1; ui.libDomain = "all"; ui.libTopic = "all";
          renderHeader();
        }
        renderMain(false);
      }
    });

    document.addEventListener("keydown", onKeyDown);
    document.addEventListener("click", onDocClick);
    renderHeader();
    renderMain(false);

    return {
      onReset: () => {
        ui.view = "today"; ui.todayTab = "active"; ui.libPage = 1; ui.libDomain = "all"; ui.libTopic = "all";
        renderHeader();
        renderMain(false);
      },
      destroy: () => {
        unsub();
        document.removeEventListener("keydown", onKeyDown);
        document.removeEventListener("click", onDocClick);
      },
    };
  };
})();
