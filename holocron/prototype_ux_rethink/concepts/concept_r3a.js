/* R3-A · WIKI PRISM — Round 3
 * Persistent shell with targeted in-place DOM patching (zero full-page glitch on ticks).
 * Natural 2-button Capture/Advanced bar, Today Mark Read + Archive, complete Needs Fix
 * recovery with original links, 3-column Wikipedia Reader, Folder-Tree Library (1,000 items),
 * upgraded Knowledge Map, and full Engine settings.
 */
(function () {
  "use strict";

  window.HolocronConcepts = window.HolocronConcepts || {};

  window.HolocronConcepts["R3-A"] = function mountWikiPrismR3(root, store) {
    const { escapeHtml: esc } = window.HolocronEngine;
    const R2 = window.HolocronR2;
    const R3 = window.HolocronR3;

    const ui = {
      view: "today", // today | reader | topic | library | map | engine
      trail: [],
      todayTab: "active", // active | archive
      archiveFilter: "all", // all | read | dismissed
      activeItemId: null,
      activeTopicId: null,
      spotlightPassageId: null,
      returnClaimId: null,
      // 2-button Capture / Advanced bar state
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
      libQuery: "",
      libDomain: "all",
      libTopic: "all",
      libStatus: "all",
      libCoverage: "all",
      libSort: "recent",
      libPage: 1,
      // Map
      mapNodeId: "kp-economics",
      mapEdgeFilter: "all",
    };

    const PAGE_SIZE = 25;

    // Build persistent shell ONCE
    root.innerHTML = `
      <div class="r3a-shell">
        <header class="r3a-top" data-r3-header></header>
        <main class="r3a-main" data-r3-main></main>
        <nav class="r3a-mob-nav" data-r3-mobnav aria-label="Mobile navigation"></nav>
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

    function updateHeaderStatus() {
      const c = store.getCounts();
      const p = store.getActiveProvider();
      const dot = headerEl.querySelector("[data-live-chip-dot]");
      if (dot) {
        dot.className = `r2-dot ${c.analyzing > 0 ? "working proto-dot-pulse" : !p.canRunAnalysis ? "gold" : "ok"}`;
      }
      const txt = headerEl.querySelector("[data-live-chip-text]");
      if (txt) txt.textContent = chipText();
      const libNav = headerEl.querySelector('[data-nav="library"]');
      if (libNav) libNav.textContent = `Library${c.total > 50 ? ` (${c.total})` : ""}`;
      headerEl.querySelectorAll("[data-nav]").forEach((btn) => {
        btn.classList.toggle("is-active", btn.dataset.nav === ui.view);
      });
      mobNavEl.querySelectorAll("[data-nav]").forEach((btn) => {
        btn.classList.toggle("is-active", btn.dataset.nav === ui.view);
      });
    }

    function renderHeader() {
      const c = store.getCounts();
      const p = store.getActiveProvider();
      headerEl.innerHTML = `
        <div class="r3a-top-row">
          <div class="r3a-brand-group">
            <button type="button" class="r3a-brand" data-nav="today">
              ${R2.holocronMark(c.analyzing > 0, "#5ad2f4")}
              <span>Holocron</span>
            </button>
            <nav class="r3a-nav" aria-label="Primary">
              <button type="button" class="${ui.view === "today" ? "is-active" : ""}" data-nav="today">Today</button>
              <button type="button" class="${ui.view === "library" ? "is-active" : ""}" data-nav="library">Library${c.total > 50 ? ` (${c.total})` : ""}</button>
              <button type="button" class="${ui.view === "map" ? "is-active" : ""}" data-nav="map">Map</button>
              <button type="button" class="${ui.view === "engine" ? "is-active" : ""}" data-nav="engine">Engine</button>
            </nav>
          </div>
          ${R3.renderCaptureBar(ui, store)}
          <button type="button" class="r3a-engine-chip" data-nav="engine">
            <span class="r2-dot ${c.analyzing > 0 ? "working proto-dot-pulse" : !p.canRunAnalysis ? "gold" : "ok"}" data-live-chip-dot></span>
            <span data-live-chip-text>${esc(chipText())}</span>
          </button>
        </div>
      `;

      mobNavEl.innerHTML = `
        <button type="button" class="${ui.view === "today" ? "is-active" : ""}" data-nav="today">Today</button>
        <button type="button" class="${ui.view === "library" ? "is-active" : ""}" data-nav="library">Library</button>
        <button type="button" class="${ui.view === "map" ? "is-active" : ""}" data-nav="map">Map</button>
        <button type="button" class="${ui.view === "engine" ? "is-active" : ""}" data-nav="engine">Engine</button>
      `;

      const bindNav = (container) => {
        container.querySelectorAll("[data-nav]").forEach((btn) => {
          btn.addEventListener("click", () => navigate(btn.dataset.nav));
        });
      };
      bindNav(headerEl);
      bindNav(mobNavEl);

      R3.bindCaptureEvents(headerEl, ui, store, {
        openItem,
        filterLibrary: (q) => {
          ui.libQuery = q;
          ui.libDomain = "all";
          ui.libTopic = "all";
          ui.libStatus = "all";
          ui.libPage = 1;
          navigate("library");
        },
        onCaptured: () => {
          updateHeaderStatus();
          if (ui.view === "today") patchQueueZone();
          else if (ui.view === "library") patchLibResults();
        },
      });
    }

    function rememberLocation() {
      const { view, activeItemId, activeTopicId, spotlightPassageId, returnClaimId } = ui;
      ui.trail.push({ view, activeItemId, activeTopicId, spotlightPassageId, returnClaimId, scroll: window.scrollY });
    }

    function navigate(dest) {
      ui.trail.length = 0;
      const changed = ui.view !== dest;
      ui.view = dest;
      ui.capSearchOpen = false;
      ui.capDupItemId = null;
      ui.advOpen = false;
      R3.updateCaptureOverlay(headerEl, ui, store, captureCbs());
      updateHeaderStatus();
      renderMain(changed);
      window.scrollTo({ top: 0, behavior: "instant" });
    }

    function captureCbs() {
      return {
        openItem,
        filterLibrary: (q) => {
          ui.libQuery = q;
          ui.libDomain = "all";
          ui.libTopic = "all";
          ui.libStatus = "all";
          ui.libPage = 1;
          navigate("library");
        },
        onCaptured: () => {
          updateHeaderStatus();
          if (ui.view === "today") patchQueueZone();
          else if (ui.view === "library") patchLibResults();
        },
      };
    }

    function openItem(id) {
      const it = store.getItem(id);
      if (!it) return;
      rememberLocation();
      ui.view = "reader";
      ui.activeItemId = id;
      ui.spotlightPassageId = null;
      ui.returnClaimId = null;
      ui.capSearchOpen = false;
      ui.advOpen = false;
      if (it.status === "ready") store.markRead(id, true);
      updateHeaderStatus();
      R3.updateCaptureOverlay(headerEl, ui, store, captureCbs());
      renderMain(true);
      window.scrollTo({ top: 0, behavior: "instant" });
    }

    function openTopic(kpId) {
      rememberLocation();
      ui.view = "topic";
      ui.activeTopicId = kpId;
      updateHeaderStatus();
      renderMain(true);
      window.scrollTo({ top: 0, behavior: "instant" });
    }

    /* --- TODAY ZONES --- */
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

      return `
        <div class="r3-today-head">
          <div>
            <p class="r2-eyebrow">Today’s Reading Selection · ${usedMin} / ${state.engine.readingBudgetMinutes} min</p>
            <h1 class="r2-h1">${ui.todayTab === "archive" ? "Today’s Archive" : "Read calmly, verify inline"}</h1>
          </div>
          <div class="r3-seg" role="tablist" aria-label="Today view">
            <button type="button" role="tab" aria-selected="${ui.todayTab === "active"}" class="${ui.todayTab === "active" ? "is-active" : ""}" data-today-tab="active">
              To Read<span class="r3-seg-count">${activeItems.length}</span>
            </button>
            <button type="button" role="tab" aria-selected="${ui.todayTab === "archive"}" class="${ui.todayTab === "archive" ? "is-active" : ""}" data-today-tab="archive">
              Archive<span class="r3-seg-count">${allArchived.length}</span>
            </button>
          </div>
        </div>

        ${ui.todayTab === "active" ? `
          <p class="r2-sub">Select any item for a full Wikipedia-style reading page. Mark finished items read or dismiss to archive them reversibly.</p>
          <div class="r3a-budget-bar">
            ${activeItems.map((i) => `<div class="r3a-budget-seg" style="flex:${i.readMinutes}"></div>`).join("")}
            ${usedMin < state.engine.readingBudgetMinutes ? `<div class="r3a-budget-seg is-empty" style="flex:${state.engine.readingBudgetMinutes - usedMin}"></div>` : ""}
          </div>
          ${activeItems.length ? activeItems.map((it) => `
            <article class="r3a-pick">
              <div class="r2-mono" style="color:var(--r2-accent)">${it.readMinutes}m<div style="font-size:10px;color:${it.coverage === "full" ? "var(--r2-ink-3)" : "var(--r2-gold)"}">${esc(it.coverage)}</div></div>
              <div>
                <div class="r2-mono r2-muted" style="margin-bottom:4px">${esc(it.domain)} · ${esc(it.publisher)} · ${it.rating.overall.toFixed(1)}/5</div>
                <button type="button" class="r3a-pick-title" data-open-item="${it.id}">${esc(it.title)}</button>
                <p style="font-size:13.5px;color:var(--r2-ink-2);margin:0 0 6px;line-height:1.54">${esc(it.briefSummary)}</p>
                <div style="font-size:11.5px;color:var(--r2-ink-3)">${esc(it.whySelected)}</div>
              </div>
              <div class="r3a-pick-actions">
                <button type="button" class="r2-btn primary sm" data-open-item="${it.id}">Read page</button>
                <button type="button" class="r2-btn r3-btn-read sm" data-mark-read="${it.id}">✓ Mark read</button>
                <button type="button" class="r2-btn ghost sm" data-dismiss="${it.id}">Dismiss</button>
              </div>
            </article>
          `).join("") : `
            <div class="r3-empty-box">
              All clear for today! ${allArchived.length ? `Review finished or dismissed items in <button type="button" class="r2-cite-link" data-today-tab="archive">Archive (${allArchived.length})</button>.` : "Capture a new URL above anytime."}
            </div>
          `}
        ` : `
          <p class="r2-sub">Items you marked read or dismissed today. Nothing is deleted — restore anything back to To Read with one click.</p>
          <div class="r3-archive-bar">
            <div style="display:flex;gap:6px;flex-wrap:wrap">
              <button type="button" class="r2-chip ${ui.archiveFilter === "all" ? "is-active" : ""}" data-arch-filter="all">All (${allArchived.length})</button>
              <button type="button" class="r2-chip ${ui.archiveFilter === "read" ? "is-active" : ""}" data-arch-filter="read">Read (${readCount})</button>
              <button type="button" class="r2-chip ${ui.archiveFilter === "dismissed" ? "is-active" : ""}" data-arch-filter="dismissed">Dismissed (${disCount})</button>
            </div>
          </div>
          ${filteredArchived.length ? filteredArchived.map((it) => `
            <article class="r3a-pick">
              <div class="r2-mono r2-muted">${it.readMinutes}m</div>
              <div>
                <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:5px">
                  <span class="r3-arch-badge ${it.readDone ? "is-read" : "is-dismissed"}">${it.readDone ? "✓ Read" : "Dismissed"}${it.archivedAt ? ` · ${esc(it.archivedAt)}` : ""}</span>
                  <span class="r2-mono r2-muted">${esc(it.domain)} · ${esc(it.publisher)}</span>
                </div>
                <button type="button" class="r3a-pick-title" style="font-size:16px" data-open-item="${it.id}">${esc(it.title)}</button>
                <p style="font-size:13px;color:var(--r2-ink-2);margin:0;line-height:1.5">${esc(it.briefSummary)}</p>
              </div>
              <div class="r3a-pick-actions">
                <button type="button" class="r2-btn sm" data-restore="${it.id}">Restore to Today</button>
                <button type="button" class="r2-btn ghost sm" data-open-item="${it.id}">Open</button>
              </div>
            </article>
          `).join("") : `
            <div class="r3-empty-box">No ${ui.archiveFilter === "all" ? "archived" : esc(ui.archiveFilter)} items yet. Mark an article read or dismiss one from To Read.</div>
          `}
        `}
      `;
    }

    function renderQueueZoneHtml() {
      const state = store.getState();
      const needsFix = state.items.filter((i) => i.status === "needs_fix");
      const working = state.items.filter((i) => ["queued", "acquiring", "analyzing", "waiting_for_inference"].includes(i.status));
      return `
        <p class="r2-eyebrow" style="color:var(--r2-gold)">Live Pulse &amp; Recovery</p>
        <h2 style="font-size:17px;margin:0 0 4px">Background queue</h2>
        <p class="r2-muted" style="font-size:12px;margin:0 0 12px">Progress updates smoothly in place without reloading.</p>

        ${working.map((it) => {
          const pct = Math.min(100, it.progress || 10);
          return `
            <div class="r3a-pulse-row" data-live-row="${it.id}">
              <div style="display:flex;justify-content:space-between;gap:8px;font-size:13px;font-weight:500">
                <span>${esc(it.title)}</span>
                <span class="r2-mono" style="color:var(--r2-accent)" data-live-pct="${it.id}">${pct}%</span>
              </div>
              <div class="r3a-progress-track"><div class="r3a-progress-fill" style="width:${pct}%" data-live-bar="${it.id}"></div></div>
              <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;font-size:11.5px;color:var(--r2-ink-3)">
                <span data-live-stage="${it.id}">${esc(it.stageLabel)}</span>
                ${it.status === "waiting_for_inference" ? `<button type="button" class="r2-btn primary sm" data-proc-now="${it.id}">Process now</button>` : ""}
              </div>
            </div>
          `;
        }).join("")}

        ${needsFix.map((it) => R3.renderNeedsFixPulseCard(it, ui)).join("")}

        ${!working.length && !needsFix.length ? `<div class="r3a-pulse-row" style="color:#34d399;font-size:12.5px">All clear — nothing blocked or queued.</div>` : ""}

        <div class="r3a-pulse-row">
          <div class="r2-mono r2-muted" style="margin-bottom:6px">EXPLORE KNOWLEDGE</div>
          <button type="button" class="r2-btn sm" style="width:100%" data-nav="map">Open Knowledge Map →</button>
        </div>
      `;
    }

    function bindTodayZone(zone) {
      zone.querySelectorAll("[data-today-tab]").forEach((btn) => {
        btn.addEventListener("click", () => {
          ui.todayTab = btn.dataset.todayTab;
          patchTodayZone();
        });
      });
      zone.querySelectorAll("[data-arch-filter]").forEach((btn) => {
        btn.addEventListener("click", () => {
          ui.archiveFilter = btn.dataset.archFilter;
          patchTodayZone();
        });
      });
      zone.querySelectorAll("[data-open-item]").forEach((btn) => {
        btn.addEventListener("click", () => openItem(btn.dataset.openItem));
      });
      zone.querySelectorAll("[data-mark-read]").forEach((btn) => {
        btn.addEventListener("click", () => {
          store.markTodayRead(btn.dataset.markRead);
          patchTodayZone();
        });
      });
      zone.querySelectorAll("[data-dismiss]").forEach((btn) => {
        btn.addEventListener("click", () => {
          store.dismissFromToday(btn.dataset.dismiss);
          patchTodayZone();
        });
      });
      zone.querySelectorAll("[data-restore]").forEach((btn) => {
        btn.addEventListener("click", () => {
          store.restoreToToday(btn.dataset.restore);
          patchTodayZone();
        });
      });
    }

    function bindQueueZone(zone) {
      zone.querySelectorAll("[data-open-item]").forEach((btn) => {
        btn.addEventListener("click", () => openItem(btn.dataset.openItem));
      });
      zone.querySelectorAll("[data-proc-now]").forEach((btn) => {
        btn.addEventListener("click", () => {
          store.processNow(btn.dataset.procNow);
          patchQueueZone();
        });
      });
      zone.querySelectorAll("[data-nav]").forEach((btn) => {
        btn.addEventListener("click", () => navigate(btn.dataset.nav));
      });
      R3.bindNeedsFixEvents(zone, ui, store, {
        afterAction: () => {
          patchQueueZone();
          updateHeaderStatus();
        },
      });
    }

    function patchTodayZone() {
      const zone = mainEl.querySelector("[data-r3-today-zone]");
      if (!zone) return;
      zone.innerHTML = renderTodayZoneHtml();
      bindTodayZone(zone);
    }

    function patchQueueZone() {
      const zone = mainEl.querySelector("[data-r3-queue-zone]");
      if (!zone) return;
      zone.innerHTML = renderQueueZoneHtml();
      bindQueueZone(zone);
    }

    function renderTodayHtml() {
      return `
        <div class="r3a-home-grid">
          <section class="r3a-panel" data-r3-today-zone>${renderTodayZoneHtml()}</section>
          <aside class="r3a-panel" data-r3-queue-zone>${renderQueueZoneHtml()}</aside>
        </div>
      `;
    }

    /* --- READER / RECOVERY --- */
    function renderReaderHtml() {
      const it = store.getItem(ui.activeItemId);
      if (!it) return `<p>Source not found.</p>`;
      if (it.status === "needs_fix") {
        return R3.renderNeedsFixWorkbench(it, ui);
      }
      if (it.status !== "ready") {
        return `
          <div class="r3a-panel" style="max-width:760px;margin:0 auto">
            <button type="button" class="r2-btn ghost sm" data-back>← Back</button>
            <h1 class="r2-wiki-title">${esc(it.title)}</h1>
            <p class="r2-sub">${esc(it.stageLabel)}</p>
            <div class="r3a-progress-track" style="margin:14px 0"><div class="r3a-progress-fill" style="width:${Math.min(100, it.progress || 10)}%"></div></div>
            ${it.url ? `<a class="r2-btn sm" href="${esc(it.url)}" target="_blank" rel="noopener noreferrer">Open original ↗</a>` : ""}
            ${it.status === "waiting_for_inference" ? `<button type="button" class="r2-btn primary sm" style="margin-left:6px" data-proc-now="${it.id}">Process now</button>` : ""}
          </div>
        `;
      }

      const jumpLinks = [
        ["sec-overview", "Overview"],
        ["sec-takeaways", "Takeaways"],
        ["sec-detailed", "Detailed Explanation"],
        ["sec-claims", "Claims & Citations"],
        ["sec-original", `Original Source (${it.passages.length})`],
        ["sec-related", "See Also"],
        ["sec-note", "Personal Note"],
      ];

      return `
        <div class="r3a-wiki-bar">
          <button type="button" class="r2-btn ghost sm" data-back>← Back to ${esc(ui.trail.at(-1)?.view || "today")}</button>
          <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
            <span class="r2-mono r2-muted">Coverage: <strong style="color:${it.coverage === "full" ? "#34d399" : "var(--r2-gold)"}">${esc(it.coverage)}</strong></span>
            ${it.inToday ? (it.readDone
              ? `<button type="button" class="r2-btn sm" data-reader-restore="${it.id}">✓ Read · Restore</button>`
              : `<button type="button" class="r2-btn r3-btn-read sm" data-reader-read="${it.id}">✓ Mark read</button>`) : ""}
            ${it.url ? `<a class="r2-btn sm" href="${esc(it.url)}" target="_blank" rel="noopener noreferrer">Open original ↗</a>` : ""}
          </div>
        </div>

        <details class="r3a-mob-details r3a-panel">
          <summary style="cursor:pointer;font-size:12.5px;font-weight:550">Contents &amp; Article Details</summary>
          <div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:10px">
            ${jumpLinks.map(([id, lbl]) => `<button type="button" class="r2-chip" data-scroll-to="${id}">${esc(lbl)}</button>`).join("")}
          </div>
        </details>

        <div class="r3a-wiki-grid">
          <nav class="r3a-toc" aria-label="Contents">
            <div class="r3a-toc-title">Contents</div>
            ${jumpLinks.map(([id, lbl]) => `<button type="button" data-scroll-to="${id}">${esc(lbl)}</button>`).join("")}
          </nav>

          <article class="r2-wiki-doc">
            <p class="r2-eyebrow">${esc(it.domain)} · ${esc(it.provenance === "owner-supplied" || it.provenance === "owner-supplied-post" ? "Owner-supplied text" : "Source Item")}</p>
            <h1 class="r2-wiki-title">${esc(it.title)}</h1>

            ${it.coverageNote ? `<div class="r2-dis-box"><strong>Coverage boundary (${esc(it.coverage)})</strong><p style="margin:4px 0 0;font-size:13px">${esc(it.coverageNote)}</p></div>` : ""}

            ${it.discoveryContext && it.discoveryContext.commentary ? `
              <div style="border-left:2px solid var(--r2-accent);padding:10px 14px;background:rgba(90,210,244,0.08);margin:0 0 18px;font-size:13px">
                <div class="r2-mono" style="color:var(--r2-accent);font-size:10px">DISCOVERY CONTEXT · ${esc(it.discoveryContext.author)} (${esc(it.discoveryContext.platform)})</div>
                <p style="margin:5px 0 2px">“${esc(it.discoveryContext.commentary)}”</p>
                <div class="r2-muted" style="font-size:11.5px">${esc(it.discoveryContext.attributionNote)}</div>
              </div>
            ` : ""}

            <section id="sec-overview"><p class="r2-wiki-lead">${esc(it.briefSummary)}</p></section>

            <section id="sec-takeaways">
              <h2 class="r2-wiki-h2">Takeaways</h2>
              <ul style="padding-left:18px;margin:0">
                ${it.takeaways.map((t) => `
                  <li style="margin:9px 0;line-height:1.58">
                    <span class="r2-mono" style="font-size:10px;text-transform:uppercase;color:${t.kind === "claim" ? "#34d399" : t.kind === "application" ? "var(--r2-gold)" : "var(--r2-accent)"};margin-right:6px">[${esc(t.kind)}]</span>
                    ${esc(t.text)}
                  </li>
                `).join("")}
              </ul>
            </section>

            <section id="sec-detailed">
              <h2 class="r2-wiki-h2">Detailed Explanation</h2>
              ${it.detailedSummary.split(/\n{2,}/).map((p) => `<p style="font-size:15px;line-height:1.72;color:#dbe2ef;margin:0 0 14px">${esc(p)}</p>`).join("")}
            </section>

            <section id="sec-claims">
              <h2 class="r2-wiki-h2">Claims &amp; Citations</h2>
              <ol style="padding-left:20px;margin:0">
                ${it.claims.map((c) => `
                  <li id="claim-${c.id}" style="margin:10px 0;line-height:1.58">
                    ${esc(c.text)}
                    <button type="button" class="r2-cite-sup" data-cite-jump="${c.passageId}" data-from-claim="claim-${c.id}">[${c.passageId}]</button>
                  </li>
                `).join("")}
              </ol>
            </section>

            <section id="sec-original">
              <h2 class="r2-wiki-h2">Original Source (${it.passages.length} passages)</h2>
              <div data-r3-return-slot>${ui.returnClaimId ? `<button type="button" class="r2-chip is-gold" style="margin-bottom:12px" data-scroll-to="${ui.returnClaimId}">↩ Return to claim</button>` : ""}</div>
              ${it.passages.map((p) => `
                <div class="r2-passage-row ${ui.spotlightPassageId === p.id ? "is-spotlit" : ""}" id="r3a-p-${p.id}">
                  <span class="r2-mono r2-muted">#${p.id}</span>
                  <span>${esc(p.text)}</span>
                </div>
              `).join("")}
            </section>

            <section id="sec-related">
              <h2 class="r2-wiki-h2">See Also</h2>
              <div style="display:flex;gap:8px;flex-wrap:wrap">
                ${it.topics.map((t) => {
                  const kp = store.getTopicPage(t);
                  return kp
                    ? `<button type="button" class="r2-btn sm" data-open-topic="${kp.id}">⟠ Topic: ${esc(t)}</button>`
                    : `<button type="button" class="r2-btn sm" data-filter-lib-topic="${esc(t)}">Folder: ${esc(t)}</button>`;
                }).join("")}
              </div>
            </section>

            <section id="sec-note">
              <h2 class="r2-wiki-h2">Personal Note (Local Only)</h2>
              <textarea class="r2-textarea" rows="4" data-note="${it.id}" placeholder="Your own note — stored locally and never sent for analysis…">${esc(it.privateNote || "")}</textarea>
            </section>
          </article>

          <aside class="r3a-infobox" aria-label="Article infobox">
            <h3>Source Infobox</h3>
            <div class="r3a-info-row"><span>Publisher</span><span>${esc(it.publisher)}</span></div>
            <div class="r3a-info-row"><span>Authors</span><span>${esc(it.authors)}</span></div>
            <div class="r3a-info-row"><span>Published</span><span class="r2-mono">${esc(it.publishedAt || "—")}</span></div>
            <div class="r3a-info-row"><span>Read time</span><span class="r2-mono">${it.readMinutes} min</span></div>
            <div class="r3a-info-row"><span>Coverage</span><span class="r2-mono" style="color:${it.coverage === "full" ? "#34d399" : "var(--r2-gold)"}">${esc(it.coverage)}</span></div>
            <div class="r3a-info-row"><span>Rating</span><span class="r2-mono" data-r3-rating-overall>${it.rating.overall.toFixed(1)} / 5</span></div>
            <div style="margin-top:12px;padding-top:10px;border-top:1px solid var(--r2-line)">
              <div class="r2-mono r2-muted" style="font-size:10px;margin-bottom:6px">ADJUST RATING</div>
              ${["quality", "novelty", "alignment", "usefulness"].map((d) => `
                <div style="display:grid;grid-template-columns:72px 1fr 24px;gap:6px;align-items:center;font-size:11.5px;margin:4px 0">
                  <span style="text-transform:capitalize;color:var(--r2-ink-2)">${d}</span>
                  <input type="range" min="1" max="5" step="0.1" value="${it.rating[d]}" data-rating="${it.id}:${d}" style="accent-color:var(--r2-accent)" />
                  <span class="r2-mono" data-r3-rating-dim="${d}">${it.rating[d].toFixed(1)}</span>
                </div>
              `).join("")}
            </div>
          </aside>
        </div>
      `;
    }

    /* --- LIBRARY (targeted results patching!) --- */
    function renderLibResultsHtml() {
      const matched = store.searchLibrary(ui.libQuery, {
        domain: ui.libDomain,
        topic: ui.libTopic,
        status: ui.libStatus,
        coverage: ui.libCoverage,
        sort: ui.libSort,
      });
      const totalPages = Math.max(1, Math.ceil(matched.length / PAGE_SIZE));
      if (ui.libPage > totalPages) ui.libPage = totalPages;
      const start = (ui.libPage - 1) * PAGE_SIZE;
      const pageItems = matched.slice(start, start + PAGE_SIZE);

      return `
        <div class="r2-table-scroll">
          <table class="r2-table">
            <thead><tr><th>Title</th><th>Topic</th><th>Coverage / Status</th><th>Time</th><th>Rating</th></tr></thead>
            <tbody>
              ${pageItems.map((it) => `
                <tr>
                  <td>
                    <button type="button" class="r2-cite-link" style="color:var(--r2-ink);text-decoration:none;font-weight:500" data-open-item="${it.id}">${esc(it.title)}</button>
                    <div class="r2-muted" style="font-size:11px">
                      ${esc(it.publisher)} · ${esc(it.publishedAt || "pending")}
                      ${it.status === "needs_fix" && it.url ? ` · <a class="r2-cite-link" style="font-size:11px" href="${esc(it.url)}" target="_blank" rel="noopener noreferrer">Open original ↗</a>` : ""}
                    </div>
                  </td>
                  <td style="font-size:12px;color:var(--r2-ink-2)">${esc(it.topics[0] || it.domain)}</td>
                  <td class="r2-mono" style="color:${it.status === "needs_fix" ? "var(--r2-gold)" : it.coverage === "full" ? "#34d399" : "var(--r2-gold)"}">${esc(it.coverage === "none" ? R3.statusLabel(it.status) : it.coverage)}</td>
                  <td class="r2-mono r2-muted">${it.readMinutes}m</td>
                  <td class="r2-mono">${it.rating ? it.rating.overall.toFixed(1) : "—"}</td>
                </tr>
              `).join("") || `<tr><td colspan="5" class="r2-muted" style="padding:18px 0">No sources match your current filter.</td></tr>`}
            </tbody>
          </table>
        </div>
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
      const countEl = mainEl.querySelector("[data-r3-lib-count]");
      if (countEl) {
        const matched = store.searchLibrary(ui.libQuery, {
          domain: ui.libDomain,
          topic: ui.libTopic,
          status: ui.libStatus,
          coverage: ui.libCoverage,
          sort: ui.libSort,
        });
        countEl.textContent = `${matched.length.toLocaleString()} matches`;
      }
      zone.querySelectorAll("[data-open-item]").forEach((btn) => btn.addEventListener("click", () => openItem(btn.dataset.openItem)));
      zone.querySelectorAll("[data-lib-page]").forEach((btn) => btn.addEventListener("click", () => {
        ui.libPage = Number(btn.dataset.libPage);
        patchLibResults();
        window.scrollTo({ top: 0, behavior: "smooth" });
      }));
    }

    function renderLibraryHtml() {
      const c = store.getCounts();
      const tree = R2.buildFolderTree(store);
      const scaleOn = store.getScaleMode();
      const matched = store.searchLibrary(ui.libQuery, {
        domain: ui.libDomain,
        topic: ui.libTopic,
        status: ui.libStatus,
        coverage: ui.libCoverage,
        sort: ui.libSort,
      });

      return `
        <div style="display:flex;justify-content:space-between;align-items:flex-end;gap:14px;flex-wrap:wrap;margin-bottom:18px">
          <div>
            <p class="r2-eyebrow">Scalable Folder Library</p>
            <h1 class="r2-h1">Source Library (${c.total.toLocaleString()})</h1>
            <p class="r2-sub">Navigate by Domain → Topic folders, paginate cleanly, or jump straight to the Knowledge Map to see how clusters connect.</p>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap">
            <button type="button" class="r2-btn sm ${scaleOn ? "gold" : ""}" data-toggle-scale>
              ${scaleOn ? "✓ 1,000-item scale active" : "Preview 1,000-item scale"}
            </button>
            <button type="button" class="r2-btn sm" data-nav="map">View in Map →</button>
          </div>
        </div>

        <div class="r3a-lib-grid">
          <aside class="r3a-tree" aria-label="Folder tree">
            <button type="button" class="r3a-tree-btn ${ui.libDomain === "all" && ui.libTopic === "all" && ui.libStatus === "all" ? "is-active" : ""}" data-folder="all:all:all">
              <span>All Sources</span><span class="r2-mono r2-muted">${c.total.toLocaleString()}</span>
            </button>
            <button type="button" class="r3a-tree-btn ${ui.libStatus === "needs_fix" ? "is-active" : ""}" data-folder="all:all:needs_fix">
              <span style="color:var(--r2-gold)">Needs Fix</span><span class="r2-mono">${c.needsFix}</span>
            </button>
            <button type="button" class="r3a-tree-btn ${ui.libStatus === "working" ? "is-active" : ""}" data-folder="all:all:working">
              <span style="color:var(--r2-accent)">Working</span><span class="r2-mono">${c.working}</span>
            </button>
            ${tree.map((dom) => `
              <div class="r3a-tree-group">
                <button type="button" class="r3a-tree-btn ${ui.libDomain === dom.name && ui.libTopic === "all" ? "is-active" : ""}" data-folder="${esc(dom.name)}:all:all">
                  <strong>${esc(dom.name)}</strong><span class="r2-mono r2-muted">${dom.count}</span>
                </button>
                ${dom.topics.map((t) => `
                  <button type="button" class="r3a-tree-btn is-sub ${ui.libTopic === t.name ? "is-active" : ""}" data-folder="all:${esc(t.name)}:all">
                    <span>${esc(t.name)}</span><span class="r2-mono r2-muted">${t.count}</span>
                  </button>
                `).join("")}
              </div>
            `).join("")}
          </aside>

          <section class="r3a-panel">
            <div class="r3a-lib-toolbar">
              <input class="r2-input" style="max-width:300px" type="search" data-lib-query value="${esc(ui.libQuery)}" placeholder="Search titles, authors, topics…" />
              <select class="r2-select" style="width:auto" data-lib-cov>
                <option value="all" ${ui.libCoverage === "all" ? "selected" : ""}>Any coverage</option>
                <option value="full" ${ui.libCoverage === "full" ? "selected" : ""}>Full</option>
                <option value="truncated" ${ui.libCoverage === "truncated" ? "selected" : ""}>Truncated</option>
                <option value="abstract-only" ${ui.libCoverage === "abstract-only" ? "selected" : ""}>Abstract only</option>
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
          </section>
        </div>
      `;
    }

    /* --- MAP --- */
    function patchMapZone() {
      const zone = mainEl.querySelector("[data-r3-map-zone]");
      if (!zone) return;
      zone.innerHTML = R3.renderUpgradedMap(store, ui.mapNodeId, ui.mapEdgeFilter);
      R3.bindUpgradedMapEvents(zone, ui, store, {
        patchMap: patchMapZone,
        openItem,
        openTopic,
        filterTopic: (topic) => {
          ui.libDomain = "all";
          ui.libTopic = topic;
          ui.libStatus = "all";
          ui.libPage = 1;
          navigate("library");
        },
      });
    }

    function renderMain(animateView) {
      let body = "";
      if (ui.view === "today") body = renderTodayHtml();
      else if (ui.view === "reader") body = renderReaderHtml();
      else if (ui.view === "topic") {
        const kp = store.getKnowledgePage(ui.activeTopicId);
        body = kp ? `
          <div class="r3a-wiki-bar">
            <button type="button" class="r2-btn ghost sm" data-back>← Back</button>
            <button type="button" class="r2-btn sm" data-filter-lib-topic="${esc(kp.topic)}">Open Folder in Library →</button>
          </div>
          <div class="r3a-panel">${R2.renderWikipediaTopicPage(kp, store)}</div>
        ` : `<p>Topic not found.</p>`;
      } else if (ui.view === "library") {
        body = renderLibraryHtml();
      } else if (ui.view === "map") {
        body = `
          <div style="display:flex;justify-content:space-between;align-items:flex-end;margin-bottom:18px;flex-wrap:wrap;gap:12px">
            <div>
              <p class="r2-eyebrow">Knowledge Constellation</p>
              <h1 class="r2-h1">Topic &amp; Relationship Map</h1>
              <p class="r2-sub">Click any topic or source to spotlight connected evidence across domains and dim unrelated nodes.</p>
            </div>
            <button type="button" class="r2-btn sm ${store.getScaleMode() ? "gold" : ""}" data-toggle-scale>${store.getScaleMode() ? "✓ 1,000-item scale active" : "Preview 1,000-item scale"}</button>
          </div>
          <div data-r3-map-zone>${R3.renderUpgradedMap(store, ui.mapNodeId, ui.mapEdgeFilter)}</div>
        `;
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
        const tz = mainEl.querySelector("[data-r3-today-zone]");
        const qz = mainEl.querySelector("[data-r3-queue-zone]");
        if (tz) bindTodayZone(tz);
        if (qz) bindQueueZone(qz);
        return;
      }

      if (ui.view === "engine") {
        R3.bindFullEngineEvents(mainEl, store, () => {
          updateHeaderStatus();
          renderMain(false);
        });
        return;
      }

      if (ui.view === "map") {
        const st = mainEl.querySelector("[data-toggle-scale]");
        if (st) st.addEventListener("click", () => {
          store.setScaleMode(!store.getScaleMode());
          renderMain(false);
        });
        patchMapZone();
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
        mainEl.querySelectorAll("[data-nav]").forEach((btn) => btn.addEventListener("click", () => navigate(btn.dataset.nav)));
        mainEl.querySelectorAll("[data-folder]").forEach((btn) => btn.addEventListener("click", () => {
          const [d, t, s] = btn.dataset.folder.split(":");
          ui.libDomain = d; ui.libTopic = t; ui.libStatus = s; ui.libPage = 1;
          mainEl.querySelectorAll("[data-folder]").forEach((b) => b.classList.toggle("is-active", b === btn));
          patchLibResults();
        }));
        const qInp = mainEl.querySelector("[data-lib-query]");
        if (qInp) qInp.addEventListener("input", () => {
          ui.libQuery = qInp.value;
          ui.libPage = 1;
          patchLibResults();
        });
        const covSel = mainEl.querySelector("[data-lib-cov]");
        if (covSel) covSel.addEventListener("change", () => { ui.libCoverage = covSel.value; ui.libPage = 1; patchLibResults(); });
        const sortSel = mainEl.querySelector("[data-lib-sort]");
        if (sortSel) sortSel.addEventListener("change", () => { ui.libSort = sortSel.value; ui.libPage = 1; patchLibResults(); });
        mainEl.querySelectorAll("[data-open-item]").forEach((btn) => btn.addEventListener("click", () => openItem(btn.dataset.openItem)));
        mainEl.querySelectorAll("[data-lib-page]").forEach((btn) => btn.addEventListener("click", () => {
          ui.libPage = Number(btn.dataset.libPage);
          patchLibResults();
          window.scrollTo({ top: 0, behavior: "smooth" });
        }));
        return;
      }

      // Reader & Topic
      const back = mainEl.querySelector("[data-back]");
      if (back) back.addEventListener("click", () => {
        const { scroll, ...location } = ui.trail.pop() || { view: "today", scroll: 0 };
        Object.assign(ui, location);
        updateHeaderStatus();
        renderMain(true);
        requestAnimationFrame(() => window.scrollTo({ top: scroll, behavior: "instant" }));
      });
      mainEl.querySelectorAll("[data-open-item],[data-r2-open-item]").forEach((btn) => {
        btn.addEventListener("click", () => openItem(btn.dataset.openItem || btn.dataset.r2OpenItem));
      });
      mainEl.querySelectorAll("[data-open-topic]").forEach((btn) => btn.addEventListener("click", () => openTopic(btn.dataset.openTopic)));
      mainEl.querySelectorAll("[data-filter-lib-topic]").forEach((btn) => btn.addEventListener("click", () => {
        ui.libDomain = "all"; ui.libTopic = btn.dataset.filterLibTopic; ui.libStatus = "all"; ui.libPage = 1;
        navigate("library");
      }));
      mainEl.querySelectorAll("[data-proc-now]").forEach((btn) => btn.addEventListener("click", () => {
        store.processNow(btn.dataset.procNow);
        renderMain(false);
      }));

      // Needs Fix workbench bindings inside Reader
      if (ui.view === "reader") {
        const it = store.getItem(ui.activeItemId);
        if (it && it.status === "needs_fix") {
          R3.bindNeedsFixEvents(mainEl, ui, store, {
            afterAction: () => {
              updateHeaderStatus();
              renderMain(false);
            },
          });
          return;
        }
      }

      const rRead = mainEl.querySelector("[data-reader-read]");
      if (rRead) rRead.addEventListener("click", () => {
        store.markTodayRead(rRead.dataset.readerRead);
        renderMain(false);
      });
      const rRest = mainEl.querySelector("[data-reader-restore]");
      if (rRest) rRest.addEventListener("click", () => {
        store.restoreToToday(rRest.dataset.readerRestore);
        renderMain(false);
      });

      mainEl.querySelectorAll("[data-scroll-to]").forEach((btn) => btn.addEventListener("click", () => {
        const el = document.getElementById(btn.dataset.scrollTo);
        if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
      }));
      mainEl.querySelectorAll("[data-cite-jump]").forEach((btn) => btn.addEventListener("click", () => {
        ui.spotlightPassageId = Number(btn.dataset.citeJump);
        ui.returnClaimId = btn.dataset.fromClaim;
        mainEl.querySelectorAll(".r2-passage-row").forEach((r) => r.classList.remove("is-spotlit"));
        const slot = mainEl.querySelector("[data-r3-return-slot]");
        if (slot) {
          slot.innerHTML = `<button type="button" class="r2-chip is-gold" style="margin-bottom:12px" data-scroll-to="${ui.returnClaimId}">↩ Return to claim</button>`;
          slot.querySelector("[data-scroll-to]").addEventListener("click", () => {
            const cEl = document.getElementById(ui.returnClaimId);
            if (cEl) cEl.scrollIntoView({ behavior: "smooth", block: "center" });
          });
        }
        const target = document.getElementById(`r3a-p-${ui.spotlightPassageId}`);
        if (target) {
          void target.offsetWidth;
          target.classList.add("is-spotlit");
          target.scrollIntoView({ behavior: "smooth", block: "center" });
        }
      }));
      mainEl.querySelectorAll("[data-rating]").forEach((inp) => inp.addEventListener("input", () => {
        const [id, dim] = inp.dataset.rating.split(":");
        store.updateRating(id, dim, inp.value);
        const it = store.getItem(id);
        if (it && it.rating) {
          const ov = mainEl.querySelector("[data-r3-rating-overall]");
          if (ov) ov.textContent = `${it.rating.overall.toFixed(1)} / 5`;
          const dv = mainEl.querySelector(`[data-r3-rating-dim="${dim}"]`);
          if (dv) dv.textContent = it.rating[dim].toFixed(1);
        }
      }));
      const noteEl = mainEl.querySelector("[data-note]");
      if (noteEl) noteEl.addEventListener("input", () => store.savePrivateNote(noteEl.dataset.note, noteEl.value));
    }

    /* --- ZERO-GLITCH LIVE TICK HANDLER --- */
    function patchLiveTick(detail) {
      updateHeaderStatus();
      const transitions = (detail && detail.transitions) || [];

      if (ui.view === "today") {
        if (transitions.length === 0) {
          // Pure progress tick: mutate ONLY progress bars/labels in place!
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
        // Status transition: patch queue zone cleanly (skip if user is typing in an inline unblock box)
        const active = document.activeElement;
        const editingInQueue = active && active.closest && active.closest("[data-r3-queue-zone]") && active.matches("input, textarea, select");
        if (!editingInQueue) patchQueueZone();
        if (transitions.some((t) => {
          const it = store.getItem(t.id);
          return it && it.inToday && t.to === "ready";
        })) {
          patchTodayZone();
        }
        return;
      }

      if (ui.view === "reader") {
        if (transitions.some((t) => t.id === ui.activeItemId)) renderMain(false);
        return;
      }

      if (ui.view === "engine") {
        if (transitions.length > 0) R3.patchEngineUsageZone(mainEl, store);
        return;
      }
      if (!transitions.length) return;
      if (ui.view === "library") {
        const counts = store.getCounts();
        mainEl.querySelector('[data-folder="all:all:working"] .r2-mono').textContent = counts.working;
        mainEl.querySelector('[data-folder="all:all:needs_fix"] .r2-mono').textContent = counts.needsFix;
        patchLibResults();
      } else if (ui.view === "map") {
        patchMapZone();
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
      if (kind === "tick") {
        patchLiveTick(detail);
      } else if (kind === "state" && detail && detail.reason === "restore") {
        if (ui.view === "today") patchTodayZone();
        else if (ui.view === "reader") renderMain(false);
      } else if (kind === "engine" || kind === "reset" || kind === "scale") {
        updateHeaderStatus();
        if (kind === "reset") {
          ui.trail.length = 0;
          ui.view = "today";
          ui.todayTab = "active";
          ui.libPage = 1;
          ui.libDomain = "all";
          ui.libTopic = "all";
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
        ui.view = "today";
        ui.todayTab = "active";
        ui.libPage = 1;
        ui.libDomain = "all";
        ui.libTopic = "all";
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
