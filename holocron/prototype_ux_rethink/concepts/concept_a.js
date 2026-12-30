/* Concept A · ARCHIVE — Editorial Dark Archive
 * Hypothesis: Calm serif full-page reading with a quiet right-hand Evidence Margin
 * replaces cramped slide-over drawers with a deliberate magazine-grade environment.
 */
(function () {
  "use strict";

  window.HolocronConcepts = window.HolocronConcepts || {};

  window.HolocronConcepts.A = function mountArchive(root, store) {
    const { escapeHtml: esc, formatBytes, analyzeCaptureInput } = window.HolocronEngine;
    const { PROVIDERS, DEPTH_PROFILES, CAPTURE_PRESETS } = window.HolocronData;

    let ui = {
      view: "today", // today | library | atlas | engine | reader
      readerItemId: null,
      readerTab: "brief", // brief | detailed | takeaways | original
      spotlightPassageId: null,
      previousView: "today",
      previousScroll: 0,
      captureOpen: false,
      captureRaw: "",
      captureNote: "",
      captureScope: "both",
      captureDestUrl: "",
      capturePermalink: "",
      captureTitle: "",
      captureAttribution: "",
      captureCoverage: "excerpt",
      captureFeedback: null,
      unblockDrafts: {},
      libQuery: "",
      libStatus: "all",
      libTopic: "all",
      libCoverage: "all",
    };

    function holocronMark(active) {
      return `
        <svg class="ca-brand-mark ${active ? "proto-spin-slow" : ""}" viewBox="0 0 24 24" fill="none" aria-hidden="true">
          <polygon points="12,2 21,7 21,17 12,22 3,17 3,7" stroke="#d9a74a" stroke-width="1.4" fill="rgba(217,167,74,0.08)"/>
          <polygon points="12,7 16.5,9.5 16.5,14.5 12,17 7.5,14.5 7.5,9.5" stroke="#6eb6d2" stroke-width="1.2"/>
          <circle cx="12" cy="12" r="1.7" fill="#d9a74a"/>
        </svg>
      `;
    }

    function openReader(itemId, tab, passageId) {
      const item = store.getItem(itemId);
      if (!item) return;
      if (ui.view !== "reader") {
        ui.previousView = ui.view;
        ui.previousScroll = window.scrollY;
      }
      ui.view = "reader";
      ui.readerItemId = itemId;
      ui.readerTab = tab || "brief";
      ui.spotlightPassageId = passageId || null;
      if (item.status === "ready") store.markRead(itemId, true);
      render();
      window.scrollTo({ top: 0, behavior: "instant" });
      if (passageId && ui.readerTab === "original") {
        requestAnimationFrame(() => {
          const el = root.querySelector(`[data-passage-id="${passageId}"]`);
          if (el) el.scrollIntoView({ behavior: "smooth", block: "center" });
        });
      }
    }

    function closeReader() {
      ui.view = ui.previousView || "today";
      ui.readerItemId = null;
      ui.spotlightPassageId = null;
      render();
      requestAnimationFrame(() => window.scrollTo({ top: ui.previousScroll || 0, behavior: "instant" }));
    }

    function renderMasthead() {
      const c = store.getCounts();
      const p = store.getActiveProvider();
      const dotCls = c.analyzing > 0 ? "working proto-dot-pulse" : !p.canRunAnalysis ? "attention" : "ok";
      const statusText = c.analyzing > 0
        ? `Analyzing ${c.analyzing}`
        : !store.getState().engine.analysisEnabled
          ? "Paused"
          : `${p.shortLabel} · ${p.activeModel}`;

      return `
        <header class="ca-masthead">
          <div class="ca-masthead-inner">
            <button type="button" class="ca-brand" data-nav="today">
              ${holocronMark(c.analyzing > 0)}
              <span>Holocron</span>
            </button>
            <nav class="ca-nav" aria-label="Primary">
              <button type="button" class="ca-nav-btn ${ui.view === "today" ? "is-active" : ""}" data-nav="today">
                Today
                ${c.needsFix ? `<span class="ca-nav-count" title="${c.needsFix} need attention">${c.needsFix}</span>` : ""}
              </button>
              <button type="button" class="ca-nav-btn ${ui.view === "library" ? "is-active" : ""}" data-nav="library">Library</button>
              <button type="button" class="ca-nav-btn ${ui.view === "atlas" ? "is-active" : ""}" data-nav="atlas">Atlas</button>
              <button type="button" class="ca-nav-btn ${ui.view === "engine" ? "is-active" : ""}" data-nav="engine">Engine</button>
            </nav>
            <div class="ca-mast-actions">
              <button type="button" class="ca-status-link" data-nav="engine" title="Open Engine settings">
                <span class="ca-dot ${dotCls}" data-ca-live-dot></span>
                <span data-ca-live-status>${esc(statusText)}</span>
              </button>
              <button type="button" class="ca-btn primary sm ca-desktop-only" data-toggle-capture>
                + Capture <span class="ca-kbd">C</span>
              </button>
            </div>
          </div>
        </header>
      `;
    }

    function renderCapturePreview() {
      const check = analyzeCaptureInput(ui.captureRaw, store.getState().items);
      if (check.kind === "empty") return "";

      if (check.kind === "oversize_text") {
        return `
          <div class="ca-capture-preview">
            <p class="ca-attention-reason">Submission exceeds ${check.maxChars.toLocaleString()} characters (${check.charCount.toLocaleString()} chars entered).</p>
            <p class="ca-attention-detail">Nothing was saved or silently clipped. Trim the text below or split it into excerpts before saving.</p>
          </div>
        `;
      }

      if (check.kind === "single_url") {
        return `
          <div class="ca-capture-preview">
            <div class="ca-batch-row" style="border:0">
              <span>${check.duplicate ? `Already saved: <strong>${esc(check.duplicate.title)}</strong>` : `Single public URL detected — ready to queue`}</span>
              <button type="button" class="ca-btn primary sm" data-capture-submit="single">${check.duplicate ? "Open existing" : "Save & queue"}</button>
            </div>
          </div>
        `;
      }

      if (check.kind === "batch") {
        return `
          <div class="ca-capture-preview">
            <p class="ca-section-label">
              <span>Batch preview · ${check.validCount} ready · ${check.duplicateCount} duplicate · ${check.invalidCount} invalid</span>
              <button type="button" class="ca-btn primary sm" data-capture-submit="batch" ${check.validCount === 0 ? "disabled" : ""}>Queue ${check.validCount} valid link${check.validCount === 1 ? "" : "s"}</button>
            </p>
            ${check.lines.map((l) => `
              <div class="ca-batch-row">
                <span class="ca-batch-url">${esc(l.raw)}</span>
                <span style="font-size:11.5px;color:${l.status === "valid" ? "var(--ca-ok)" : l.status === "duplicate" ? "var(--ca-glacier)" : "var(--ca-gold)"}">${esc(l.reason)}</span>
              </div>
            `).join("")}
            ${check.invalidCount ? `<p class="ca-attention-detail" style="margin-top:8px">Invalid lines stay editable after submission — valid links are never resubmitted.</p>` : ""}
          </div>
        `;
      }

      if (check.kind === "social_post_with_links") {
        if (!ui.captureDestUrl || !check.links.includes(ui.captureDestUrl)) {
          ui.captureDestUrl = check.links[0] || "";
        }
        return `
          <div class="ca-capture-preview">
            <p class="ca-section-label"><span>Social post with ${check.links.length} detected link${check.links.length === 1 ? "" : "s"} — choose what to analyze</span></p>
            <div class="ca-scope-grid">
              ${[
                ["article", "Article only", "Retain the post as discovery context. Analyze only the linked source."],
                ["post", "Post only", "Analyze the supplied words. Do not fetch outbound links."],
                ["both", "Both items", "Keep post & article as separate items with distinct citations."],
              ].map(([key, title, desc]) => `
                <button type="button" class="ca-scope-opt ${ui.captureScope === key ? "is-selected" : ""}" data-capture-scope="${key}">
                  <div><strong>${title}</strong><span>${desc}</span></div>
                </button>
              `).join("")}
            </div>
            <div class="ca-field-grid">
              ${ui.captureScope !== "post" ? `
                <div class="ca-field">
                  <label>Linked article destination</label>
                  <select class="ca-select" data-capture-field="captureDestUrl">
                    ${check.links.map((u) => `<option value="${esc(u)}" ${u === ui.captureDestUrl ? "selected" : ""}>${esc(u)}</option>`).join("")}
                  </select>
                </div>
              ` : ""}
              <div class="ca-field">
                <label>Post author / attribution (optional)</label>
                <input class="ca-input" type="text" value="${esc(ui.captureAttribution)}" placeholder="e.g. Elena Vance" data-capture-field="captureAttribution" />
              </div>
              <div class="ca-field">
                <label>Coverage of supplied post</label>
                <select class="ca-select" data-capture-field="captureCoverage">
                  <option value="full" ${ui.captureCoverage === "full" ? "selected" : ""}>full — complete post</option>
                  <option value="excerpt" ${ui.captureCoverage === "excerpt" ? "selected" : ""}>excerpt — partial text</option>
                  <option value="abstract-only" ${ui.captureCoverage === "abstract-only" ? "selected" : ""}>abstract-only</option>
                </select>
              </div>
            </div>
            <div class="ca-capture-foot">
              <span class="ca-attention-detail">Private notes stay local and are never sent to inference.</span>
              <button type="button" class="ca-btn primary sm" data-capture-submit="social">Confirm evidence &amp; save</button>
            </div>
          </div>
        `;
      }

      if (check.kind === "plain_prose") {
        return `
          <div class="ca-capture-preview">
            <p class="ca-section-label"><span>Owner-supplied source text detected</span></p>
            <div class="ca-field-grid">
              <div class="ca-field">
                <label>Title (optional)</label>
                <input class="ca-input" type="text" value="${esc(ui.captureTitle)}" placeholder="Short heading" data-capture-field="captureTitle" />
              </div>
              <div class="ca-field">
                <label>Attribution (optional)</label>
                <input class="ca-input" type="text" value="${esc(ui.captureAttribution)}" placeholder="Author or publication" data-capture-field="captureAttribution" />
              </div>
              <div class="ca-field">
                <label>Coverage (required)</label>
                <select class="ca-select" data-capture-field="captureCoverage">
                  <option value="full" ${ui.captureCoverage === "full" ? "selected" : ""}>full — complete standalone text</option>
                  <option value="excerpt" ${ui.captureCoverage === "excerpt" ? "selected" : ""}>excerpt — partial text</option>
                  <option value="abstract-only" ${ui.captureCoverage === "abstract-only" ? "selected" : ""}>abstract-only</option>
                </select>
              </div>
            </div>
            <div class="ca-capture-foot">
              <span class="ca-attention-detail">Retained with owner-supplied provenance and analyzed when enabled.</span>
              <button type="button" class="ca-btn primary sm" data-capture-submit="prose">Retain text &amp; analyze</button>
            </div>
          </div>
        `;
      }

      return `
        <div class="ca-capture-preview">
          <p class="ca-attention-detail">Enter a public URL, one URL per line for a batch, or at least 20 characters of source text. Nothing was saved.</p>
        </div>
      `;
    }

    function renderCaptureBar() {
      return `
        <section class="ca-capture-bar" aria-label="Universal capture">
          <div class="ca-capture-top">
            <span class="ca-capture-label">Universal Capture <span style="color:var(--ca-ink-3);font-weight:400">— URL, batch, social post, or pasted text</span></span>
            <div class="ca-presets">
              ${CAPTURE_PRESETS.map((pr) => `
                <button type="button" class="ca-preset-btn" data-preset="${pr.id}" title="${esc(pr.hint)}">${esc(pr.label)}</button>
              `).join("")}
            </div>
          </div>
          <textarea class="ca-textarea" rows="${ui.captureRaw.includes("\n") ? 4 : 2}" data-ca-capture-input placeholder="Paste a link, multiple URLs (one per line), a LinkedIn/X post, or an article excerpt…">${esc(ui.captureRaw)}</textarea>
          <div class="ca-capture-foot" style="margin-top:8px">
            <input class="ca-input" style="max-width:440px;padding:6px 10px;font-size:12.5px" type="text" data-ca-capture-note value="${esc(ui.captureNote)}" placeholder="Private note (local only — never sent for analysis)" />
            ${ui.captureRaw ? `<button type="button" class="ca-btn ghost sm" data-capture-clear>Clear</button>` : `<span style="font-size:11.5px;color:var(--ca-ink-3)">Nothing queues while previewing</span>`}
          </div>
          <div data-ca-capture-preview>${renderCapturePreview()}</div>
          ${ui.captureFeedback ? `<p style="margin:10px 0 0;font-size:12.5px;color:var(--ca-glacier)">${esc(ui.captureFeedback)}</p>` : ""}
        </section>
      `;
    }

    function renderToday() {
      const state = store.getState();
      const todayItems = state.items.filter((i) => i.inToday && !i.dismissed && i.status === "ready");
      const totalMinutes = todayItems.reduce((s, i) => s + (i.readMinutes || 4), 0);
      const needsFix = state.items.filter((i) => i.status === "needs_fix");
      const working = state.items.filter((i) => ["queued", "acquiring", "analyzing", "waiting_for_inference"].includes(i.status));
      const dismissed = state.items.filter((i) => i.dismissed && i.status === "ready");

      return `
        <div class="ca-edition-head">
          <div>
            <p class="ca-eyebrow">Tuesday Edition · December 29</p>
            <h1 class="ca-h1">Today’s Reading Selection</h1>
            <p class="ca-subtitle">A finite ${state.engine.readingBudgetMinutes}-minute selection tuned to your active priorities. Missed days never accumulate as overdue work.</p>
          </div>
          <div class="ca-edition-meta">
            <div>${todayItems.length} reads · ${totalMinutes} min est.</div>
            <div>${state.items.filter((i) => i.status === "ready").length} ready in archive</div>
            <div>${working.length} active · ${needsFix.length} need fix</div>
          </div>
        </div>

        ${renderCaptureBar()}

        <div data-ca-live-region>
          ${renderAttentionAndLive(needsFix, working)}
        </div>

        <p class="ca-section-label">
          <span>Selected for today (${totalMinutes} / ${state.engine.readingBudgetMinutes} min)</span>
          <span style="color:var(--ca-ink-3)">${dismissed.length ? `<button type="button" class="ca-btn ghost sm" data-restore-all>Restore ${dismissed.length} dismissed</button>` : "Priorities active: 4"}</span>
        </p>

        <div class="ca-edition-list">
          ${todayItems.length ? todayItems.map((item, idx) => `
            <article class="ca-story">
              <div class="ca-story-num">${String(idx + 1).padStart(2, "0")}</div>
              <div>
                <p class="ca-story-kicker">
                  <span class="is-domain">${esc(item.domain)}</span>
                  <span>${esc(item.publisher)}</span>
                  <span>${item.readMinutes} min</span>
                  <span class="${item.coverage !== "full" ? "is-warn" : ""}">${esc(item.coverage)}</span>
                  ${item.opened ? `<span>read</span>` : ""}
                </p>
                <button type="button" class="ca-story-title" data-open-item="${item.id}">${esc(item.title)}</button>
                <p class="ca-story-brief">${esc(item.briefSummary)}</p>
                <p class="ca-story-why">Why selected: ${esc(item.whySelected)}</p>
              </div>
              <div class="ca-story-aside">
                <div class="ca-rating-num">${item.rating.overall.toFixed(1)} <span>/ 5</span></div>
                <button type="button" class="ca-btn primary sm" data-open-item="${item.id}">Read</button>
                <div class="ca-story-controls">
                  <button type="button" class="ca-btn ghost sm ${item.feedback === "more" ? "is-on" : ""}" data-feedback="${item.id}:more" title="More like this">↑ More</button>
                  <button type="button" class="ca-btn ghost sm ${item.feedback === "less" ? "is-on" : ""}" data-feedback="${item.id}:less" title="Less like this">↓</button>
                  <button type="button" class="ca-btn ghost sm" data-dismiss="${item.id}" title="Dismiss from today (kept in Library)">Dismiss</button>
                </div>
              </div>
            </article>
          `).join("") : `<p class="ca-subtitle">You’ve cleared today’s selection. Browse the Library or capture something new above.</p>`}
        </div>
      `;
    }

    function renderAttentionAndLive(needsFix, working) {
      let html = "";
      if (needsFix.length) {
        html += `
          <section class="ca-attention-band" aria-label="Items needing attention">
            <p class="ca-section-label"><span style="color:var(--ca-gold)">Needs attention · ${needsFix.length} item${needsFix.length === 1 ? "" : "s"}</span></p>
            ${needsFix.map((item) => `
              <div class="ca-attention-item">
                <div>
                  <h3 class="ca-attention-title">${esc(item.title)}</h3>
                  <p class="ca-attention-reason">${esc(item.blockerHeadline)}</p>
                  <p class="ca-attention-detail">${esc(item.blockerDetail)}</p>
                  ${item.blockerKind === "social_auth" ? `
                    <div class="ca-inline-unblock">
                      <input class="ca-input" type="text" data-unblock-input="${item.id}" value="${esc(ui.unblockDrafts[item.id] || "")}" placeholder="Paste direct article URL or the post text…" />
                      <button type="button" class="ca-btn primary sm" data-unblock-submit="${item.id}">Unblock &amp; analyze</button>
                    </div>
                  ` : ""}
                </div>
                <div class="ca-attention-actions">
                  ${item.blockerKind === "oversize_html" ? `
                    <button type="button" class="ca-btn primary sm" data-retry-oversize="${item.id}">Retry with 4 MB limit (once)</button>
                    <button type="button" class="ca-btn sm" data-open-item="${item.id}">Details</button>
                  ` : `
                    <a class="ca-btn sm" href="${esc(item.url)}" target="_blank" rel="noopener noreferrer">Open post ↗</a>
                  `}
                </div>
              </div>
            `).join("")}
          </section>
        `;
      }

      if (working.length) {
        html += `
          <section class="ca-live-strip" aria-label="Background processing">
            <p class="ca-section-label"><span style="color:var(--ca-glacier)">Live background queue · ${working.length}</span></p>
            ${working.map((item) => `
              <div class="ca-live-row">
                <div style="min-width:0">
                  <strong style="font-weight:500">${esc(item.title)}</strong>
                  <span style="color:var(--ca-ink-3);font-size:12px;margin-left:8px">${esc(item.stageLabel)}</span>
                </div>
                <div style="display:flex;align-items:center;gap:10px">
                  ${item.status === "waiting_for_inference" ? `<button type="button" class="ca-btn glacier sm" data-process-now="${item.id}">Process now</button>` : ""}
                  <div class="ca-progress-track"><div class="ca-progress-fill" style="width:${Math.min(100, item.progress || 10)}%"></div></div>
                  <span class="tabular" style="font-family:var(--ca-mono);font-size:11px;color:var(--ca-ink-3);width:32px;text-align:right">${Math.min(100, item.progress || 10)}%</span>
                </div>
              </div>
            `).join("")}
          </section>
        `;
      }
      return html;
    }

    function renderReader() {
      const item = store.getItem(ui.readerItemId);
      if (!item) return `<p>Item not found.</p>`;

      if (item.status !== "ready") {
        return `
          <div class="ca-narrow">
            <div class="ca-reader-bar">
              <button type="button" class="ca-btn ghost sm" data-close-reader>← Back to ${esc(ui.previousView)}</button>
              <span style="font-family:var(--ca-mono);font-size:11.5px;color:var(--ca-gold)">${esc(item.status === "needs_fix" ? "Needs fix" : item.stageLabel)}</span>
            </div>
            <h1 class="ca-reader-title">${esc(item.title)}</h1>
            ${item.blockerKind === "oversize_html" ? `
              <div class="ca-coverage-banner">
                <strong>${esc(item.blockerHeadline)}</strong><br/>
                ${esc(item.blockerDetail)}
              </div>
              <p style="font-size:13.5px;color:var(--ca-ink-2)">Received <strong>${formatBytes(item.blockerBytes)}</strong> against default <strong>512 KB</strong> limit. Proposed one-time override: <strong>4.00 MB</strong> (this item only; future items and attempts keep 512 KB).</p>
              <p style="font-size:13px;color:var(--ca-ink-3)">Separate extraction limit: <strong>40,000 characters</strong>. If the retained text exceeds that cutoff, Holocron marks coverage as <em>truncated</em>.</p>
              <div style="display:flex;gap:10px;flex-wrap:wrap;margin-top:20px">
                <button type="button" class="ca-btn primary" data-retry-oversize="${item.id}">Retry with 4 MB limit (one-time)</button>
                <a class="ca-btn" href="${esc(item.url)}" target="_blank" rel="noopener noreferrer">Open original ↗</a>
              </div>
            ` : `
              <p class="ca-subtitle">${esc(item.stageLabel || "Processing in background…")}</p>
              <div class="ca-progress-track" style="width:100%;max-width:420px;margin:20px 0"><div class="ca-progress-fill" style="width:${item.progress || 15}%"></div></div>
              ${item.status === "waiting_for_inference" ? `<button type="button" class="ca-btn glacier" data-process-now="${item.id}">Process now</button>` : ""}
            `}
          </div>
        `;
      }

      const activePassage = item.passages.find((p) => p.id === ui.spotlightPassageId) || (item.claims[0] ? item.passages.find((p) => p.id === item.claims[0].passageId) : item.passages[0]);

      let mainContent = "";
      if (ui.readerTab === "brief") {
        mainContent = `
          <div class="ca-prose"><p>${esc(item.briefSummary)}</p></div>
          <ul class="ca-takeaway-list">
            ${item.takeaways.map((t) => `
              <li class="ca-takeaway-item">
                <span class="ca-tk-kind ${t.kind}">${esc(t.kind)}</span>
                <p class="ca-tk-text">${esc(t.text)}</p>
              </li>
            `).join("")}
          </ul>
          <h3 style="font-family:var(--ca-mono);font-size:11px;letter-spacing:0.08em;text-transform:uppercase;color:var(--ca-ink-3);margin:28px 0 8px">Supporting Claims &amp; Citations</h3>
          ${item.claims.map((c) => `
            <div class="ca-claim-item">
              <p class="ca-claim-text">${esc(c.text)}</p>
              <button type="button" class="ca-cite-btn" data-spotlight="${c.passageId}">Inspect passage #${c.passageId} →</button>
            </div>
          `).join("")}
        `;
      } else if (ui.readerTab === "detailed") {
        mainContent = `
          <div class="ca-prose">
            ${item.detailedSummary.split(/\n{2,}/).map((para) => `<p>${esc(para)}</p>`).join("")}
          </div>
          <h3 style="font-family:var(--ca-mono);font-size:11px;letter-spacing:0.08em;text-transform:uppercase;color:var(--ca-ink-3);margin:28px 0 8px">Cited Claims</h3>
          ${item.claims.map((c) => `
            <div class="ca-claim-item">
              <p class="ca-claim-text">${esc(c.text)}</p>
              <button type="button" class="ca-cite-btn" data-spotlight="${c.passageId}">Inspect passage #${c.passageId} →</button>
            </div>
          `).join("")}
        `;
      } else if (ui.readerTab === "takeaways") {
        mainContent = `
          <ul class="ca-takeaway-list" style="border-top:0;margin-top:0">
            ${item.takeaways.map((t) => `
              <li class="ca-takeaway-item">
                <span class="ca-tk-kind ${t.kind}">${esc(t.kind)}</span>
                <p class="ca-tk-text">${esc(t.text)}</p>
              </li>
            `).join("")}
          </ul>
          <h3 style="font-family:var(--ca-mono);font-size:11px;letter-spacing:0.08em;text-transform:uppercase;color:var(--ca-ink-3);margin:28px 0 8px">Evidence Anchors</h3>
          ${item.claims.map((c) => `
            <div class="ca-claim-item">
              <p class="ca-claim-text">${esc(c.text)}</p>
              <button type="button" class="ca-cite-btn" data-spotlight="${c.passageId}">Passage #${c.passageId} →</button>
            </div>
          `).join("")}
        `;
      } else {
        mainContent = `
          <div class="ca-prose">
            ${item.passages.map((p) => `
              <div class="ca-passage-row ${ui.spotlightPassageId === p.id ? "is-spotlit" : ""}" data-passage-id="${p.id}">
                <span class="ca-p-num">#${p.id}</span>
                <p style="margin:0">${esc(p.text)}</p>
              </div>
            `).join("")}
          </div>
        `;
      }

      return `
        <div class="ca-reader-bar">
          <button type="button" class="ca-btn ghost sm" data-close-reader>← Back to ${esc(ui.previousView)}</button>
          <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
            <span style="font-family:var(--ca-mono);font-size:11px;color:var(--ca-ink-3)">Coverage: <strong style="color:${item.coverage === "full" ? "var(--ca-ok)" : "var(--ca-gold)"}">${esc(item.coverage)}</strong></span>
            ${item.url ? `<a class="ca-btn sm" href="${esc(item.url)}" target="_blank" rel="noopener noreferrer">Open original ↗</a>` : ""}
          </div>
        </div>

        <div class="ca-reader-grid">
          <article class="ca-reader-doc">
            <p class="ca-eyebrow">${esc(item.domain)} · ${esc(item.provenance === "owner-supplied" || item.provenance === "owner-supplied-post" ? "Owner-supplied text" : "Retained source item")}</p>
            <h1 class="ca-reader-title">${esc(item.title)}</h1>
            <div class="ca-reader-byline">
              <span>${esc(item.authors)}</span>
              <span>· ${esc(item.publisher)}</span>
              <span>· ${esc(item.publishedAt || "Date unknown")}</span>
              <span>· ${item.readMinutes} min</span>
            </div>

            ${item.coverageNote ? `<div class="ca-coverage-banner">${esc(item.coverageNote)}</div>` : ""}

            ${item.discoveryContext && item.discoveryContext.commentary ? `
              <div class="ca-discovery-block">
                <div style="font-family:var(--ca-mono);font-size:10.5px;text-transform:uppercase;color:var(--ca-glacier)">Discovery context · ${esc(item.discoveryContext.author)} on ${esc(item.discoveryContext.platform)}</div>
                <blockquote>“${esc(item.discoveryContext.commentary)}”</blockquote>
                <div style="font-size:11.5px;color:var(--ca-ink-3)">${esc(item.discoveryContext.attributionNote)}</div>
              </div>
            ` : ""}

            <div class="ca-tabs" role="tablist">
              ${[
                ["brief", "Brief"],
                ["detailed", "Detailed"],
                ["takeaways", "Takeaways"],
                ["original", `Original (${item.passages.length})`],
              ].map(([k, lbl]) => `
                <button type="button" class="ca-tab ${ui.readerTab === k ? "is-active" : ""}" role="tab" aria-selected="${ui.readerTab === k}" data-reader-tab="${k}">${lbl}</button>
              `).join("")}
            </div>

            ${mainContent}
          </article>

          <aside class="ca-margin" aria-label="Evidence margin">
            <section class="ca-margin-section" data-ca-margin-evidence>
              <h3>Evidence Margin</h3>
              ${activePassage ? `
                <blockquote class="ca-evidence-quote">${esc(activePassage.text)}</blockquote>
                <div style="display:flex;justify-content:space-between;align-items:center;font-family:var(--ca-mono);font-size:11px;color:var(--ca-ink-3)">
                  <span>Passage #${activePassage.id}</span>
                  <button type="button" class="ca-cite-btn" data-jump-original="${activePassage.id}">View in original →</button>
                </div>
              ` : `<p style="font-size:12.5px;color:var(--ca-ink-3)">Select any citation to inspect its exact retained passage.</p>`}
            </section>

            <section class="ca-margin-section">
              <h3>Connected Topics</h3>
              <div style="display:flex;flex-direction:column;gap:6px">
                ${item.topics.map((t) => {
                  const kp = store.getTopicPage(t);
                  return `<button type="button" class="ca-btn ghost sm" style="justify-content:flex-start;padding-left:0;color:var(--ca-glacier)" data-nav="atlas" data-topic-jump="${esc(kp ? kp.id : "")}">↗ ${esc(t)}</button>`;
                }).join("")}
              </div>
            </section>

            <section class="ca-margin-section">
              <h3>Rating · <span class="tabular" data-ca-overall-rating>${item.rating.overall.toFixed(1)}</span> / 5 ${item.rating.ownerEdited ? `<span style="color:var(--ca-gold)">(edited)</span>` : ""}</h3>
              ${["quality", "novelty", "alignment", "usefulness"].map((dim) => `
                <div class="ca-rating-row">
                  <span style="text-transform:capitalize">${dim}</span>
                  <input type="range" min="1" max="5" step="0.1" value="${item.rating[dim]}" data-rating="${item.id}:${dim}" />
                  <span class="tabular" data-rating-val="${dim}">${item.rating[dim].toFixed(1)}</span>
                </div>
              `).join("")}
            </section>

            <section class="ca-margin-section">
              <h3>Personal Note (Local Only)</h3>
              <textarea class="ca-textarea" rows="4" data-private-note="${item.id}" placeholder="Your own observation or question — never sent to any model…">${esc(item.privateNote || "")}</textarea>
              <p style="font-size:11px;color:var(--ca-ink-3);margin:6px 0 0">Stored locally and excluded from inference payloads.</p>
            </section>
          </aside>
        </div>
      `;
    }

    function renderLibrary() {
      const state = store.getState();
      const topics = [...new Set(state.items.flatMap((i) => i.topics))];
      const filtered = store.searchLibrary(ui.libQuery, {
        status: ui.libStatus,
        topic: ui.libTopic,
        coverage: ui.libCoverage,
      });

      return `
        <div class="ca-edition-head">
          <div>
            <p class="ca-eyebrow">Source Library</p>
            <h1 class="ca-h1">Archive Index</h1>
            <p class="ca-subtitle">Search across titles, retained passages, summaries, claims, and local personal notes.</p>
          </div>
          <div class="ca-edition-meta">${filtered.length} of ${state.items.length} items shown</div>
        </div>

        <div class="ca-filter-bar">
          <input class="ca-input" type="search" data-lib-query value="${esc(ui.libQuery)}" placeholder="Search titles, claims, passages… (e.g. latency, depreciation)" />
          <select class="ca-select" data-lib-filter="libStatus">
            <option value="all" ${ui.libStatus === "all" ? "selected" : ""}>All statuses</option>
            <option value="ready" ${ui.libStatus === "ready" ? "selected" : ""}>Ready</option>
            <option value="working" ${ui.libStatus === "working" ? "selected" : ""}>Working</option>
            <option value="needs_fix" ${ui.libStatus === "needs_fix" ? "selected" : ""}>Needs fix</option>
          </select>
          <select class="ca-select" data-lib-filter="libTopic">
            <option value="all" ${ui.libTopic === "all" ? "selected" : ""}>All topics</option>
            ${topics.map((t) => `<option value="${esc(t)}" ${ui.libTopic === t ? "selected" : ""}>${esc(t)}</option>`).join("")}
          </select>
          <select class="ca-select" data-lib-filter="libCoverage">
            <option value="all" ${ui.libCoverage === "all" ? "selected" : ""}>Any coverage</option>
            <option value="full" ${ui.libCoverage === "full" ? "selected" : ""}>Full</option>
            <option value="truncated" ${ui.libCoverage === "truncated" ? "selected" : ""}>Truncated</option>
            <option value="abstract-only" ${ui.libCoverage === "abstract-only" ? "selected" : ""}>Abstract only</option>
          </select>
        </div>

        <div>
          ${filtered.map((item) => {
            const stCls = item.status === "ready" ? "ready" : item.status === "needs_fix" ? "needs_fix" : "working";
            const stTxt = item.status === "ready" ? "Ready" : item.status === "needs_fix" ? "Needs fix" : item.status.replace(/_/g, " ");
            return `
              <div class="ca-lib-row">
                <span class="ca-lib-status ${stCls}">${esc(stTxt)}</span>
                <div>
                  <button type="button" class="ca-lib-title" data-open-item="${item.id}">${esc(item.title)}</button>
                  <div style="font-size:12px;color:var(--ca-ink-3);margin-top:2px">${esc(item.publisher)} · ${esc(item.domain)} · ${esc(item.topics.join(", "))}</div>
                </div>
                <span style="font-family:var(--ca-mono);font-size:11.5px;color:${item.coverage === "full" ? "var(--ca-ink-2)" : "var(--ca-gold)"}">${esc(item.coverage === "none" ? "pending" : item.coverage)}</span>
                <span class="tabular" style="font-family:var(--ca-mono);font-size:12px;color:var(--ca-ink-2);text-align:right">${item.rating ? item.rating.overall.toFixed(1) : "—"}</span>
              </div>
            `;
          }).join("")}
        </div>
      `;
    }

    function renderAtlas() {
      const state = store.getState();
      return `
        <div class="ca-edition-head">
          <div>
            <p class="ca-eyebrow">Knowledge Wiki · Synthesis</p>
            <h1 class="ca-h1">Topic Atlas</h1>
            <p class="ca-subtitle">Revisable cross-source knowledge pages preserving explicit relationships and unresolved disagreements.</p>
          </div>
          <div class="ca-edition-meta">${state.knowledgePages.length} topics · ${state.priorities.length} active priorities</div>
        </div>

        ${state.knowledgePages.map((kp) => `
          <section class="ca-topic-dossier" id="${kp.id}">
            <p class="ca-eyebrow">${esc(kp.domain)}</p>
            <h2 class="ca-topic-title">${esc(kp.topic)}</h2>
            <p class="ca-subtitle" style="max-width:72ch">${esc(kp.summary)}</p>

            ${kp.disagreement ? `
              <div class="ca-disagreement">
                <h4>${esc(kp.disagreement.title)}</h4>
                <div class="ca-dis-grid">
                  <div>
                    <strong style="font-size:13px">${esc(kp.disagreement.sideA.label)}</strong>
                    <p style="font-size:13px;color:var(--ca-ink-2);margin:6px 0">${esc(kp.disagreement.sideA.position)}</p>
                    <button type="button" class="ca-cite-btn" data-open-item="${kp.disagreement.sideA.sourceId}">Open source →</button>
                  </div>
                  <div>
                    <strong style="font-size:13px">${esc(kp.disagreement.sideB.label)}</strong>
                    <p style="font-size:13px;color:var(--ca-ink-2);margin:6px 0">${esc(kp.disagreement.sideB.position)}</p>
                    <button type="button" class="ca-cite-btn" data-open-item="${kp.disagreement.sideB.sourceId}">Open source →</button>
                  </div>
                </div>
                <p style="font-size:12px;color:var(--ca-ink-3);margin:12px 0 0">${esc(kp.disagreement.note)}</p>
              </div>
            ` : ""}

            <ul class="ca-rel-list">
              ${kp.relationships.map((r) => {
                const a = store.getItem(r.from);
                const b = store.getItem(r.to);
                return `
                  <li class="ca-rel-row">
                    <span style="font-family:var(--ca-mono);font-size:11px;color:${r.type === "Unresolved disagreement" ? "var(--ca-gold)" : "var(--ca-glacier)"}">${esc(r.type)}</span>
                    <div>
                      <div style="font-size:13px;margin-bottom:2px">
                        <button type="button" class="ca-cite-btn" style="color:var(--ca-ink)" data-open-item="${r.from}">${esc(a ? a.title : r.from)}</button>
                        <span style="color:var(--ca-ink-3)"> ↔ </span>
                        <button type="button" class="ca-cite-btn" style="color:var(--ca-ink)" data-open-item="${r.to}">${esc(b ? b.title : r.to)}</button>
                      </div>
                      <div style="font-size:12.5px;color:var(--ca-ink-2)">${esc(r.explanation)}</div>
                    </div>
                  </li>
                `;
              }).join("")}
            </ul>
          </section>
        `).join("")}
      `;
    }

    function renderEngine() {
      const state = store.getState();
      const eng = state.engine;
      const usage = store.getUsageSummary();
      const activeP = store.getActiveProvider();

      return `
        <div class="ca-edition-head">
          <div>
            <p class="ca-eyebrow">Processing &amp; Analysis Engine</p>
            <h1 class="ca-h1">Engine Settings</h1>
            <p class="ca-subtitle">Dedicated provider setup, model selection, honest usage reporting, and acquisition controls. Changes apply to future attempts.</p>
          </div>
          <div style="display:flex;gap:10px;align-items:center">
            <button type="button" class="ca-btn ${eng.analysisEnabled ? "" : "primary"}" data-toggle-analysis>
              ${eng.analysisEnabled ? "Pause background analysis" : "Resume background analysis"}
            </button>
          </div>
        </div>

        <div class="ca-engine-grid">
          ${Object.values(PROVIDERS).map((prov) => {
            const ps = eng.providerState[prov.id];
            const isActive = eng.provider === prov.id;
            return `
              <section class="ca-provider-pane ${isActive ? "is-active" : ""}">
                <div class="ca-provider-head">
                  <h3>${esc(prov.name)}</h3>
                  ${isActive ? `<span style="font-family:var(--ca-mono);font-size:10.5px;color:var(--ca-gold);text-transform:uppercase">Active provider</span>` : `<button type="button" class="ca-btn sm" data-select-provider="${prov.id}">Use ${esc(prov.shortLabel)}</button>`}
                </div>
                <p style="font-size:12px;color:var(--ca-ink-3);margin:0 0 8px">${esc(prov.routeLabel)}</p>
                <p style="font-size:12.5px;color:var(--ca-ink-2);margin:0 0 12px">${esc(prov.isolationNote)}</p>
                <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px">
                  <button type="button" class="ca-btn sm" data-toggle-conn="${prov.id}">${ps.connected ? "● Connected" : "○ Disconnected"}</button>
                  <button type="button" class="ca-btn sm" data-toggle-consent="${prov.id}">${ps.consented ? "✓ Consent confirmed" : "Confirm usage consent"}</button>
                  ${isActive ? `<button type="button" class="ca-btn ghost sm" data-refresh-models>${eng.modelRefreshState === "loading" ? "Refreshing…" : "Refresh models"}</button>` : ""}
                </div>
                <div class="ca-model-list">
                  ${prov.models.map((m) => `
                    <button type="button" class="ca-model-opt ${ps.selectedModel === m.slug ? "is-selected" : ""}" data-select-model="${prov.id}:${m.slug}">
                      <span class="ca-model-slug">${esc(m.slug)}</span>
                      <span style="color:var(--ca-ink-3);font-size:11.5px">${esc(m.tier)}</span>
                    </button>
                  `).join("")}
                </div>
                <div style="font-size:11.5px;color:var(--ca-ink-3)">Usage mode: <strong style="color:var(--ca-ink-2)">${esc(prov.usageModeLabel)}</strong></div>
              </section>
            `;
          }).join("")}
        </div>

        <section class="ca-usage-summary" aria-label="Usage totals">
          <div class="ca-usage-stat">
            <small>Measured (ChatGPT)</small>
            <strong class="tabular">${(usage.measuredIn + usage.measuredOut).toLocaleString()}</strong>
            <div style="font-size:11.5px;color:var(--ca-ink-3)">${usage.measuredCount} provider-reported</div>
          </div>
          <div class="ca-usage-stat">
            <small>Local Estimate (agy)</small>
            <strong class="tabular">~${(usage.estIn + usage.estOut).toLocaleString()}</strong>
            <div style="font-size:11.5px;color:var(--ca-ink-3)">${usage.estCount} unmeasured estimate</div>
          </div>
          <div class="ca-usage-stat">
            <small>Unavailable / Unknown</small>
            <strong class="tabular" style="color:var(--ca-gold)">${usage.unavailableCount}</strong>
            <div style="font-size:11.5px;color:var(--ca-ink-3)">interrupted attempts</div>
          </div>
          <div class="ca-usage-stat">
            <small>Daily Admissions</small>
            <strong class="tabular">${eng.admitted24h} / ${eng.workloadCap}</strong>
            <div style="font-size:11.5px;color:var(--ca-ink-3)">workload cap, not balance</div>
          </div>
        </section>

        <div class="ca-engine-grid">
          <section>
            <p class="ca-section-label"><span>Reading &amp; Processing Preferences</span></p>
            <div class="ca-pref-row">
              <div><strong>Explanation depth</strong><div style="font-size:12px;color:var(--ca-ink-3)">Applies to future analyses · ${esc(DEPTH_PROFILES[eng.depth].detailWords)}</div></div>
              <select class="ca-select" style="width:auto" data-eng-depth>
                ${Object.values(DEPTH_PROFILES).map((d) => `<option value="${d.key}" ${eng.depth === d.key ? "selected" : ""}>${d.label}</option>`).join("")}
              </select>
            </div>
            <div class="ca-pref-row">
              <div><strong>Daily reading budget</strong><div style="font-size:12px;color:var(--ca-ink-3)">Limits Today’s Edition without creating backlog</div></div>
              <select class="ca-select" style="width:auto" data-eng-budget>
                ${[10, 15, 20, 30].map((m) => `<option value="${m}" ${eng.readingBudgetMinutes === m ? "selected" : ""}>${m} min</option>`).join("")}
              </select>
            </div>
            <div class="ca-pref-row">
              <div><strong>Allowed processing hours</strong><div style="font-size:12px;color:var(--ca-ink-3)">${esc(eng.scheduleStart)}–${esc(eng.scheduleEnd)} (${esc(eng.timezone)})</div></div>
              <span style="font-family:var(--ca-mono);font-size:11.5px;color:var(--ca-ok)">In window</span>
            </div>
          </section>

          <section>
            <p class="ca-section-label"><span>Personal Capture Policy</span></p>
            <div class="ca-pref-row">
              <div><strong>Auto-approve ordinary HTTPS links</strong><div style="font-size:12px;color:var(--ca-ink-3)">Blocks private IPs and unsafe destinations regardless</div></div>
              <button type="button" class="ca-btn sm" data-policy="autoApprovePersonalLinks">${eng.autoApprovePersonalLinks ? "On" : "Off"}</button>
            </div>
            <div class="ca-pref-row">
              <div><strong>Respect robots.txt for personal captures</strong><div style="font-size:12px;color:var(--ca-ink-3)">Default off; scheduled discovery remains strict</div></div>
              <button type="button" class="ca-btn sm" data-policy="respectPersonalRobots">${eng.respectPersonalRobots ? "Strict" : "Off"}</button>
            </div>
            <div class="ca-pref-row" style="align-items:flex-start">
              <div>
                <strong>Saved host approvals</strong>
                <div style="font-size:12px;color:var(--ca-ink-3);margin-top:4px;display:flex;gap:6px;flex-wrap:wrap">
                  ${eng.approvedHosts.length ? eng.approvedHosts.map((h) => `<button type="button" class="ca-preset-btn" data-revoke-host="${esc(h)}" title="Revoke">${esc(h)} ×</button>`).join("") : "None saved"}
                </div>
              </div>
            </div>
          </section>
        </div>

        <p class="ca-section-label"><span>Attempt &amp; Usage Ledger (active: ${esc(activeP.shortLabel)} · ${esc(activeP.activeModel)})</span></p>
        <div class="ca-table-wrap">
          <table class="ca-ledger-table">
            <thead>
              <tr><th>Time</th><th>Source Item</th><th>Provider / Model</th><th>Status</th><th>Usage Signal</th></tr>
            </thead>
            <tbody>
              ${state.attempts.slice(0, 12).map((a) => `
                <tr>
                  <td class="tabular" style="font-family:var(--ca-mono);color:var(--ca-ink-3)">${esc(a.at)}</td>
                  <td>${esc(a.itemTitle)}<div style="font-size:11.5px;color:var(--ca-ink-3)">${esc(a.stage)} · ${esc(a.note)}</div></td>
                  <td style="font-family:var(--ca-mono);font-size:11.5px">${esc(a.provider)} / ${esc(a.model)}</td>
                  <td style="color:${a.status === "completed" ? "var(--ca-ok)" : a.status === "blocked" || a.status === "failed" ? "var(--ca-gold)" : "var(--ca-glacier)"}">${esc(a.status)}</td>
                  <td class="tabular" style="font-family:var(--ca-mono);font-size:11.5px">
                    ${a.usageOrigin === "provider_reported" ? `${(a.inTok + a.outTok).toLocaleString()} tok (measured)` : a.usageOrigin === "local_estimate" ? `~${(a.inTok + a.outTok).toLocaleString()} tok (est.)` : a.usageOrigin === "not_applicable" ? "No inference" : a.usageOrigin === "pending" ? "In progress…" : "Unavailable"}
                  </td>
                </tr>
              `).join("")}
            </tbody>
          </table>
        </div>
      `;
    }

    function renderMobileNav() {
      const c = store.getCounts();
      return `
        <nav class="ca-mob-nav" aria-label="Mobile navigation">
          <button type="button" class="ca-mob-tab ${ui.view === "today" ? "is-active" : ""}" data-nav="today">
            <span>Today</span>
          </button>
          <button type="button" class="ca-mob-tab ${ui.view === "library" ? "is-active" : ""}" data-nav="library">
            <span>Library</span>
          </button>
          <button type="button" class="ca-mob-tab ${ui.view === "atlas" ? "is-active" : ""}" data-nav="atlas">
            <span>Atlas</span>
          </button>
          <button type="button" class="ca-mob-tab ${ui.view === "engine" ? "is-active" : ""}" data-nav="engine">
            <span>Engine${c.needsFix ? ` · ${c.needsFix}` : ""}</span>
          </button>
        </nav>
      `;
    }

    function render() {
      let body = "";
      if (ui.view === "today") body = renderToday();
      else if (ui.view === "reader") body = renderReader();
      else if (ui.view === "library") body = renderLibrary();
      else if (ui.view === "atlas") body = renderAtlas();
      else if (ui.view === "engine") body = renderEngine();

      root.innerHTML = `
        <div class="ca-shell">
          ${renderMasthead()}
          <main class="ca-main">${body}</main>
          ${renderMobileNav()}
        </div>
      `;
      bindEvents();
    }

    function updateLiveOnly() {
      const c = store.getCounts();
      const p = store.getActiveProvider();
      const statusEl = root.querySelector("[data-ca-live-status]");
      const dotEl = root.querySelector("[data-ca-live-dot]");
      if (statusEl) {
        statusEl.textContent = c.analyzing > 0
          ? `Analyzing ${c.analyzing}`
          : !store.getState().engine.analysisEnabled
            ? "Paused"
            : `${p.shortLabel} · ${p.activeModel}`;
      }
      if (dotEl) {
        dotEl.className = `ca-dot ${c.analyzing > 0 ? "working proto-dot-pulse" : !p.canRunAnalysis ? "attention" : "ok"}`;
      }

      // Only update the live strip/attention band on Today if user isn't typing inside an unblock input
      if (ui.view === "today") {
        const active = document.activeElement;
        if (active && active.matches("[data-unblock-input]")) return;
        const liveRegion = root.querySelector("[data-ca-live-region]");
        if (liveRegion) {
          const state = store.getState();
          const needsFix = state.items.filter((i) => i.status === "needs_fix");
          const working = state.items.filter((i) => ["queued", "acquiring", "analyzing", "waiting_for_inference"].includes(i.status));
          liveRegion.innerHTML = renderAttentionAndLive(needsFix, working);
          bindAttentionEvents();
        }
      } else if (ui.view === "reader") {
        const item = store.getItem(ui.readerItemId);
        if (item && item.status === "ready" && root.querySelector(".ca-progress-track")) {
          render();
        }
      }
    }

    function bindAttentionEvents() {
      root.querySelectorAll("[data-retry-oversize]").forEach((btn) => {
        btn.addEventListener("click", () => {
          store.retryOversizeOnce(btn.dataset.retryOversize);
          if (ui.view === "reader") render();
          else updateLiveOnly();
        });
      });
      root.querySelectorAll("[data-process-now]").forEach((btn) => {
        btn.addEventListener("click", () => {
          store.processNow(btn.dataset.processNow);
          render();
        });
      });
      root.querySelectorAll("[data-unblock-input]").forEach((inp) => {
        inp.addEventListener("input", () => {
          ui.unblockDrafts[inp.dataset.unblockInput] = inp.value;
        });
      });
      root.querySelectorAll("[data-unblock-submit]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const id = btn.dataset.unblockSubmit;
          const res = store.unblockWithInput(id, ui.unblockDrafts[id] || "");
          if (res.ok) {
            delete ui.unblockDrafts[id];
            render();
          }
        });
      });
      root.querySelectorAll("[data-open-item]").forEach((btn) => {
        btn.addEventListener("click", () => openReader(btn.dataset.openItem));
      });
    }

    function bindCapturePreviewEvents() {
      const previewEl = root.querySelector("[data-ca-capture-preview]");
      if (!previewEl) return;
      previewEl.querySelectorAll("[data-capture-scope]").forEach((btn) => {
        btn.addEventListener("click", () => {
          ui.captureScope = btn.dataset.captureScope;
          previewEl.innerHTML = renderCapturePreview();
          bindCapturePreviewEvents();
        });
      });
      previewEl.querySelectorAll("[data-capture-field]").forEach((el) => {
        el.addEventListener("input", () => { ui[el.dataset.captureField] = el.value; });
        el.addEventListener("change", () => { ui[el.dataset.captureField] = el.value; });
      });
      previewEl.querySelectorAll("[data-capture-submit]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const mode = btn.dataset.captureSubmit;
          if (mode === "single") {
            const check = analyzeCaptureInput(ui.captureRaw, store.getState().items);
            if (check.duplicate) {
              openReader(check.duplicate.id);
              return;
            }
            store.submitSingleUrl(ui.captureRaw, ui.captureNote);
            ui.captureRaw = "";
            ui.captureNote = "";
            ui.captureFeedback = "Queued single URL. Watch live progress below.";
            render();
          } else if (mode === "batch") {
            const res = store.submitBatch(ui.captureRaw, ui.captureNote);
            if (res.ok) {
              ui.captureRaw = res.rejected.map((l) => l.raw).join("\n");
              ui.captureFeedback = `Saved ${res.saved.length} link(s)${res.duplicates.length ? `, skipped ${res.duplicates.length} duplicate(s)` : ""}${res.rejected.length ? `. ${res.rejected.length} invalid line(s) remain editable above.` : "."}`;
              render();
            }
          } else if (mode === "social") {
            const res = store.submitSocialPost({
              text: ui.captureRaw,
              scope: ui.captureScope,
              destinationUrl: ui.captureDestUrl,
              attribution: ui.captureAttribution,
              coverage: ui.captureCoverage,
              privateNote: ui.captureNote,
            });
            if (res.ok) {
              ui.captureRaw = "";
              ui.captureNote = "";
              ui.captureFeedback = `Saved using scope "${res.scope}".`;
              render();
            }
          } else if (mode === "prose") {
            const res = store.submitPastedText({
              text: ui.captureRaw,
              title: ui.captureTitle,
              attribution: ui.captureAttribution,
              coverage: ui.captureCoverage,
              privateNote: ui.captureNote,
            });
            if (res.ok) {
              ui.captureRaw = "";
              ui.captureNote = "";
              ui.captureTitle = "";
              ui.captureFeedback = `Retained owner-supplied text (${res.item.coverage}).`;
              render();
            }
          }
        });
      });
    }

    function bindEvents() {
      root.querySelectorAll("[data-nav]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const target = btn.dataset.nav;
          const jump = btn.dataset.topicJump;
          ui.view = target;
          ui.readerItemId = null;
          render();
          if (jump) {
            requestAnimationFrame(() => {
              const el = document.getElementById(jump);
              if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
            });
          } else {
            window.scrollTo({ top: 0, behavior: "instant" });
          }
        });
      });

      const capToggle = root.querySelector("[data-toggle-capture]");
      if (capToggle) {
        capToggle.addEventListener("click", () => {
          if (ui.view !== "today") {
            ui.view = "today";
            render();
          }
          requestAnimationFrame(() => {
            const ta = root.querySelector("[data-ca-capture-input]");
            if (ta) {
              ta.scrollIntoView({ behavior: "smooth", block: "center" });
              ta.focus();
            }
          });
        });
      }

      root.querySelectorAll("[data-preset]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const preset = CAPTURE_PRESETS.find((p) => p.id === btn.dataset.preset);
          if (!preset) return;
          ui.captureRaw = preset.value;
          ui.captureFeedback = null;
          render();
          const ta = root.querySelector("[data-ca-capture-input]");
          if (ta) ta.focus();
        });
      });

      const capInput = root.querySelector("[data-ca-capture-input]");
      if (capInput) {
        capInput.addEventListener("input", () => {
          ui.captureRaw = capInput.value;
          ui.captureFeedback = null;
          const previewEl = root.querySelector("[data-ca-capture-preview]");
          if (previewEl) {
            previewEl.innerHTML = renderCapturePreview();
            bindCapturePreviewEvents();
          }
        });
      }

      const capNote = root.querySelector("[data-ca-capture-note]");
      if (capNote) {
        capNote.addEventListener("input", () => { ui.captureNote = capNote.value; });
      }

      const capClear = root.querySelector("[data-capture-clear]");
      if (capClear) {
        capClear.addEventListener("click", () => {
          ui.captureRaw = "";
          ui.captureFeedback = null;
          render();
        });
      }

      bindCapturePreviewEvents();
      bindAttentionEvents();

      root.querySelectorAll("[data-feedback]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const [id, val] = btn.dataset.feedback.split(":");
          store.giveFeedback(id, val);
          render();
        });
      });
      root.querySelectorAll("[data-dismiss]").forEach((btn) => {
        btn.addEventListener("click", () => {
          store.dismissFromToday(btn.dataset.dismiss);
          render();
        });
      });
      const restoreAll = root.querySelector("[data-restore-all]");
      if (restoreAll) {
        restoreAll.addEventListener("click", () => {
          store.getState().items.filter((i) => i.dismissed).forEach((i) => store.restoreToToday(i.id));
          render();
        });
      }

      const closeBtn = root.querySelector("[data-close-reader]");
      if (closeBtn) closeBtn.addEventListener("click", closeReader);

      root.querySelectorAll("[data-reader-tab]").forEach((btn) => {
        btn.addEventListener("click", () => {
          ui.readerTab = btn.dataset.readerTab;
          render();
        });
      });

      root.querySelectorAll("[data-spotlight]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const pid = Number(btn.dataset.spotlight);
          ui.spotlightPassageId = pid;
          const item = store.getItem(ui.readerItemId);
          const p = item && item.passages.find((x) => x.id === pid);
          const box = root.querySelector("[data-ca-margin-evidence]");
          if (box && p) {
            box.innerHTML = `
              <h3>Evidence Margin</h3>
              <blockquote class="ca-evidence-quote" style="animation:proto-flash-passage 0.8s ease">${esc(p.text)}</blockquote>
              <div style="display:flex;justify-content:space-between;align-items:center;font-family:var(--ca-mono);font-size:11px;color:var(--ca-ink-3)">
                <span>Passage #${p.id}</span>
                <button type="button" class="ca-cite-btn" data-jump-original="${p.id}">View in original →</button>
              </div>
            `;
            const jump = box.querySelector("[data-jump-original]");
            if (jump) jump.addEventListener("click", () => openReader(item.id, "original", p.id));
          }
        });
      });

      root.querySelectorAll("[data-jump-original]").forEach((btn) => {
        btn.addEventListener("click", () => {
          openReader(ui.readerItemId, "original", Number(btn.dataset.jumpOriginal));
        });
      });

      root.querySelectorAll("[data-rating]").forEach((inp) => {
        inp.addEventListener("input", () => {
          const [id, dim] = inp.dataset.rating.split(":");
          store.updateRating(id, dim, inp.value);
          const item = store.getItem(id);
          const vEl = root.querySelector(`[data-rating-val="${dim}"]`);
          const oEl = root.querySelector("[data-ca-overall-rating]");
          if (vEl && item) vEl.textContent = item.rating[dim].toFixed(1);
          if (oEl && item) oEl.textContent = item.rating.overall.toFixed(1);
        });
      });

      const noteEl = root.querySelector("[data-private-note]");
      if (noteEl) {
        noteEl.addEventListener("input", () => {
          store.savePrivateNote(noteEl.dataset.privateNote, noteEl.value);
        });
      }

      // Library
      const libQuery = root.querySelector("[data-lib-query]");
      if (libQuery) {
        libQuery.addEventListener("input", () => {
          const pos = libQuery.selectionStart;
          ui.libQuery = libQuery.value;
          render();
          const next = root.querySelector("[data-lib-query]");
          if (next) {
            next.focus();
            next.setSelectionRange(pos, pos);
          }
        });
      }
      root.querySelectorAll("[data-lib-filter]").forEach((sel) => {
        sel.addEventListener("change", () => {
          ui[sel.dataset.libFilter] = sel.value;
          render();
        });
      });

      // Engine
      const togAnalysis = root.querySelector("[data-toggle-analysis]");
      if (togAnalysis) togAnalysis.addEventListener("click", () => { store.toggleAnalysis(); render(); });
      root.querySelectorAll("[data-select-provider]").forEach((btn) => {
        btn.addEventListener("click", () => { store.selectProvider(btn.dataset.selectProvider); render(); });
      });
      root.querySelectorAll("[data-toggle-conn]").forEach((btn) => {
        btn.addEventListener("click", () => { store.toggleConnection(btn.dataset.toggleConn); render(); });
      });
      root.querySelectorAll("[data-toggle-consent]").forEach((btn) => {
        btn.addEventListener("click", () => { store.toggleConsent(btn.dataset.toggleConsent); render(); });
      });
      root.querySelectorAll("[data-select-model]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const [provId, slug] = btn.dataset.selectModel.split(":");
          if (store.getState().engine.provider !== provId) store.selectProvider(provId);
          store.selectModel(slug);
          render();
        });
      });
      const refBtn = root.querySelector("[data-refresh-models]");
      if (refBtn) refBtn.addEventListener("click", () => { store.refreshModels(); render(); });
      const depthSel = root.querySelector("[data-eng-depth]");
      if (depthSel) depthSel.addEventListener("change", () => { store.setDepth(depthSel.value); render(); });
      const budgetSel = root.querySelector("[data-eng-budget]");
      if (budgetSel) budgetSel.addEventListener("change", () => { store.setBudget(budgetSel.value); render(); });
      root.querySelectorAll("[data-policy]").forEach((btn) => {
        btn.addEventListener("click", () => { store.toggleCapturePolicy(btn.dataset.policy); render(); });
      });
      root.querySelectorAll("[data-revoke-host]").forEach((btn) => {
        btn.addEventListener("click", () => { store.revokeHost(btn.dataset.revokeHost); render(); });
      });
    }

    function onKeyDown(e) {
      const target = e.target;
      const editing = target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.tagName === "SELECT" || target.isContentEditable);
      if (editing || e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "c" || e.key === "C") {
        e.preventDefault();
        if (ui.view !== "today") {
          ui.view = "today";
          render();
        }
        requestAnimationFrame(() => {
          const ta = root.querySelector("[data-ca-capture-input]");
          if (ta) ta.focus();
        });
      } else if (e.key === "Escape" && ui.view === "reader") {
        closeReader();
      }
    }

    const unsub = store.subscribe((kind) => {
      if (kind === "tick") updateLiveOnly();
      else if (kind === "engine" || kind === "reset") render();
    });

    document.addEventListener("keydown", onKeyDown);
    render();

    return {
      onReset: () => { ui.view = "today"; ui.readerItemId = null; render(); },
      destroy: () => {
        unsub();
        document.removeEventListener("keydown", onKeyDown);
      },
    };
  };
})();
