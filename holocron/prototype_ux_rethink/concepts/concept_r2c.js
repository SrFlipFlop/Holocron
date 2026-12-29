/* R2-C · ATLAS WIKI
 * Warm-slate Wikipedia-meets-Notion editorial clarity: zero sidebar, 2-column
 * Wikipedia Reader with Related & Rabbit-Hole column, and a unified 3-mode
 * Explorer (Topic Shelves | Compact Table | Knowledge Map) scaling to 1,000 items.
 */
(function () {
  "use strict";

  window.HolocronConcepts = window.HolocronConcepts || {};

  window.HolocronConcepts["R2-C"] = function mountAtlasWiki(root, store) {
    const { escapeHtml: esc, formatBytes } = window.HolocronEngine;
    const R2 = window.HolocronR2;

    let ui = {
      view: "today", // today | reader | topic | explorer | engine
      previousView: "today",
      previousScroll: 0,
      activeItemId: null,
      activeTopicId: null,
      spotlightPassageId: null,
      omniOpen: false,
      omniRaw: "",
      omniNote: "",
      omniScope: "both",
      omniDestUrl: "",
      omniTitle: "",
      omniAttribution: "",
      omniCoverage: "excerpt",
      unblockDrafts: {},
      expMode: "shelves", // shelves | table | map
      expQuery: "",
      expDomain: "all",
      expTopic: "all",
      expSort: "rating",
      expPage: 1,
      mapNodeId: "kp-economics",
      mapEdgeFilter: "all",
    };

    const PAGE_SIZE = 25;

    function openItem(id) {
      const it = store.getItem(id);
      if (!it) return;
      if (ui.view !== "reader") { ui.previousView = ui.view; ui.previousScroll = window.scrollY; }
      ui.view = "reader";
      ui.activeItemId = id;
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
        <header class="r2c-top">
          <div class="r2c-top-row">
            <div class="r2c-brand-group">
              <button type="button" class="r2c-brand" data-nav="today">
                ${R2.holocronMark(c.analyzing > 0, "#e6b84c")}
                <span>Holocron</span>
              </button>
              <nav class="r2c-nav" aria-label="Primary">
                <button type="button" class="${ui.view === "today" ? "is-active" : ""}" data-nav="today">Today</button>
                <button type="button" class="${ui.view === "explorer" && ui.expMode !== "map" ? "is-active" : ""}" data-nav="explorer">Explorer${c.total > 50 ? ` (${c.total})` : ""}</button>
                <button type="button" class="${ui.view === "explorer" && ui.expMode === "map" ? "is-active" : ""}" data-nav="map">Map</button>
                <button type="button" class="${ui.view === "engine" ? "is-active" : ""}" data-nav="engine">Engine</button>
              </nav>
            </div>
            <div class="r2-omni-wrap">
              <div class="r2-omni-bar">
                <span style="color:var(--r2-gold);font-size:12px">◈</span>
                <input class="r2-omni-input" type="text" data-r2-omni-trigger value="${esc(ui.omniRaw.includes("\n") ? "Batch / Post staged…" : ui.omniRaw)}" placeholder="Search ${c.total.toLocaleString()} sources or paste URL / batch / post… (/)" />
                <button type="button" class="r2-btn ghost sm" style="color:var(--r2-gold)" data-r2-omni-open>Capture</button>
              </div>
              ${R2.renderOmniDropdown(ui, store)}
            </div>
            <button type="button" class="r2c-chip-eng" data-nav="engine">
              <span class="r2-dot ${c.analyzing > 0 ? "working proto-dot-pulse" : !p.canRunAnalysis ? "gold" : "ok"}"></span>
              <span data-r2c-chip>${c.analyzing > 0 ? `Analyzing ${c.analyzing}` : `${esc(p.shortLabel)} · ${esc(p.activeModel)}`}</span>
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
        <div style="display:flex;justify-content:space-between;align-items:flex-end;gap:14px;flex-wrap:wrap">
          <div>
            <p class="r2-eyebrow" style="color:var(--r2-gold)">Today’s Edition · ${usedMin} / ${state.engine.readingBudgetMinutes} min</p>
            <h1 class="r2-h1 r2c-serif-h">What’s worth reading today</h1>
          </div>
          <button type="button" class="r2-btn sm" data-nav="explorer">Open Explorer (${store.getCounts().total.toLocaleString()}) →</button>
        </div>

        <div class="r2c-today-grid">
          ${todayItems.map((it) => `
            <article class="r2c-pick-card">
              <div class="r2-mono r2-muted">${esc(it.domain)} · ${it.readMinutes}m · <span style="color:${it.coverage === "full" ? "#34d399" : "var(--r2-gold)"}">${esc(it.coverage)}</span></div>
              <h3>${esc(it.title)}</h3>
              <p>${esc(it.briefSummary)}</p>
              <div style="display:flex;justify-content:space-between;align-items:center;padding-top:8px;border-top:1px solid var(--r2-line)">
                <span class="r2-mono" style="color:var(--r2-gold)">${it.rating.overall.toFixed(1)} / 5</span>
                <div style="display:flex;gap:6px">
                  <button type="button" class="r2-btn ghost sm" data-dismiss="${it.id}">Dismiss</button>
                  <button type="button" class="r2-btn gold sm" data-open-item="${it.id}">Read page</button>
                </div>
              </div>
            </article>
          `).join("")}
        </div>

        <div class="r2c-lower-grid">
          <section class="r2c-panel">
            <p class="r2-eyebrow" style="color:var(--r2-gold)">Living Knowledge Pages</p>
            <h2 class="r2c-serif-h" style="font-size:22px;margin:0 0 12px">Cross-source syntheses</h2>
            ${state.knowledgePages.map((kp) => `
              <button type="button" class="r2c-topic-tile" data-open-topic="${kp.id}">
                <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:3px">
                  <strong>${esc(kp.topic)}</strong>
                  <span class="r2-mono" style="color:${kp.disagreement ? "var(--r2-gold)" : "var(--r2-accent)"}">${kp.disagreement ? "Disagreement" : esc(kp.domain)}</span>
                </div>
                <div style="font-size:12px;color:var(--r2-ink-2)">${esc(kp.summary.slice(0, 118))}…</div>
              </button>
            `).join("")}
          </section>

          <aside class="r2c-panel">
            <p class="r2-eyebrow">Queue &amp; Needs Fix</p>
            <h2 class="r2c-serif-h" style="font-size:22px;margin:0 0 12px">Background status</h2>
            ${working.map((it) => `
              <div style="padding:10px 0;border-top:1px solid var(--r2-line)">
                <div style="display:flex;justify-content:space-between;font-size:13px"><strong>${esc(it.title)}</strong><span class="r2-mono" style="color:var(--r2-accent)">${Math.min(100, it.progress || 10)}%</span></div>
                <div style="font-size:11.5px;color:var(--r2-ink-3);margin-top:3px">${esc(it.stageLabel)}</div>
                ${it.status === "waiting_for_inference" ? `<button type="button" class="r2-btn primary sm" style="margin-top:6px" data-proc-now="${it.id}">Process now</button>` : ""}
              </div>
            `).join("")}
            ${needsFix.map((it) => `
              <div style="padding:10px 0;border-top:1px solid var(--r2-line)">
                <div class="r2-mono" style="color:var(--r2-gold);font-size:10px">NEEDS FIX</div>
                <div style="font-size:13px;font-weight:600;margin:2px 0">${esc(it.title)}</div>
                <div style="font-size:12px;color:var(--r2-ink-2);margin-bottom:8px">${esc(it.blockerHeadline)}</div>
                ${it.blockerKind === "oversize_html" ? `
                  <button type="button" class="r2-btn gold sm" data-retry-oversize="${it.id}">Retry with 4 MB limit (once)</button>
                ` : `
                  <div style="display:flex;gap:6px">
                    <input class="r2-input" style="padding:5px 8px" data-unblock-inp="${it.id}" value="${esc(ui.unblockDrafts[it.id] || "")}" placeholder="Paste URL or post text…" />
                    <button type="button" class="r2-btn gold sm" data-unblock-go="${it.id}">Unblock</button>
                  </div>
                `}
              </div>
            `).join("")}
            ${!working.length && !needsFix.length ? `<p style="color:#34d399;font-size:12.5px">All clear — nothing waiting or blocked.</p>` : ""}
          </aside>
        </div>
      `;
    }

    function renderReader() {
      const it = store.getItem(ui.activeItemId);
      if (!it) return `<p>Source not found.</p>`;
      if (it.status !== "ready") {
        return `
          <div class="r2c-panel" style="max-width:740px;margin:0 auto">
            <button type="button" class="r2-btn ghost sm" data-back>← Back</button>
            <h1 class="r2-wiki-title r2c-serif-h">${esc(it.title)}</h1>
            ${it.blockerKind === "oversize_html" ? `
              <div class="r2-dis-box"><strong>${esc(it.blockerHeadline)}</strong><p>${esc(it.blockerDetail)}</p><p class="r2-mono r2-muted">Received ${formatBytes(it.blockerBytes)} · Default 512 KB · Override 4 MB once · Separate 40k-char cap</p></div>
              <button type="button" class="r2-btn gold" data-retry-oversize="${it.id}">Retry with 4 MB limit (one-time)</button>
            ` : `<p class="r2-sub">${esc(it.stageLabel)}</p>`}
          </div>
        `;
      }

      const relatedItems = store.searchLibrary("", { topic: it.topics[0] || "all", sort: "rating" }).filter((x) => x.id !== it.id).slice(0, 4);

      return `
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:18px;padding-bottom:10px;border-bottom:1px solid var(--r2-line);flex-wrap:wrap;gap:8px">
          <button type="button" class="r2-btn ghost sm" data-back>← Back to ${esc(ui.previousView)}</button>
          <div style="display:flex;gap:6px;flex-wrap:wrap">
            ${[["c-takeaways", "Takeaways"], ["c-detail", "Detailed"], ["c-claims", "Claims"], ["c-original", "Original"], ["c-note", "Note"]].map(([id, lbl]) => `<button type="button" class="r2-chip" data-scroll-to="${id}">${lbl}</button>`).join("")}
            ${it.url ? `<a class="r2-btn sm" href="${esc(it.url)}" target="_blank" rel="noopener noreferrer">Original ↗</a>` : ""}
          </div>
        </div>

        <div class="r2c-wiki-grid">
          <article class="r2-wiki-doc">
            <p class="r2-eyebrow" style="color:var(--r2-gold)">${esc(it.domain)} · ${esc(it.topics[0] || "")}</p>
            <h1 class="r2-wiki-title r2c-serif-h">${esc(it.title)}</h1>
            ${it.coverageNote ? `<div class="r2-dis-box"><strong>Coverage: ${esc(it.coverage)}</strong> — ${esc(it.coverageNote)}</div>` : ""}
            <p class="r2-wiki-lead">${esc(it.briefSummary)}</p>

            <section id="c-takeaways">
              <h2 class="r2-wiki-h2 r2c-serif-h">Key Takeaways</h2>
              <ul style="padding-left:18px;margin:0">
                ${it.takeaways.map((t) => `<li style="margin:8px 0;line-height:1.58"><span class="r2-mono" style="font-size:10px;color:${t.kind === "claim" ? "#34d399" : t.kind === "application" ? "var(--r2-gold)" : "var(--r2-accent)"};margin-right:6px">[${esc(t.kind)}]</span>${esc(t.text)}</li>`).join("")}
              </ul>
            </section>

            <section id="c-detail">
              <h2 class="r2-wiki-h2 r2c-serif-h">Detailed Explanation</h2>
              ${it.detailedSummary.split(/\n{2,}/).map((p) => `<p style="font-size:15px;line-height:1.72;color:#dfdacf;margin:0 0 14px">${esc(p)}</p>`).join("")}
            </section>

            <section id="c-claims">
              <h2 class="r2-wiki-h2 r2c-serif-h">Claims &amp; Supporting Citations</h2>
              <ol style="padding-left:20px;margin:0">
                ${it.claims.map((c) => `
                  <li style="margin:10px 0;line-height:1.58">
                    ${esc(c.text)}
                    <button type="button" class="r2-cite-sup" data-cite-jump="${c.passageId}">[${c.passageId}]</button>
                  </li>
                `).join("")}
              </ol>
            </section>

            <section id="c-original">
              <h2 class="r2-wiki-h2 r2c-serif-h">Retained Original Source</h2>
              ${it.passages.map((p) => `
                <div class="r2-passage-row ${ui.spotlightPassageId === p.id ? "is-spotlit" : ""}" id="r2c-p-${p.id}">
                  <span class="r2-mono r2-muted">#${p.id}</span>
                  <span>${esc(p.text)}</span>
                </div>
              `).join("")}
            </section>

            <section id="c-note">
              <h2 class="r2-wiki-h2 r2c-serif-h">Personal Note (Local Only)</h2>
              <textarea class="r2-textarea" rows="4" data-note="${it.id}" placeholder="Kept strictly local…">${esc(it.privateNote || "")}</textarea>
            </section>
          </article>

          <aside class="r2c-related-rail">
            <div class="r2c-panel" style="padding:14px">
              <div class="r2-mono r2-muted" style="font-size:10px;margin-bottom:8px">SOURCE DETAILS</div>
              <div style="font-size:12.5px;margin-bottom:4px"><strong>${esc(it.publisher)}</strong></div>
              <div style="font-size:12px;color:var(--r2-ink-2);margin-bottom:6px">${esc(it.authors)} · ${esc(it.publishedAt || "—")}</div>
              <div class="r2-mono" style="color:${it.coverage === "full" ? "#34d399" : "var(--r2-gold)"}">${esc(it.coverage)} · ${it.readMinutes}m · ${it.rating.overall.toFixed(1)}/5</div>
            </div>
            ${it.discoveryContext && it.discoveryContext.commentary ? `
              <div class="r2c-panel" style="padding:14px;border-left:2px solid var(--r2-accent)">
                <div class="r2-mono" style="font-size:10px;color:var(--r2-accent);margin-bottom:4px">DISCOVERY · ${esc(it.discoveryContext.author)}</div>
                <div style="font-size:12.5px;color:var(--r2-ink-2)">“${esc(it.discoveryContext.commentary)}”</div>
              </div>
            ` : ""}
            <div class="r2c-panel" style="padding:14px">
              <div class="r2-mono r2-muted" style="font-size:10px;margin-bottom:8px">CONNECTED TOPICS</div>
              ${it.topics.map((t) => {
                const kp = store.getTopicPage(t);
                return kp
                  ? `<button type="button" class="r2c-rel-link" data-open-topic="${kp.id}"><strong>⟠ ${esc(t)}</strong><div class="r2-muted" style="font-size:11px">Open Knowledge Page →</div></button>`
                  : `<button type="button" class="r2c-rel-link" data-exp-topic="${esc(t)}">Folder: ${esc(t)} →</button>`;
              }).join("")}
            </div>
            ${relatedItems.length ? `
              <div class="r2c-panel" style="padding:14px">
                <div class="r2-mono r2-muted" style="font-size:10px;margin-bottom:8px">RELATED SOURCES</div>
                ${relatedItems.map((r) => `<button type="button" class="r2c-rel-link" data-open-item="${r.id}">${esc(r.title)}<div class="r2-muted" style="font-size:11px">${esc(r.publisher)} · ${r.rating.overall.toFixed(1)}/5</div></button>`).join("")}
              </div>
            ` : ""}
          </aside>
        </div>
      `;
    }

    function renderExplorer() {
      const c = store.getCounts();
      const scaleOn = store.getScaleMode();
      const tree = R2.buildFolderTree(store);
      const matched = store.searchLibrary(ui.expQuery, { domain: ui.expDomain, topic: ui.expTopic, sort: ui.expSort });
      const totalPages = Math.max(1, Math.ceil(matched.length / PAGE_SIZE));
      if (ui.expPage > totalPages) ui.expPage = totalPages;
      const start = (ui.expPage - 1) * PAGE_SIZE;
      const pageItems = matched.slice(start, start + PAGE_SIZE);

      let modeBody = "";
      if (ui.expMode === "map") {
        modeBody = R2.renderInteractiveMap(store, ui.mapNodeId, ui.mapEdgeFilter);
      } else if (ui.expMode === "shelves") {
        const shelves = [];
        for (const d of tree) {
          for (const t of d.topics) shelves.push({ domain: d.name, topic: t.name, count: t.count });
        }
        modeBody = `
          <div class="r2c-shelves">
            ${shelves.slice(0, 12).map((sh) => {
              const top = store.searchLibrary(ui.expQuery, { topic: sh.topic, sort: "rating" }).slice(0, 4);
              if (ui.expQuery && !top.length) return "";
              return `
                <section class="r2c-shelf">
                  <div class="r2c-shelf-head">
                    <div><div class="r2-mono r2-muted" style="font-size:10px">${esc(sh.domain)}</div><strong style="font-family:var(--r2c-serif);font-size:19px;font-weight:500">${esc(sh.topic)}</strong></div>
                    <button type="button" class="r2-chip" data-exp-topic="${esc(sh.topic)}">All ${sh.count} →</button>
                  </div>
                  ${top.map((it) => `<button type="button" class="r2c-shelf-item" data-open-item="${it.id}">${esc(it.title)}</button>`).join("")}
                </section>
              `;
            }).join("")}
          </div>
        `;
      } else {
        modeBody = `
          <div class="r2c-panel">
            <div class="r2-table-scroll">
              <table class="r2-table">
                <thead><tr><th>Title</th><th>Topic</th><th>Coverage</th><th>Time</th><th>Rating</th></tr></thead>
                <tbody>
                  ${pageItems.map((it) => `
                    <tr>
                      <td><button type="button" class="r2-cite-link" style="color:var(--r2-ink);text-decoration:none;font-weight:500" data-open-item="${it.id}">${esc(it.title)}</button><div class="r2-muted" style="font-size:11px">${esc(it.publisher)} · ${esc(it.publishedAt || "pending")}</div></td>
                      <td style="font-size:12px;color:var(--r2-ink-2)">${esc(it.topics[0] || "")}</td>
                      <td class="r2-mono" style="color:${it.coverage === "full" ? "#34d399" : "var(--r2-gold)"}">${esc(it.coverage)}</td>
                      <td class="r2-mono r2-muted">${it.readMinutes}m</td>
                      <td class="r2-mono">${it.rating ? it.rating.overall.toFixed(1) : "—"}</td>
                    </tr>
                  `).join("")}
                </tbody>
              </table>
            </div>
            <div class="r2-pager">
              <span class="r2-mono r2-muted">Showing ${matched.length ? start + 1 : 0}–${Math.min(start + PAGE_SIZE, matched.length)} of ${matched.length.toLocaleString()}</span>
              <div style="display:flex;gap:6px">
                <button type="button" class="r2-btn sm" data-exp-page="${ui.expPage - 1}" ${ui.expPage <= 1 ? "disabled" : ""}>← Prev</button>
                <span class="r2-mono" style="padding:4px 8px">${ui.expPage} / ${totalPages}</span>
                <button type="button" class="r2-btn sm" data-exp-page="${ui.expPage + 1}" ${ui.expPage >= totalPages ? "disabled" : ""}>Next →</button>
              </div>
            </div>
          </div>
        `;
      }

      return `
        <div style="display:flex;justify-content:space-between;align-items:flex-end;gap:14px;flex-wrap:wrap;margin-bottom:16px">
          <div>
            <p class="r2-eyebrow" style="color:var(--r2-gold)">Unified Explorer · ${c.total.toLocaleString()} sources</p>
            <h1 class="r2-h1 r2c-serif-h">Library &amp; Map</h1>
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap">
            <button type="button" class="r2-btn sm ${scaleOn ? "gold" : ""}" data-toggle-scale>${scaleOn ? "✓ 1,000-item scale active" : "Preview 1,000-item scale"}</button>
            <button type="button" class="r2-btn sm ${ui.expMode === "shelves" ? "primary" : ""}" data-exp-mode="shelves">Shelves</button>
            <button type="button" class="r2-btn sm ${ui.expMode === "table" ? "primary" : ""}" data-exp-mode="table">Table</button>
            <button type="button" class="r2-btn sm ${ui.expMode === "map" ? "primary" : ""}" data-exp-mode="map">Map</button>
          </div>
        </div>
        ${ui.expMode !== "map" ? `
          <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:14px">
            <input class="r2-input" style="max-width:300px" type="search" data-exp-query value="${esc(ui.expQuery)}" placeholder="Search titles, topics, publishers…" />
            ${ui.expTopic !== "all" ? `<button type="button" class="r2-chip is-gold" data-exp-topic="all">Topic: ${esc(ui.expTopic)} ×</button>` : ""}
            <select class="r2-select" style="width:auto" data-exp-sort>
              <option value="rating" ${ui.expSort === "rating" ? "selected" : ""}>Sort: Rating</option>
              <option value="recent" ${ui.expSort === "recent" ? "selected" : ""}>Sort: Recent</option>
              <option value="shortest" ${ui.expSort === "shortest" ? "selected" : ""}>Sort: Shortest</option>
              <option value="title" ${ui.expSort === "title" ? "selected" : ""}>Sort: Title</option>
            </select>
          </div>
        ` : ""}
        ${modeBody}
      `;
    }

    function render() {
      let body = "";
      if (ui.view === "today") body = renderToday();
      else if (ui.view === "reader") body = renderReader();
      else if (ui.view === "topic") {
        const kp = store.getKnowledgePage(ui.activeTopicId);
        body = `<button type="button" class="r2-btn ghost sm" data-back style="margin-bottom:12px">← Back</button><div class="r2c-panel">${kp ? R2.renderWikipediaTopicPage(kp, store) : "Not found"}</div>`;
      } else if (ui.view === "explorer") body = renderExplorer();
      else if (ui.view === "engine") body = R2.renderFullEngineBody(store);

      root.innerHTML = `
        <div class="r2c-shell">
          ${renderTop()}
          <main class="r2c-main">${body}</main>
          <nav class="r2c-mob-nav" aria-label="Mobile navigation">
            <button type="button" class="${ui.view === "today" ? "is-active" : ""}" data-nav="today">Today</button>
            <button type="button" class="${ui.view === "explorer" && ui.expMode !== "map" ? "is-active" : ""}" data-nav="explorer">Explorer</button>
            <button type="button" class="${ui.view === "explorer" && ui.expMode === "map" ? "is-active" : ""}" data-nav="map">Map</button>
            <button type="button" class="${ui.view === "engine" ? "is-active" : ""}" data-nav="engine">Engine</button>
          </nav>
        </div>
      `;
      bindEvents();
    }

    function bindEvents() {
      root.querySelectorAll("[data-nav]").forEach((btn) => btn.addEventListener("click", () => {
        const d = btn.dataset.nav;
        if (d === "map") { ui.view = "explorer"; ui.expMode = "map"; }
        else if (d === "explorer") { ui.view = "explorer"; if (ui.expMode === "map") ui.expMode = "shelves"; }
        else ui.view = d;
        ui.omniOpen = false; render(); window.scrollTo({ top: 0, behavior: "instant" });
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
        ui.view = ui.previousView || "today"; render();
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
      root.querySelectorAll("[data-cite-jump]").forEach((btn) => btn.addEventListener("click", () => {
        ui.spotlightPassageId = Number(btn.dataset.citeJump);
        render();
        requestAnimationFrame(() => {
          const el = document.getElementById(`r2c-p-${ui.spotlightPassageId}`);
          if (el) el.scrollIntoView({ behavior: "smooth", block: "center" });
        });
      }));
      const noteEl = root.querySelector("[data-note]");
      if (noteEl) noteEl.addEventListener("input", () => store.savePrivateNote(noteEl.dataset.note, noteEl.value));

      // Explorer
      root.querySelectorAll("[data-toggle-scale]").forEach((btn) => btn.addEventListener("click", () => { store.setScaleMode(!store.getScaleMode()); ui.expPage = 1; render(); }));
      root.querySelectorAll("[data-exp-mode]").forEach((btn) => btn.addEventListener("click", () => { ui.expMode = btn.dataset.expMode; render(); }));
      root.querySelectorAll("[data-exp-topic],[data-r2m-filter-topic]").forEach((btn) => btn.addEventListener("click", () => {
        ui.expTopic = btn.dataset.expTopic || btn.dataset.r2mFilterTopic; ui.expMode = "table"; ui.expPage = 1; ui.view = "explorer"; render();
      }));
      const q = root.querySelector("[data-exp-query]");
      if (q) q.addEventListener("input", () => {
        const pos = q.selectionStart; ui.expQuery = q.value; ui.expPage = 1; render();
        const next = root.querySelector("[data-exp-query]"); if (next) { next.focus(); next.setSelectionRange(pos, pos); }
      });
      const srt = root.querySelector("[data-exp-sort]");
      if (srt) srt.addEventListener("change", () => { ui.expSort = srt.value; render(); });
      root.querySelectorAll("[data-exp-page]").forEach((btn) => btn.addEventListener("click", () => { ui.expPage = Number(btn.dataset.expPage); render(); window.scrollTo({ top: 0, behavior: "smooth" }); }));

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
    }

    const unsub = store.subscribe((kind) => {
      if (kind === "tick") {
        const active = document.activeElement;
        if (ui.omniOpen || (active && active.matches("textarea, input"))) {
          const c = store.getCounts();
          const chip = root.querySelector("[data-r2c-chip]");
          if (chip) chip.textContent = c.analyzing > 0 ? `Analyzing ${c.analyzing}` : `${store.getActiveProvider().shortLabel} · ${store.getActiveProvider().activeModel}`;
          return;
        }
        render();
      } else if (kind === "engine" || kind === "reset" || kind === "scale") render();
    });

    document.addEventListener("keydown", onKeyDown);
    render();

    return {
      onReset: () => { ui.view = "today"; ui.expPage = 1; ui.expTopic = "all"; render(); },
      destroy: () => { unsub(); document.removeEventListener("keydown", onKeyDown); },
    };
  };
})();
