/* R2-B · CLEAN DESK
 * Crisp B precision with zero sidebar, single-column Wikipedia Reader with sticky
 * jump bar + inline expandable [1] quote callouts, and smart Cluster Ribbon Library
 * with Group-By and inline List | Map switching.
 */
(function () {
  "use strict";

  window.HolocronConcepts = window.HolocronConcepts || {};

  window.HolocronConcepts["R2-B"] = function mountCleanDesk(root, store) {
    const { escapeHtml: esc, formatBytes } = window.HolocronEngine;
    const R2 = window.HolocronR2;

    let ui = {
      view: "today", // today | reader | topic | library | engine
      previousView: "today",
      previousScroll: 0,
      cursorIdx: 0,
      activeItemId: null,
      activeTopicId: null,
      expandedClaimId: null,
      spotlightPassageId: null,
      detailMode: "both", // brief | detailed | both
      omniOpen: false,
      omniRaw: "",
      omniNote: "",
      omniScope: "both",
      omniDestUrl: "",
      omniTitle: "",
      omniAttribution: "",
      omniCoverage: "excerpt",
      unblockDrafts: {},
      libMode: "list", // list | map
      libQuery: "",
      libDomain: "all",
      libTopic: "all",
      libGroupBy: "topic", // flat | topic | domain | status
      libSort: "recent",
      libPage: 1,
      mapNodeId: "kp-economics",
      mapEdgeFilter: "all",
    };

    const PAGE_SIZE = 30;

    function openItem(id) {
      const it = store.getItem(id);
      if (!it) return;
      if (ui.view !== "reader") { ui.previousView = ui.view; ui.previousScroll = window.scrollY; }
      ui.view = "reader";
      ui.activeItemId = id;
      ui.expandedClaimId = null;
      ui.spotlightPassageId = null;
      if (it.status === "ready") store.markRead(id, true);
      render();
      window.scrollTo({ top: 0, behavior: "instant" });
    }

    function openTopic(kpId) {
      if (ui.view !== "topic") { ui.previousView = ui.view; ui.previousScroll = window.scrollY; }
      ui.view = "topic";
      ui.activeTopicId = kpId;
      render();
      window.scrollTo({ top: 0, behavior: "instant" });
    }

    function renderTop() {
      const c = store.getCounts();
      const p = store.getActiveProvider();
      return `
        <header class="r2b-top">
          <div class="r2b-top-row">
            <div class="r2b-brand-group">
              <button type="button" class="r2b-brand" data-nav="today">
                ${R2.holocronMark(c.analyzing > 0, "#4cc9f0")}
                <span>Holocron</span>
              </button>
              <nav class="r2b-nav" aria-label="Primary">
                <button type="button" class="${ui.view === "today" ? "is-active" : ""}" data-nav="today">Today</button>
                <button type="button" class="${ui.view === "library" && ui.libMode === "list" ? "is-active" : ""}" data-nav="library">Library${c.total > 50 ? ` (${c.total})` : ""}</button>
                <button type="button" class="${ui.view === "library" && ui.libMode === "map" ? "is-active" : ""}" data-nav="map">Map</button>
                <button type="button" class="${ui.view === "engine" ? "is-active" : ""}" data-nav="engine">Engine</button>
              </nav>
            </div>
            <div class="r2-omni-wrap">
              <div class="r2-omni-bar">
                <span class="r2-mono" style="color:var(--r2-accent)">+</span>
                <input class="r2-omni-input" type="text" data-r2-omni-trigger value="${esc(ui.omniRaw.includes("\n") ? "Batch / Post staged…" : ui.omniRaw)}" placeholder="Search ${c.total.toLocaleString()} items or paste URL / batch / post… (/)" />
                <button type="button" class="r2-btn ghost sm" data-r2-omni-open>Capture</button>
              </div>
              ${R2.renderOmniDropdown(ui, store)}
            </div>
            <button type="button" class="r2b-engine-btn" data-nav="engine">
              <span class="r2-dot ${c.analyzing > 0 ? "working proto-dot-pulse" : !p.canRunAnalysis ? "gold" : "ok"}"></span>
              <span data-r2b-chip>${c.analyzing > 0 ? `Analyzing ${c.analyzing}` : `${esc(p.shortLabel)} · ${esc(p.activeModel)}`}</span>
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
        <div style="display:flex;justify-content:space-between;align-items:flex-end;margin-bottom:18px;flex-wrap:wrap;gap:12px">
          <div>
            <p class="r2-eyebrow">Today · ${usedMin} / ${state.engine.readingBudgetMinutes} min</p>
            <h1 class="r2-h1">Reading Selection</h1>
            <p class="r2-sub">Keyboard triage: <strong>J / K</strong> move cursor, <strong>Enter</strong> opens the clean single-column Wikipedia reader.</p>
          </div>
          <button type="button" class="r2-btn sm" data-nav="library">Browse Library (${store.getCounts().total.toLocaleString()}) →</button>
        </div>

        ${needsFix.length ? `
          <section class="r2b-attention" aria-label="Needs attention">
            ${needsFix.map((it) => `
              <div class="r2b-att-row">
                <div style="min-width:0;flex:1">
                  <span class="r2-mono" style="color:var(--r2-gold);margin-right:8px">NEEDS FIX</span>
                  <strong>${esc(it.title)}</strong>
                  <span class="r2-muted" style="font-size:12px;margin-left:8px">${esc(it.blockerHeadline)}</span>
                </div>
                <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
                  ${it.blockerKind === "oversize_html" ? `
                    <button type="button" class="r2-btn gold sm" data-retry-oversize="${it.id}">Retry 4 MB (once)</button>
                  ` : `
                    <input class="r2-input" style="width:220px;padding:4px 8px" data-unblock-inp="${it.id}" value="${esc(ui.unblockDrafts[it.id] || "")}" placeholder="Direct URL or text…" />
                    <button type="button" class="r2-btn gold sm" data-unblock-go="${it.id}">Unblock</button>
                  `}
                </div>
              </div>
            `).join("")}
          </section>
        ` : ""}

        ${working.map((it) => `
          <div class="r2b-live-strip">
            <div>
              <span class="r2-mono" style="color:var(--r2-accent);margin-right:8px">${Math.min(100, it.progress || 10)}%</span>
              <strong>${esc(it.title)}</strong>
              <span class="r2-muted" style="font-size:12px;margin-left:8px">${esc(it.stageLabel)}</span>
            </div>
            ${it.status === "waiting_for_inference" ? `<button type="button" class="r2-btn primary sm" data-proc-now="${it.id}">Process now</button>` : ""}
          </div>
        `).join("")}

        <div class="r2b-list">
          ${todayItems.map((it, idx) => `
            <div class="r2b-row ${idx === ui.cursorIdx ? "is-cursor" : ""}">
              <div class="r2-mono" style="color:var(--r2-accent)">${it.readMinutes}m<div style="font-size:10px;color:${it.coverage === "full" ? "var(--r2-ink-3)" : "var(--r2-gold)"}">${esc(it.coverage)}</div></div>
              <div>
                <div class="r2-mono r2-muted" style="margin-bottom:4px">${esc(it.domain)} · ${esc(it.publisher)} · ${it.rating.overall.toFixed(1)}/5</div>
                <button type="button" class="r2b-row-title" data-open-item="${it.id}">${esc(it.title)}</button>
                <p style="font-size:13.5px;color:var(--r2-ink-2);margin:0 0 6px;line-height:1.52">${esc(it.briefSummary)}</p>
                <div style="font-size:11.5px;color:var(--r2-ink-3)">${esc(it.whySelected)}</div>
              </div>
              <div style="display:flex;gap:6px;align-items:center">
                <button type="button" class="r2-btn primary sm" data-open-item="${it.id}">Read</button>
                <button type="button" class="r2-btn ghost sm" data-dismiss="${it.id}">Dismiss</button>
              </div>
            </div>
          `).join("")}
        </div>
      `;
    }

    function renderReader() {
      const it = store.getItem(ui.activeItemId);
      if (!it) return `<p>Source not found.</p>`;
      if (it.status !== "ready") {
        return `
          <div class="r2b-reader-wrap">
            <button type="button" class="r2-btn ghost sm" data-back>← Back</button>
            <h1 class="r2-wiki-title">${esc(it.title)}</h1>
            ${it.blockerKind === "oversize_html" ? `
              <div class="r2-dis-box">
                <strong>${esc(it.blockerHeadline)}</strong>
                <p>${esc(it.blockerDetail)}</p>
                <p class="r2-mono r2-muted">Received ${formatBytes(it.blockerBytes)} · Default 512 KB · Override 4 MB once · Separate 40,000-char extraction limit</p>
              </div>
              <button type="button" class="r2-btn gold" data-retry-oversize="${it.id}">Retry with 4 MB limit (one-time)</button>
            ` : `<p class="r2-sub">${esc(it.stageLabel)}</p>`}
          </div>
        `;
      }

      return `
        <div class="r2b-reader-wrap">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
            <button type="button" class="r2-btn ghost sm" data-back>← Back to ${esc(ui.previousView)}</button>
            ${it.url ? `<a class="r2-btn sm" href="${esc(it.url)}" target="_blank" rel="noopener noreferrer">Open original ↗</a>` : ""}
          </div>

          <h1 class="r2-wiki-title" style="margin-top:12px">${esc(it.title)}</h1>

          <div class="r2b-meta-strip">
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

          <nav class="r2b-jumpbar" aria-label="Section jumps">
            ${[
              ["b-summary", "Summary"],
              ["b-takeaways", "Takeaways"],
              ["b-claims", "Claims"],
              ["b-original", `Original (${it.passages.length})`],
              ["b-notes", "Notes & Related"],
            ].map(([id, lbl]) => `<button type="button" class="r2-chip" data-scroll-to="${id}">${lbl}</button>`).join("")}
            <div style="flex:1"></div>
            <button type="button" class="r2-chip ${ui.detailMode === "brief" ? "is-active" : ""}" data-detail-mode="brief">Brief</button>
            <button type="button" class="r2-chip ${ui.detailMode === "detailed" ? "is-active" : ""}" data-detail-mode="detailed">Detailed</button>
            <button type="button" class="r2-chip ${ui.detailMode === "both" ? "is-active" : ""}" data-detail-mode="both">Both</button>
          </nav>

          <section id="b-summary">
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
                      <div class="r2b-inline-quote">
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
              <div class="r2-passage-row ${ui.spotlightPassageId === p.id ? "is-spotlit" : ""}" id="r2b-p-${p.id}">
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

    function renderLibrary() {
      const c = store.getCounts();
      const tree = R2.buildFolderTree(store);
      const scaleOn = store.getScaleMode();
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
          <div class="r2b-row" style="grid-template-columns:minmax(0,1fr) 150px 90px 56px;padding:12px 16px">
            <div><button type="button" class="r2-cite-link" style="color:var(--r2-ink);text-decoration:none;font-weight:500" data-open-item="${it.id}">${esc(it.title)}</button></div>
            <span class="r2-muted" style="font-size:12px">${esc(it.topics[0] || "")}</span>
            <span class="r2-mono" style="color:${it.coverage === "full" ? "#34d399" : "var(--r2-gold)"}">${esc(it.coverage)}</span>
            <span class="r2-mono" style="text-align:right">${it.rating ? it.rating.overall.toFixed(1) : "—"}</span>
          </div>
        `).join("");
      } else {
        const groups = new Map();
        for (const it of pageItems) {
          const k = ui.libGroupBy === "domain" ? it.domain : ui.libGroupBy === "status" ? it.status.replace(/_/g, " ") : (it.topics[0] || it.domain);
          if (!groups.has(k)) groups.set(k, []);
          groups.get(k).push(it);
        }
        groupedHtml = [...groups.entries()].map(([k, list]) => `
          <div class="r2b-group-head"><span>${esc(k)}</span><span>${list.length} shown</span></div>
          ${list.map((it) => `
            <div class="r2b-row" style="grid-template-columns:minmax(0,1fr) 110px 56px;padding:11px 16px">
              <div>
                <button type="button" class="r2-cite-link" style="color:var(--r2-ink);text-decoration:none;font-weight:500" data-open-item="${it.id}">${esc(it.title)}</button>
                <div class="r2-muted" style="font-size:11px">${esc(it.publisher)} · ${esc(it.publishedAt || "pending")}</div>
              </div>
              <span class="r2-mono" style="color:${it.coverage === "full" ? "#34d399" : "var(--r2-gold)"}">${esc(it.coverage)}</span>
              <span class="r2-mono" style="text-align:right">${it.rating ? it.rating.overall.toFixed(1) : "—"}</span>
            </div>
          `).join("")}
        `).join("");
      }

      return `
        <div style="display:flex;justify-content:space-between;align-items:flex-end;gap:14px;flex-wrap:wrap;margin-bottom:14px">
          <div>
            <p class="r2-eyebrow">Cluster Explorer · ${c.total.toLocaleString()} indexed</p>
            <h1 class="r2-h1">Library</h1>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap">
            <button type="button" class="r2-btn sm ${scaleOn ? "gold" : ""}" data-toggle-scale>${scaleOn ? "✓ 1,000-item scale active" : "Preview 1,000-item scale"}</button>
            <button type="button" class="r2-btn sm ${ui.libMode === "list" ? "primary" : ""}" data-lib-mode="list">List</button>
            <button type="button" class="r2-btn sm ${ui.libMode === "map" ? "primary" : ""}" data-lib-mode="map">Map</button>
          </div>
        </div>

        ${ui.libMode === "map" ? R2.renderInteractiveMap(store, ui.mapNodeId, ui.mapEdgeFilter) : `
          <div class="r2b-ribbon">
            <button type="button" class="r2-chip ${ui.libDomain === "all" && ui.libTopic === "all" ? "is-active" : ""}" data-cluster="all:all">All (${c.total.toLocaleString()})</button>
            ${tree.map((d) => `<button type="button" class="r2-chip ${ui.libDomain === d.name ? "is-active" : ""}" data-cluster="${esc(d.name)}:all">${esc(d.name)} (${d.count})</button>`).join("")}
          </div>

          <div class="r2b-lib-bar">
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
            <span class="r2-mono r2-muted" style="margin-left:auto">${matched.length.toLocaleString()} matches</span>
          </div>

          <div class="r2b-list">${groupedHtml}</div>
          <div class="r2-pager">
            <span class="r2-mono r2-muted">Showing ${matched.length ? start + 1 : 0}–${Math.min(start + PAGE_SIZE, matched.length)} of ${matched.length.toLocaleString()}</span>
            <div style="display:flex;gap:6px">
              <button type="button" class="r2-btn sm" data-lib-page="${ui.libPage - 1}" ${ui.libPage <= 1 ? "disabled" : ""}>← Prev</button>
              <span class="r2-mono" style="padding:4px 8px">Page ${ui.libPage} / ${totalPages}</span>
              <button type="button" class="r2-btn sm" data-lib-page="${ui.libPage + 1}" ${ui.libPage >= totalPages ? "disabled" : ""}>Next →</button>
            </div>
          </div>
        `}
      `;
    }

    function render() {
      let body = "";
      if (ui.view === "today") body = renderToday();
      else if (ui.view === "reader") body = renderReader();
      else if (ui.view === "topic") {
        const kp = store.getKnowledgePage(ui.activeTopicId);
        body = `<button type="button" class="r2-btn ghost sm" data-back style="margin-bottom:12px">← Back</button><div class="r2b-list" style="padding:24px">${kp ? R2.renderWikipediaTopicPage(kp, store) : "Not found"}</div>`;
      } else if (ui.view === "library") body = renderLibrary();
      else if (ui.view === "engine") body = R2.renderFullEngineBody(store);

      root.innerHTML = `
        <div class="r2b-shell">
          ${renderTop()}
          <main class="r2b-main">${body}</main>
          <nav class="r2b-mob-nav" aria-label="Mobile navigation">
            <button type="button" class="${ui.view === "today" ? "is-active" : ""}" data-nav="today">Today</button>
            <button type="button" class="${ui.view === "library" && ui.libMode === "list" ? "is-active" : ""}" data-nav="library">Library</button>
            <button type="button" class="${ui.view === "library" && ui.libMode === "map" ? "is-active" : ""}" data-nav="map">Map</button>
            <button type="button" class="${ui.view === "engine" ? "is-active" : ""}" data-nav="engine">Engine</button>
          </nav>
        </div>
      `;
      bindEvents();
    }

    function bindEvents() {
      root.querySelectorAll("[data-nav]").forEach((btn) => btn.addEventListener("click", () => {
        const dest = btn.dataset.nav;
        if (dest === "map") { ui.view = "library"; ui.libMode = "map"; }
        else if (dest === "library") { ui.view = "library"; ui.libMode = "list"; }
        else ui.view = dest;
        ui.omniOpen = false;
        render();
        window.scrollTo({ top: 0, behavior: "instant" });
      }));
      R2.bindOmniEvents(root, ui, store, { render, openItem });
      if (ui.view === "engine") R2.bindFullEngineEvents(root, store, render);

      root.querySelectorAll("[data-open-item],[data-r2-open-item],[data-r2m-open-item]").forEach((btn) => {
        btn.addEventListener("click", () => openItem(btn.dataset.openItem || btn.dataset.r2OpenItem || btn.dataset.r2mOpenItem));
      });
      root.querySelectorAll("[data-open-topic],[data-r2m-open-topic]").forEach((btn) => {
        btn.addEventListener("click", () => openTopic(btn.dataset.openTopic || btn.dataset.r2mOpenTopic));
      });
      const back = root.querySelector("[data-back]");
      if (back) back.addEventListener("click", () => {
        ui.view = ui.previousView || "today";
        render();
        requestAnimationFrame(() => window.scrollTo({ top: ui.previousScroll || 0, behavior: "instant" }));
      });
      root.querySelectorAll("[data-dismiss]").forEach((btn) => btn.addEventListener("click", () => { store.dismissFromToday(btn.dataset.dismiss); render(); }));
      root.querySelectorAll("[data-retry-oversize]").forEach((btn) => btn.addEventListener("click", () => { store.retryOversizeOnce(btn.dataset.retryOversize); render(); }));
      root.querySelectorAll("[data-proc-now]").forEach((btn) => btn.addEventListener("click", () => { store.processNow(btn.dataset.procNow); render(); }));
      root.querySelectorAll("[data-unblock-inp]").forEach((inp) => inp.addEventListener("input", () => { ui.unblockDrafts[inp.dataset.unblockInp] = inp.value; }));
      root.querySelectorAll("[data-unblock-go]").forEach((btn) => btn.addEventListener("click", () => {
        const id = btn.dataset.unblockGo;
        if (store.unblockWithInput(id, ui.unblockDrafts[id] || "").ok) { delete ui.unblockDrafts[id]; render(); }
      }));

      // Reader
      root.querySelectorAll("[data-scroll-to]").forEach((btn) => btn.addEventListener("click", () => {
        const el = document.getElementById(btn.dataset.scrollTo);
        if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
      }));
      root.querySelectorAll("[data-detail-mode]").forEach((btn) => btn.addEventListener("click", () => { ui.detailMode = btn.dataset.detailMode; render(); }));
      root.querySelectorAll("[data-toggle-claim]").forEach((btn) => btn.addEventListener("click", () => {
        ui.expandedClaimId = ui.expandedClaimId === btn.dataset.toggleClaim ? null : btn.dataset.toggleClaim;
        render();
      }));
      root.querySelectorAll("[data-jump-passage]").forEach((btn) => btn.addEventListener("click", () => {
        ui.spotlightPassageId = Number(btn.dataset.jumpPassage);
        render();
        requestAnimationFrame(() => {
          const el = document.getElementById(`r2b-p-${ui.spotlightPassageId}`);
          if (el) el.scrollIntoView({ behavior: "smooth", block: "center" });
        });
      }));
      const noteEl = root.querySelector("[data-note]");
      if (noteEl) noteEl.addEventListener("input", () => store.savePrivateNote(noteEl.dataset.note, noteEl.value));

      // Library
      root.querySelectorAll("[data-toggle-scale]").forEach((btn) => btn.addEventListener("click", () => { store.setScaleMode(!store.getScaleMode()); ui.libPage = 1; render(); }));
      root.querySelectorAll("[data-lib-mode]").forEach((btn) => btn.addEventListener("click", () => { ui.libMode = btn.dataset.libMode; render(); }));
      root.querySelectorAll("[data-cluster]").forEach((btn) => btn.addEventListener("click", () => {
        const [d, t] = btn.dataset.cluster.split(":");
        ui.libDomain = d; ui.libTopic = t; ui.libPage = 1; render();
      }));
      root.querySelectorAll("[data-lib-topic],[data-r2m-filter-topic]").forEach((btn) => btn.addEventListener("click", () => {
        ui.libDomain = "all"; ui.libTopic = btn.dataset.libTopic || btn.dataset.r2mFilterTopic; ui.libMode = "list"; ui.libPage = 1; ui.view = "library"; render();
      }));
      const q = root.querySelector("[data-lib-query]");
      if (q) q.addEventListener("input", () => {
        const pos = q.selectionStart; ui.libQuery = q.value; ui.libPage = 1; render();
        const next = root.querySelector("[data-lib-query]"); if (next) { next.focus(); next.setSelectionRange(pos, pos); }
      });
      const gb = root.querySelector("[data-lib-groupby]");
      if (gb) gb.addEventListener("change", () => { ui.libGroupBy = gb.value; render(); });
      const srt = root.querySelector("[data-lib-sort]");
      if (srt) srt.addEventListener("change", () => { ui.libSort = srt.value; render(); });
      root.querySelectorAll("[data-lib-page]").forEach((btn) => btn.addEventListener("click", () => { ui.libPage = Number(btn.dataset.libPage); render(); window.scrollTo({ top: 0, behavior: "smooth" }); }));

      // Map
      root.querySelectorAll("[data-r2m-node]").forEach((g) => g.addEventListener("click", () => { ui.mapNodeId = g.dataset.r2mNode; render(); }));
      root.querySelectorAll("[data-r2m-edge]").forEach((b) => b.addEventListener("click", () => { ui.mapEdgeFilter = b.dataset.r2mEdge; render(); }));
    }

    function onKeyDown(e) {
      const t = e.target;
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "/") { e.preventDefault(); ui.omniOpen = true; render(); const ta = root.querySelector("[data-r2-omni-ta]"); if (ta) ta.focus(); }
      else if (e.key === "Escape" && ui.omniOpen) { ui.omniOpen = false; render(); }
      else if (ui.view === "today" && (e.key === "j" || e.key === "k")) {
        const list = store.getState().items.filter((i) => i.inToday && !i.dismissed && i.status === "ready");
        if (!list.length) return;
        ui.cursorIdx = e.key === "j" ? Math.min(list.length - 1, ui.cursorIdx + 1) : Math.max(0, ui.cursorIdx - 1);
        render();
      } else if (ui.view === "today" && e.key === "Enter") {
        const list = store.getState().items.filter((i) => i.inToday && !i.dismissed && i.status === "ready");
        if (list[ui.cursorIdx]) openItem(list[ui.cursorIdx].id);
      }
    }

    const unsub = store.subscribe((kind) => {
      if (kind === "tick") {
        const active = document.activeElement;
        if (ui.omniOpen || (active && active.matches("textarea, input"))) {
          const c = store.getCounts();
          const chip = root.querySelector("[data-r2b-chip]");
          if (chip) chip.textContent = c.analyzing > 0 ? `Analyzing ${c.analyzing}` : `${store.getActiveProvider().shortLabel} · ${store.getActiveProvider().activeModel}`;
          return;
        }
        render();
      } else if (kind === "engine" || kind === "reset" || kind === "scale") render();
    });

    document.addEventListener("keydown", onKeyDown);
    render();

    return {
      onReset: () => { ui.view = "today"; ui.libPage = 1; ui.libDomain = "all"; ui.libTopic = "all"; render(); },
      destroy: () => { unsub(); document.removeEventListener("keydown", onKeyDown); },
    };
  };
})();
