/* R2-A · WIKI PRISM
 * Combines C's simplicity (no sidebar, top Omni-Lens, live Engine chip) with
 * classic 3-column Wikipedia-style reading, scalable Domain→Topic folder-tree
 * Library (with 1,000-item toggle), interactive Knowledge Map, and B-grade Engine.
 */
(function () {
  "use strict";

  window.HolocronConcepts = window.HolocronConcepts || {};

  window.HolocronConcepts["R2-A"] = function mountWikiPrism(root, store) {
    const { escapeHtml: esc, formatBytes } = window.HolocronEngine;
    const R2 = window.HolocronR2;

    let ui = {
      view: "today", // today | reader | topic | library | map | engine
      previousView: "today",
      previousScroll: 0,
      activeItemId: null,
      activeTopicId: null,
      spotlightPassageId: null,
      returnClaimId: null,
      omniOpen: false,
      omniRaw: "",
      omniNote: "",
      omniScope: "both",
      omniDestUrl: "",
      omniTitle: "",
      omniAttribution: "",
      omniCoverage: "excerpt",
      unblockDrafts: {},
      libQuery: "",
      libDomain: "all",
      libTopic: "all",
      libStatus: "all",
      libCoverage: "all",
      libSort: "recent",
      libPage: 1,
      mapNodeId: "kp-economics",
      mapEdgeFilter: "all",
    };

    const PAGE_SIZE = 25;

    function openItem(id) {
      const it = store.getItem(id);
      if (!it) return;
      if (ui.view !== "reader") {
        ui.previousView = ui.view;
        ui.previousScroll = window.scrollY;
      }
      ui.view = "reader";
      ui.activeItemId = id;
      ui.spotlightPassageId = null;
      ui.returnClaimId = null;
      if (it.status === "ready") store.markRead(id, true);
      render();
      window.scrollTo({ top: 0, behavior: "instant" });
    }

    function openTopic(kpId) {
      if (ui.view !== "topic") {
        ui.previousView = ui.view;
        ui.previousScroll = window.scrollY;
      }
      ui.view = "topic";
      ui.activeTopicId = kpId;
      render();
      window.scrollTo({ top: 0, behavior: "instant" });
    }

    function renderTop() {
      const c = store.getCounts();
      const p = store.getActiveProvider();
      return `
        <header class="r2a-top">
          <div class="r2a-top-row">
            <div class="r2a-brand-group">
              <button type="button" class="r2a-brand" data-nav="today">
                ${R2.holocronMark(c.analyzing > 0, "#5ad2f4")}
                <span>Holocron</span>
              </button>
              <nav class="r2a-nav" aria-label="Primary">
                <button type="button" class="${ui.view === "today" ? "is-active" : ""}" data-nav="today">Today</button>
                <button type="button" class="${ui.view === "library" ? "is-active" : ""}" data-nav="library">Library${c.total > 50 ? ` (${c.total})` : ""}</button>
                <button type="button" class="${ui.view === "map" ? "is-active" : ""}" data-nav="map">Map</button>
                <button type="button" class="${ui.view === "engine" ? "is-active" : ""}" data-nav="engine">Engine</button>
              </nav>
            </div>
            <div class="r2-omni-wrap">
              <div class="r2-omni-bar">
                <span style="color:var(--r2-accent);font-size:12px">◈</span>
                <input class="r2-omni-input" type="text" data-r2-omni-trigger value="${esc(ui.omniRaw.includes("\n") ? "Batch / Post staged…" : ui.omniRaw)}" placeholder="Search ${c.total.toLocaleString()} items or paste URL / batch / post… (/)" />
                <button type="button" class="r2-btn ghost sm" style="color:var(--r2-accent)" data-r2-omni-open>Capture</button>
              </div>
              ${R2.renderOmniDropdown(ui, store)}
            </div>
            <button type="button" class="r2a-engine-chip" data-nav="engine">
              <span class="r2-dot ${c.analyzing > 0 ? "working proto-dot-pulse" : !p.canRunAnalysis ? "gold" : "ok"}"></span>
              <span data-r2a-chip>${c.analyzing > 0 ? `Analyzing ${c.analyzing}` : `${esc(p.shortLabel)} · ${esc(p.activeModel)}`}</span>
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
        <div class="r2a-home-grid">
          <section class="r2a-panel">
            <p class="r2-eyebrow">Today’s Reading Selection · ${usedMin} / ${state.engine.readingBudgetMinutes} min</p>
            <h1 class="r2-h1">Read calmly, verify inline</h1>
            <p class="r2-sub">Select any item to open a full Wikipedia-style reading page with a table of contents, inline citations, and complete retained text.</p>
            <div class="r2a-budget-bar">
              ${todayItems.map((i) => `<div class="r2a-budget-seg" style="flex:${i.readMinutes}"></div>`).join("")}
              ${usedMin < state.engine.readingBudgetMinutes ? `<div class="r2a-budget-seg is-empty" style="flex:${state.engine.readingBudgetMinutes - usedMin}"></div>` : ""}
            </div>
            ${todayItems.map((it) => `
              <article class="r2a-pick">
                <div class="r2-mono" style="color:var(--r2-accent)">${it.readMinutes}m<div style="font-size:10px;color:${it.coverage === "full" ? "var(--r2-ink-3)" : "var(--r2-gold)"}">${esc(it.coverage)}</div></div>
                <div>
                  <div class="r2-mono r2-muted" style="margin-bottom:4px">${esc(it.domain)} · ${esc(it.publisher)} · ${it.rating.overall.toFixed(1)}/5</div>
                  <button type="button" class="r2a-pick-title" data-open-item="${it.id}">${esc(it.title)}</button>
                  <p style="font-size:13.5px;color:var(--r2-ink-2);margin:0 0 6px;line-height:1.54">${esc(it.briefSummary)}</p>
                  <div style="font-size:11.5px;color:var(--r2-ink-3)">${esc(it.whySelected)}</div>
                </div>
                <div style="display:flex;flex-direction:column;gap:6px;align-items:flex-end">
                  <button type="button" class="r2-btn primary sm" data-open-item="${it.id}">Read page</button>
                  <button type="button" class="r2-btn ghost sm" data-dismiss="${it.id}">Dismiss</button>
                </div>
              </article>
            `).join("")}
          </section>

          <aside class="r2a-panel">
            <p class="r2-eyebrow" style="color:var(--r2-gold)">Live Pulse &amp; Recovery</p>
            <h2 style="font-size:17px;margin:0 0 4px">Background queue</h2>
            <p class="r2-muted" style="font-size:12px;margin:0 0 12px">Updates live without losing focus or reading position.</p>

            ${working.map((it) => {
              const pct = Math.min(100, it.progress || 10);
              return `
                <div class="r2a-pulse-row">
                  <div style="display:flex;justify-content:space-between;font-size:13px;font-weight:500">
                    <span>${esc(it.title)}</span>
                    <span class="r2-mono" style="color:var(--r2-accent)">${pct}%</span>
                  </div>
                  <div class="r2a-progress-track"><div class="r2a-progress-fill" style="width:${pct}%"></div></div>
                  <div style="display:flex;justify-content:space-between;align-items:center;font-size:11.5px;color:var(--r2-ink-3)">
                    <span>${esc(it.stageLabel)}</span>
                    ${it.status === "waiting_for_inference" ? `<button type="button" class="r2-btn primary sm" data-proc-now="${it.id}">Process now</button>` : ""}
                  </div>
                </div>
              `;
            }).join("")}

            ${needsFix.map((it) => `
              <div class="r2a-pulse-row">
                <div class="r2-mono" style="color:var(--r2-gold);margin-bottom:4px">NEEDS FIX · ${it.blockerKind === "oversize_html" ? "512 KB HTML LIMIT" : "SIGN-IN BLOCKED"}</div>
                <div style="font-size:13.5px;font-weight:600;margin-bottom:4px">${esc(it.title)}</div>
                <div style="font-size:12px;color:var(--r2-ink-2);margin-bottom:9px">${esc(it.blockerHeadline)}</div>
                ${it.blockerKind === "oversize_html" ? `
                  <button type="button" class="r2-btn gold sm" data-retry-oversize="${it.id}">Retry with 4 MB limit (once)</button>
                ` : `
                  <div style="display:flex;gap:6px">
                    <input class="r2-input" style="padding:5px 8px" data-unblock-inp="${it.id}" value="${esc(ui.unblockDrafts[it.id] || "")}" placeholder="Direct URL or post text…" />
                    <button type="button" class="r2-btn gold sm" data-unblock-go="${it.id}">Unblock</button>
                  </div>
                `}
              </div>
            `).join("")}

            ${!working.length && !needsFix.length ? `<div class="r2a-pulse-row" style="color:#34d399;font-size:12.5px">All clear — nothing blocked or queued.</div>` : ""}

            <div class="r2a-pulse-row">
              <div class="r2-mono r2-muted" style="margin-bottom:6px">EXPLORE KNOWLEDGE</div>
              <button type="button" class="r2-btn sm" style="width:100%" data-nav="map">Open Knowledge Map →</button>
            </div>
          </aside>
        </div>
      `;
    }

    function renderReader() {
      const it = store.getItem(ui.activeItemId);
      if (!it) return `<p>Source not found.</p>`;
      if (it.status !== "ready") {
        return `
          <div class="r2a-panel" style="max-width:760px;margin:0 auto">
            <button type="button" class="r2-btn ghost sm" data-back>← Back</button>
            <h1 class="r2-wiki-title">${esc(it.title)}</h1>
            ${it.blockerKind === "oversize_html" ? `
              <div class="r2-dis-box">
                <strong>${esc(it.blockerHeadline)}</strong>
                <p style="margin:6px 0">${esc(it.blockerDetail)}</p>
                <p class="r2-mono r2-muted" style="margin:6px 0 0">Received ${formatBytes(it.blockerBytes)} · Default 512 KB · One-time override 4.00 MB · Separate extraction cap 40,000 chars</p>
              </div>
              <button type="button" class="r2-btn gold" data-retry-oversize="${it.id}">Retry with 4 MB limit (one-time)</button>
            ` : `<p class="r2-sub">${esc(it.stageLabel)}</p>`}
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
        <div class="r2a-wiki-bar">
          <button type="button" class="r2-btn ghost sm" data-back>← Back to ${esc(ui.previousView)}</button>
          <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
            <span class="r2-mono r2-muted">Coverage: <strong style="color:${it.coverage === "full" ? "#34d399" : "var(--r2-gold)"}">${esc(it.coverage)}</strong></span>
            ${it.url ? `<a class="r2-btn sm" href="${esc(it.url)}" target="_blank" rel="noopener noreferrer">Open original ↗</a>` : ""}
          </div>
        </div>

        <details class="r2a-mob-details r2a-panel">
          <summary style="cursor:pointer;font-size:12.5px;font-weight:550">Contents &amp; Article Details</summary>
          <div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:10px">
            ${jumpLinks.map(([id, lbl]) => `<button type="button" class="r2-chip" data-scroll-to="${id}">${esc(lbl)}</button>`).join("")}
          </div>
        </details>

        <div class="r2a-wiki-grid">
          <nav class="r2a-toc" aria-label="Contents">
            <div class="r2a-toc-title">Contents</div>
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

            <section id="sec-overview">
              <p class="r2-wiki-lead">${esc(it.briefSummary)}</p>
            </section>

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
                ${it.claims.map((c, idx) => `
                  <li id="claim-${c.id}" style="margin:10px 0;line-height:1.58">
                    ${esc(c.text)}
                    <button type="button" class="r2-cite-sup" data-cite-jump="${c.passageId}" data-from-claim="claim-${c.id}">[${c.passageId}]</button>
                  </li>
                `).join("")}
              </ol>
            </section>

            <section id="sec-original">
              <h2 class="r2-wiki-h2">Original Source (${it.passages.length} passages)</h2>
              ${ui.returnClaimId ? `<button type="button" class="r2-chip is-gold" style="margin-bottom:12px" data-scroll-to="${ui.returnClaimId}">↩ Return to claim</button>` : ""}
              ${it.passages.map((p) => `
                <div class="r2-passage-row ${ui.spotlightPassageId === p.id ? "is-spotlit" : ""}" id="r2a-p-${p.id}">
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

          <aside class="r2a-infobox" aria-label="Article infobox">
            <h3>Source Infobox</h3>
            <div class="r2a-info-row"><span>Publisher</span><span>${esc(it.publisher)}</span></div>
            <div class="r2a-info-row"><span>Authors</span><span>${esc(it.authors)}</span></div>
            <div class="r2a-info-row"><span>Published</span><span class="r2-mono">${esc(it.publishedAt || "—")}</span></div>
            <div class="r2a-info-row"><span>Read time</span><span class="r2-mono">${it.readMinutes} min</span></div>
            <div class="r2a-info-row"><span>Coverage</span><span class="r2-mono" style="color:${it.coverage === "full" ? "#34d399" : "var(--r2-gold)"}">${esc(it.coverage)}</span></div>
            <div class="r2a-info-row"><span>Rating</span><span class="r2-mono">${it.rating.overall.toFixed(1)} / 5</span></div>
            <div style="margin-top:12px;padding-top:10px;border-top:1px solid var(--r2-line)">
              <div class="r2-mono r2-muted" style="font-size:10px;margin-bottom:6px">ADJUST RATING</div>
              ${["quality", "novelty", "alignment", "usefulness"].map((d) => `
                <div style="display:grid;grid-template-columns:72px 1fr 24px;gap:6px;align-items:center;font-size:11.5px;margin:4px 0">
                  <span style="text-transform:capitalize;color:var(--r2-ink-2)">${d}</span>
                  <input type="range" min="1" max="5" step="0.1" value="${it.rating[d]}" data-rating="${it.id}:${d}" style="accent-color:var(--r2-accent)" />
                  <span class="r2-mono">${it.rating[d].toFixed(1)}</span>
                </div>
              `).join("")}
            </div>
          </aside>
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
        status: ui.libStatus,
        coverage: ui.libCoverage,
        sort: ui.libSort,
      });
      const totalPages = Math.max(1, Math.ceil(matched.length / PAGE_SIZE));
      if (ui.libPage > totalPages) ui.libPage = totalPages;
      const start = (ui.libPage - 1) * PAGE_SIZE;
      const pageItems = matched.slice(start, start + PAGE_SIZE);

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

        <div class="r2a-lib-grid">
          <aside class="r2a-tree" aria-label="Folder tree">
            <button type="button" class="r2a-tree-btn ${ui.libDomain === "all" && ui.libTopic === "all" && ui.libStatus === "all" ? "is-active" : ""}" data-folder="all:all:all">
              <span>All Sources</span><span class="r2-mono r2-muted">${c.total.toLocaleString()}</span>
            </button>
            <button type="button" class="r2a-tree-btn ${ui.libStatus === "needs_fix" ? "is-active" : ""}" data-folder="all:all:needs_fix">
              <span style="color:var(--r2-gold)">Needs Fix</span><span class="r2-mono">${c.needsFix}</span>
            </button>
            <button type="button" class="r2a-tree-btn ${ui.libStatus === "working" ? "is-active" : ""}" data-folder="all:all:working">
              <span style="color:var(--r2-accent)">Working</span><span class="r2-mono">${c.working}</span>
            </button>
            ${tree.map((dom) => `
              <div class="r2a-tree-group">
                <button type="button" class="r2a-tree-btn ${ui.libDomain === dom.name && ui.libTopic === "all" ? "is-active" : ""}" data-folder="${esc(dom.name)}:all:all">
                  <strong>${esc(dom.name)}</strong><span class="r2-mono r2-muted">${dom.count}</span>
                </button>
                ${dom.topics.map((t) => `
                  <button type="button" class="r2a-tree-btn is-sub ${ui.libTopic === t.name ? "is-active" : ""}" data-folder="all:${esc(t.name)}:all">
                    <span>${esc(t.name)}</span><span class="r2-mono r2-muted">${t.count}</span>
                  </button>
                `).join("")}
              </div>
            `).join("")}
          </aside>

          <section class="r2a-panel">
            <div class="r2a-lib-toolbar">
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
              <span class="r2-mono r2-muted" style="margin-left:auto">${matched.length.toLocaleString()} matches</span>
            </div>

            <div class="r2-table-scroll">
              <table class="r2-table">
                <thead><tr><th>Title</th><th>Topic</th><th>Coverage</th><th>Time</th><th>Rating</th></tr></thead>
                <tbody>
                  ${pageItems.map((it) => `
                    <tr>
                      <td>
                        <button type="button" class="r2-cite-link" style="color:var(--r2-ink);text-decoration:none;font-weight:500" data-open-item="${it.id}">${esc(it.title)}</button>
                        <div class="r2-muted" style="font-size:11px">${esc(it.publisher)} · ${esc(it.publishedAt || "pending")}</div>
                      </td>
                      <td style="font-size:12px;color:var(--r2-ink-2)">${esc(it.topics[0] || it.domain)}</td>
                      <td class="r2-mono" style="color:${it.coverage === "full" ? "#34d399" : "var(--r2-gold)"}">${esc(it.coverage === "none" ? it.status.replace(/_/g, " ") : it.coverage)}</td>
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
                <button type="button" class="r2-btn sm" data-lib-page="${ui.libPage - 1}" ${ui.libPage <= 1 ? "disabled" : ""}>← Prev</button>
                <span class="r2-mono" style="padding:4px 8px">Page ${ui.libPage} / ${totalPages}</span>
                <button type="button" class="r2-btn sm" data-lib-page="${ui.libPage + 1}" ${ui.libPage >= totalPages ? "disabled" : ""}>Next →</button>
              </div>
            </div>
          </section>
        </div>
      `;
    }

    function renderTopic() {
      const kp = store.getKnowledgePage(ui.activeTopicId);
      if (!kp) return `<p>Topic not found.</p>`;
      return `
        <div class="r2a-wiki-bar">
          <button type="button" class="r2-btn ghost sm" data-back>← Back</button>
          <button type="button" class="r2-btn sm" data-filter-lib-topic="${esc(kp.topic)}">Open Folder in Library →</button>
        </div>
        <div class="r2a-panel">${R2.renderWikipediaTopicPage(kp, store)}</div>
      `;
    }

    function render() {
      let body = "";
      if (ui.view === "today") body = renderToday();
      else if (ui.view === "reader") body = renderReader();
      else if (ui.view === "topic") body = renderTopic();
      else if (ui.view === "library") body = renderLibrary();
      else if (ui.view === "map") {
        body = `
          <div style="display:flex;justify-content:space-between;align-items:flex-end;margin-bottom:18px;flex-wrap:wrap;gap:12px">
            <div>
              <p class="r2-eyebrow">Knowledge Constellation</p>
              <h1 class="r2-h1">Topic &amp; Relationship Map</h1>
              <p class="r2-sub">Use the map when navigating hundreds or thousands of items to see supported links and unresolved disagreements across clusters.</p>
            </div>
            <button type="button" class="r2-btn sm ${store.getScaleMode() ? "gold" : ""}" data-toggle-scale>${store.getScaleMode() ? "✓ 1,000-item scale active" : "Preview 1,000-item scale"}</button>
          </div>
          ${R2.renderInteractiveMap(store, ui.mapNodeId, ui.mapEdgeFilter)}
        `;
      } else if (ui.view === "engine") {
        body = R2.renderFullEngineBody(store);
      }

      root.innerHTML = `
        <div class="r2a-shell">
          ${renderTop()}
          <main class="r2a-main">${body}</main>
          <nav class="r2a-mob-nav" aria-label="Mobile navigation">
            <button type="button" class="${ui.view === "today" ? "is-active" : ""}" data-nav="today">Today</button>
            <button type="button" class="${ui.view === "library" ? "is-active" : ""}" data-nav="library">Library</button>
            <button type="button" class="${ui.view === "map" ? "is-active" : ""}" data-nav="map">Map</button>
            <button type="button" class="${ui.view === "engine" ? "is-active" : ""}" data-nav="engine">Engine</button>
          </nav>
        </div>
      `;
      bindEvents();
    }

    function bindEvents() {
      root.querySelectorAll("[data-nav]").forEach((btn) => btn.addEventListener("click", () => {
        ui.view = btn.dataset.nav;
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

      // Wikipedia anchor jumps & citation highlights
      root.querySelectorAll("[data-scroll-to]").forEach((btn) => btn.addEventListener("click", () => {
        const el = document.getElementById(btn.dataset.scrollTo);
        if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
      }));
      root.querySelectorAll("[data-cite-jump]").forEach((btn) => btn.addEventListener("click", () => {
        ui.spotlightPassageId = Number(btn.dataset.citeJump);
        ui.returnClaimId = btn.dataset.fromClaim;
        render();
        requestAnimationFrame(() => {
          const el = document.getElementById(`r2a-p-${ui.spotlightPassageId}`);
          if (el) el.scrollIntoView({ behavior: "smooth", block: "center" });
        });
      }));
      root.querySelectorAll("[data-rating]").forEach((inp) => inp.addEventListener("input", () => {
        const [id, dim] = inp.dataset.rating.split(":");
        store.updateRating(id, dim, inp.value);
        render();
      }));
      const noteEl = root.querySelector("[data-note]");
      if (noteEl) noteEl.addEventListener("input", () => store.savePrivateNote(noteEl.dataset.note, noteEl.value));

      // Library & Scale
      root.querySelectorAll("[data-toggle-scale]").forEach((btn) => btn.addEventListener("click", () => {
        store.setScaleMode(!store.getScaleMode());
        ui.libPage = 1;
        render();
      }));
      root.querySelectorAll("[data-folder]").forEach((btn) => btn.addEventListener("click", () => {
        const [d, t, s] = btn.dataset.folder.split(":");
        ui.libDomain = d; ui.libTopic = t; ui.libStatus = s; ui.libPage = 1;
        render();
      }));
      root.querySelectorAll("[data-filter-lib-topic],[data-r2m-filter-topic]").forEach((btn) => btn.addEventListener("click", () => {
        ui.libDomain = "all"; ui.libTopic = btn.dataset.filterLibTopic || btn.dataset.r2mFilterTopic; ui.libStatus = "all"; ui.libPage = 1;
        ui.view = "library";
        render();
      }));
      const qInp = root.querySelector("[data-lib-query]");
      if (qInp) qInp.addEventListener("input", () => {
        const pos = qInp.selectionStart;
        ui.libQuery = qInp.value; ui.libPage = 1; render();
        const next = root.querySelector("[data-lib-query]");
        if (next) { next.focus(); next.setSelectionRange(pos, pos); }
      });
      const covSel = root.querySelector("[data-lib-cov]");
      if (covSel) covSel.addEventListener("change", () => { ui.libCoverage = covSel.value; ui.libPage = 1; render(); });
      const sortSel = root.querySelector("[data-lib-sort]");
      if (sortSel) sortSel.addEventListener("change", () => { ui.libSort = sortSel.value; ui.libPage = 1; render(); });
      root.querySelectorAll("[data-lib-page]").forEach((btn) => btn.addEventListener("click", () => {
        ui.libPage = Number(btn.dataset.libPage); render(); window.scrollTo({ top: 0, behavior: "smooth" });
      }));

      // Map
      root.querySelectorAll("[data-r2m-node]").forEach((g) => g.addEventListener("click", () => { ui.mapNodeId = g.dataset.r2mNode; render(); }));
      root.querySelectorAll("[data-r2m-edge]").forEach((b) => b.addEventListener("click", () => { ui.mapEdgeFilter = b.dataset.r2mEdge; render(); }));
    }

    function onKeyDown(e) {
      const t = e.target;
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "/") {
        e.preventDefault();
        ui.omniOpen = true; render();
        const ta = root.querySelector("[data-r2-omni-ta]");
        if (ta) ta.focus();
      } else if (e.key === "Escape" && ui.omniOpen) {
        ui.omniOpen = false; render();
      }
    }

    const unsub = store.subscribe((kind) => {
      if (kind === "tick") {
        const active = document.activeElement;
        if (ui.omniOpen || (active && active.matches("textarea, input"))) {
          const c = store.getCounts();
          const chip = root.querySelector("[data-r2a-chip]");
          if (chip) chip.textContent = c.analyzing > 0 ? `Analyzing ${c.analyzing}` : `${store.getActiveProvider().shortLabel} · ${store.getActiveProvider().activeModel}`;
          return;
        }
        render();
      } else if (kind === "engine" || kind === "reset" || kind === "scale") {
        render();
      }
    });

    document.addEventListener("keydown", onKeyDown);
    render();

    return {
      onReset: () => { ui.view = "today"; ui.libPage = 1; ui.libDomain = "all"; ui.libTopic = "all"; render(); },
      destroy: () => { unsub(); document.removeEventListener("keydown", onKeyDown); },
    };
  };
})();
