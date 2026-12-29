/* Variant router, floating bottom switcher (R2 / R1), live worker clock, and Study Guide overlay. */
(function () {
  "use strict";

  const ROUNDS = {
    R2: [
      { key: "R2-A", short: "A", name: "Wiki Prism", tagline: "C's simplicity + 3-col Wikipedia Reader + Folder-Tree Library (1,000 items) + full Engine" },
      { key: "R2-B", short: "B", name: "Clean Desk", tagline: "B's precision + zero sidebar + 1-col Wikipedia Reader w/ inline quotes + Cluster Library" },
      { key: "R2-C", short: "C", name: "Atlas Wiki", tagline: "Warm editorial Wikipedia + Related rail + 3-mode Explorer (Shelves / Table / Map)" },
    ],
    R1: [
      { key: "A", short: "A", name: "Archive", tagline: "Round 1 · Editorial Dark Archive · Serif reader + Evidence Margin" },
      { key: "B", short: "B", name: "Instrument", tagline: "Round 1 · Precision Split Desk · Collapsible rail + persistent list" },
      { key: "C", short: "C", name: "Prism", tagline: "Round 1 · Spatial Faceted Holocron · Stacked horizontal panes" },
    ],
  };

  const ALL_VARIANTS = [...ROUNDS.R2, ...ROUNDS.R1];
  const appEl = document.getElementById("app");
  const switcherEl = document.getElementById("proto-switcher");

  const stores = {};
  let activeVariant = null;
  let activeController = null;
  let guideOpen = false;
  let guideEl = null;

  function roundForVariant(key) {
    return key && key.startsWith("R2-") ? "R2" : "R1";
  }

  function getVariantFromUrl() {
    const params = new URLSearchParams(window.location.search);
    const raw = (params.get("variant") || "R2-A").toUpperCase();
    return ALL_VARIANTS.some((x) => x.key === raw) ? raw : "R2-A";
  }

  function setVariantInUrl(key) {
    const url = new URL(window.location.href);
    url.searchParams.set("variant", key);
    window.history.replaceState({}, "", url.toString());
  }

  function getStore(key) {
    if (!stores[key]) {
      stores[key] = window.HolocronEngine.createStore(key);
    }
    return stores[key];
  }

  function renderToast(toast) {
    let el = document.querySelector(".proto-toast");
    if (!toast) {
      if (el) el.remove();
      return;
    }
    if (!el) {
      el = document.createElement("div");
      el.className = "proto-toast";
      el.setAttribute("role", "status");
      el.setAttribute("aria-live", "polite");
      document.body.appendChild(el);
    }
    el.className = `proto-toast is-${toast.tone || "default"}`;
    el.textContent = toast.message;
  }

  function renderGuide() {
    if (!guideOpen) {
      if (guideEl) { guideEl.remove(); guideEl = null; }
      return;
    }
    if (guideEl) return;
    guideEl = document.createElement("div");
    guideEl.className = "ps-guide-backdrop";
    guideEl.innerHTML = `
      <div class="ps-guide-dialog" role="dialog" aria-modal="true" aria-labelledby="ps-guide-title">
        <div class="ps-guide-head">
          <div>
            <h2 id="ps-guide-title">Holocron UX/UI Rethink · Round 2 Hybrids (#87)</h2>
            <p class="ps-guide-sub">Combining C’s simplicity and Knowledge Map with B’s full Engine usability, plus Wikipedia-style reading and a 1,000-item scalable Library.</p>
          </div>
          <button type="button" class="ps-guide-close" data-guide-close>Close (Esc)</button>
        </div>
        <div class="ps-guide-grid">
          <div class="ps-guide-col">
            <h3>R2-A · Wiki Prism</h3>
            <p>No sidebar. Classic 3-column Wikipedia Reader (TOC · 70ch doc with [1] jumps &amp; ↩ return · Infobox), Domain→Topic Folder Tree Library, Map, and full Engine.</p>
          </div>
          <div class="ps-guide-col">
            <h3>R2-B · Clean Desk</h3>
            <p>Crisp B slate with zero sidebar. Single-column Wikipedia Reader with sticky section bar and inline expandable [1] quote callouts, plus Cluster Ribbon / Group-By Library.</p>
          </div>
          <div class="ps-guide-col">
            <h3>R2-C · Atlas Wiki</h3>
            <p>Warm editorial Wikipedia titles + clean sans body. 2-column Reader with Related Sources rail, and a unified 3-mode Explorer (Topic Shelves / Table / Map).</p>
          </div>
        </div>
        <ol class="ps-guide-list">
          <li><strong>Test Wikipedia reading:</strong> Open <em>Test-Time Compute Scaling</em> in R2-A, R2-B, and R2-C. Notice calm full-page flow and click <code>[3]</code> or <code>[6]</code> citations to inspect exact passages with zero sliding panels.</li>
          <li><strong>Test 1,000-item scale:</strong> Open <strong>Library / Explorer</strong> and click <strong>Preview 1,000-item scale</strong>. Compare Folder Tree (R2-A), Cluster Ribbon + Group-By (R2-B), and Topic Shelves / Table / Map (R2-C).</li>
          <li><strong>Open full Engine settings:</strong> Check ChatGPT vs. Antigravity CLI, refresh models, adjust schedule hours, workload cap, personal capture policy, and honest usage ledger.</li>
          <li><strong>Compare with Round 1:</strong> Toggle <strong>R1</strong> in the bottom bar anytime to revisit Archive, Instrument, and Prism.</li>
        </ol>
        <p class="ps-guide-note">All data is synthetic and in-memory only. Zero live inference calls or production changes.</p>
      </div>
    `;
    guideEl.addEventListener("click", (e) => {
      if (e.target === guideEl || e.target.closest("[data-guide-close]")) {
        guideOpen = false;
        renderGuide();
      }
    });
    document.body.appendChild(guideEl);
  }

  function renderSwitcher() {
    const r = roundForVariant(activeVariant);
    const list = ROUNDS[r];
    const idx = list.findIndex((v) => v.key === activeVariant);

    const pills = list.map((v) => `
      <button type="button" class="ps-pill ${v.key === activeVariant ? "is-active" : ""}" data-ps-variant="${v.key}" title="${v.tagline}">
        <span class="ps-key">${v.short}</span><span class="ps-name">${v.name}</span>
      </button>
    `).join("");

    switcherEl.innerHTML = `
      <div class="ps-round-toggle" role="group" aria-label="Prototype round">
        <button type="button" class="ps-round-btn ${r === "R2" ? "is-active" : ""}" data-ps-round="R2">R2</button>
        <button type="button" class="ps-round-btn ${r === "R1" ? "is-active" : ""}" data-ps-round="R1">R1</button>
      </div>
      <span class="ps-divider" aria-hidden="true"></span>
      <button type="button" class="ps-arrow" data-ps-step="-1" aria-label="Previous concept" title="Previous (←)">←</button>
      <div class="ps-variants">${pills}</div>
      <button type="button" class="ps-arrow" data-ps-step="1" aria-label="Next concept" title="Next (→)">→</button>
      <span class="ps-divider" aria-hidden="true"></span>
      <button type="button" class="ps-action" data-ps-reset title="Reset dataset">↺ <span class="ps-action-label">Reset</span></button>
      <button type="button" class="ps-action" data-ps-guide title="Open guide">? <span class="ps-action-label">Guide</span></button>
    `;

    switcherEl.querySelectorAll("[data-ps-round]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = btn.dataset.psRound;
        mountVariant(target === "R2" ? "R2-A" : "A");
      });
    });
    switcherEl.querySelectorAll("[data-ps-variant]").forEach((btn) => {
      btn.addEventListener("click", () => mountVariant(btn.dataset.psVariant));
    });
    switcherEl.querySelectorAll("[data-ps-step]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const delta = Number(btn.dataset.psStep);
        const next = list[(idx + delta + list.length) % list.length];
        mountVariant(next.key);
      });
    });
    switcherEl.querySelector("[data-ps-reset]").addEventListener("click", () => {
      getStore(activeVariant).reset();
      if (activeController && activeController.onReset) activeController.onReset();
    });
    switcherEl.querySelector("[data-ps-guide]").addEventListener("click", () => {
      guideOpen = !guideOpen;
      renderGuide();
    });
  }

  let toastUnsub = null;

  function mountVariant(key) {
    if (!ALL_VARIANTS.some((v) => v.key === key)) key = "R2-A";
    if (activeController && activeController.destroy) {
      activeController.destroy();
      activeController = null;
    }
    if (toastUnsub) { toastUnsub(); toastUnsub = null; }

    activeVariant = key;
    setVariantInUrl(key);
    appEl.dataset.variant = key;
    appEl.innerHTML = "";
    renderToast(null);

    const store = getStore(key);
    toastUnsub = store.subscribe((kind, detail) => {
      if (kind === "toast") renderToast(detail);
    });

    const mountFn = window.HolocronConcepts && window.HolocronConcepts[key];
    if (typeof mountFn === "function") {
      activeController = mountFn(appEl, store);
    } else {
      appEl.innerHTML = `<div style="padding:40px">Missing concept renderer: ${key}</div>`;
    }

    const meta = ALL_VARIANTS.find((v) => v.key === key);
    document.title = `Holocron · ${meta.name} (${meta.key}) — Prototype #87`;
    renderSwitcher();
    window.scrollTo({ top: 0, behavior: "instant" });
  }

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && guideOpen) { guideOpen = false; renderGuide(); return; }
    const target = e.target;
    const isEditing =
      target &&
      (target.tagName === "INPUT" ||
        target.tagName === "TEXTAREA" ||
        target.tagName === "SELECT" ||
        target.isContentEditable);
    if (isEditing || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      const list = ROUNDS[roundForVariant(activeVariant)];
      const idx = list.findIndex((v) => v.key === activeVariant);
      const delta = e.key === "ArrowRight" ? 1 : -1;
      const next = list[(idx + delta + list.length) % list.length];
      mountVariant(next.key);
    }
  });

  setInterval(() => {
    if (activeVariant && !document.hidden) {
      getStore(activeVariant).tick();
    }
  }, 1600);

  mountVariant(getVariantFromUrl());
})();
