/* Variant router, floating bottom switcher, live worker clock, and Study Guide overlay. */
(function () {
  "use strict";

  const VARIANTS = [
    { key: "A", name: "Archive", tagline: "Editorial Dark Archive · Full-page serif reader + evidence margin" },
    { key: "B", name: "Instrument", tagline: "Precision Split Desk · Persistent list + native full-height canvas" },
    { key: "C", name: "Prism", tagline: "Spatial Faceted Holocron · Omni-Lens + horizontally stacked panes" },
  ];

  const appEl = document.getElementById("app");
  const switcherEl = document.getElementById("proto-switcher");

  const stores = {};
  let activeVariant = null;
  let activeController = null;
  let guideOpen = false;
  let guideEl = null;

  function getVariantFromUrl() {
    const params = new URLSearchParams(window.location.search);
    const v = (params.get("variant") || "A").toUpperCase();
    return VARIANTS.some((x) => x.key === v) ? v : "A";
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
      if (guideEl) {
        guideEl.remove();
        guideEl = null;
      }
      return;
    }
    if (guideEl) return;
    guideEl = document.createElement("div");
    guideEl.className = "ps-guide-backdrop";
    guideEl.innerHTML = `
      <div class="ps-guide-dialog" role="dialog" aria-modal="true" aria-labelledby="ps-guide-title">
        <div class="ps-guide-head">
          <div>
            <h2 id="ps-guide-title">Holocron UX/UI Rethink · Issue #87</h2>
            <p class="ps-guide-sub">Three independent, synthetic prototypes — zero live inference, zero production edits.</p>
          </div>
          <button type="button" class="ps-guide-close" data-guide-close>Close (Esc)</button>
        </div>
        <div class="ps-guide-grid">
          <div class="ps-guide-col">
            <h3>A · Archive</h3>
            <p>Editorial calm for deliberate reading. Top masthead, serif full-page reader, quiet right-hand Evidence Margin that illuminates citations in place without any overlay drawer.</p>
          </div>
          <div class="ps-guide-col">
            <h3>B · Instrument</h3>
            <p>High-density precision split desk. Slim collapsible rail, persistent index beside a full-height native reader / recovery canvas, J/K triage, Focus toggle, and structured Engine console.</p>
          </div>
          <div class="ps-guide-col">
            <h3>C · Prism</h3>
            <p>Spatial faceted departure. No sidebar — centered Omni-Lens morphs between search &amp; universal capture, and reading unfolds as horizontally stacked panes (Source → Original → Topic).</p>
          </div>
        </div>
        <ol class="ps-guide-list">
          <li><strong>Watch live updates (#84):</strong> Source item <em>Memory-Safe Parsers</em> starts at 46% analyzing and completes automatically within ~6 seconds.</li>
          <li><strong>Recover an oversized article (#85):</strong> Open <em>Incremental Static Analysis</em> (hit 512 KB limit) and approve the <strong>one-time 4 MB download</strong> — notice global defaults stay 512 KB and extraction caps separately at 40k chars.</li>
          <li><strong>Universal &amp; social capture (#83, #88, #89):</strong> Use the 1-click presets (<em>Mixed batch</em>, <em>LinkedIn post w/ links</em>, <em>Plain excerpt</em>) to verify per-line triage and explicit <em>Article / Post / Both</em> scope.</li>
          <li><strong>Read &amp; verify citations (#87):</strong> Open <em>Test-Time Compute Scaling</em>, switch Brief / Detailed / Takeaways / Original, and click any citation to jump straight to its passage.</li>
          <li><strong>Explore disagreement:</strong> Open <em>AI Economics &amp; Capex</em> in Atlas / Knowledge / Constellation to inspect the Brookings (full) vs. NBER (abstract-only) disagreement.</li>
          <li><strong>Switch Engine providers (#86, #90):</strong> Visit Engine, toggle between <strong>ChatGPT</strong> (measured tokens) and <strong>Antigravity CLI</strong> (isolated, local estimate), refresh models, and pause/resume.</li>
        </ol>
        <p class="ps-guide-note">Tip: Use <strong>←</strong> / <strong>→</strong> arrow keys (when not typing) to cycle concepts. Each variant keeps its own in-memory state; click <strong>Reset</strong> to restore the starting dataset.</p>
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
    const idx = VARIANTS.findIndex((v) => v.key === activeVariant);
    const pills = VARIANTS.map((v) => `
      <button type="button" class="ps-pill ${v.key === activeVariant ? "is-active" : ""}" data-ps-variant="${v.key}" title="${v.tagline}">
        <span class="ps-key">${v.key}</span><span class="ps-name">${v.name}</span>
      </button>
    `).join("");

    switcherEl.innerHTML = `
      <span class="ps-badge">Proto</span>
      <button type="button" class="ps-arrow" data-ps-step="-1" aria-label="Previous concept" title="Previous (←)">←</button>
      <div class="ps-variants">${pills}</div>
      <button type="button" class="ps-arrow" data-ps-step="1" aria-label="Next concept" title="Next (→)">→</button>
      <span class="ps-divider" aria-hidden="true"></span>
      <button type="button" class="ps-action" data-ps-reset title="Reset this concept's synthetic dataset">↺ <span class="ps-action-label">Reset</span></button>
      <button type="button" class="ps-action" data-ps-guide title="Open design hypotheses & try-it checklist">? <span class="ps-action-label">Guide</span></button>
    `;

    switcherEl.querySelectorAll("[data-ps-variant]").forEach((btn) => {
      btn.addEventListener("click", () => mountVariant(btn.dataset.psVariant));
    });
    switcherEl.querySelectorAll("[data-ps-step]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const delta = Number(btn.dataset.psStep);
        const next = VARIANTS[(idx + delta + VARIANTS.length) % VARIANTS.length];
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
    if (!VARIANTS.some((v) => v.key === key)) key = "A";
    if (activeController && activeController.destroy) {
      activeController.destroy();
      activeController = null;
    }
    if (toastUnsub) {
      toastUnsub();
      toastUnsub = null;
    }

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

    document.title = `Holocron · ${VARIANTS.find((v) => v.key === key).name} (${key}) — Prototype #87`;
    renderSwitcher();
    window.scrollTo({ top: 0, behavior: "instant" });
  }

  // Global keyboard switching (ignored inside inputs/textareas/selects/contenteditable)
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && guideOpen) {
      guideOpen = false;
      renderGuide();
      return;
    }
    const target = e.target;
    const isEditing =
      target &&
      (target.tagName === "INPUT" ||
        target.tagName === "TEXTAREA" ||
        target.tagName === "SELECT" ||
        target.isContentEditable);
    if (isEditing || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      const idx = VARIANTS.findIndex((v) => v.key === activeVariant);
      const delta = e.key === "ArrowRight" ? 1 : -1;
      const next = VARIANTS[(idx + delta + VARIANTS.length) % VARIANTS.length];
      mountVariant(next.key);
    }
  });

  // Live background worker ticks every 1.6s for the active variant
  setInterval(() => {
    if (activeVariant && !document.hidden) {
      getStore(activeVariant).tick();
    }
  }, 1600);

  // Initial mount
  mountVariant(getVariantFromUrl());
})();
