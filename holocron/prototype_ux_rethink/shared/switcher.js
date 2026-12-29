/* Variant router, floating bottom switcher (R2 / R1), live worker clock, and Study Guide overlay. */
(function () {
  "use strict";

  const ROUNDS = {
    R3: [
      { key: "R3-A", short: "A", name: "Wiki Prism", tagline: "Round 3 · Mark Read & Archive + zero-glitch ticks + full Needs Fix recovery + 2-button Capture/Advanced + upgraded Map" },
      { key: "R3-B", short: "B", name: "Clean Desk", tagline: "Round 3 · Minimalist slate + 1-col Wikipedia Reader + Mark Read & Archive + zero-glitch ticks + upgraded Map" },
    ],
    R2: [
      { key: "R2-A", short: "A", name: "Wiki Prism", tagline: "Round 2 · C's simplicity + 3-col Wikipedia Reader + Folder-Tree Library (1,000 items) + full Engine" },
      { key: "R2-B", short: "B", name: "Clean Desk", tagline: "Round 2 · B's precision + zero sidebar + 1-col Wikipedia Reader w/ inline quotes + Cluster Library" },
      { key: "R2-C", short: "C", name: "Atlas Wiki", tagline: "Round 2 · Warm editorial Wikipedia + Related rail + 3-mode Explorer (Shelves / Table / Map)" },
    ],
    R1: [
      { key: "A", short: "A", name: "Archive", tagline: "Round 1 · Editorial Dark Archive · Serif reader + Evidence Margin" },
      { key: "B", short: "B", name: "Instrument", tagline: "Round 1 · Precision Split Desk · Collapsible rail + persistent list" },
      { key: "C", short: "C", name: "Prism", tagline: "Round 1 · Spatial Faceted Holocron · Stacked horizontal panes" },
    ],
  };

  const ALL_VARIANTS = [...ROUNDS.R3, ...ROUNDS.R2, ...ROUNDS.R1];
  const appEl = document.getElementById("app");
  const switcherEl = document.getElementById("proto-switcher");

  const stores = {};
  let activeVariant = null;
  let activeController = null;
  let guideOpen = false;
  let guideEl = null;

  function roundForVariant(key) {
    if (key && key.startsWith("R3-")) return "R3";
    if (key && key.startsWith("R2-")) return "R2";
    return "R1";
  }

  function getVariantFromUrl() {
    const params = new URLSearchParams(window.location.search);
    const raw = (params.get("variant") || "R3-A").toUpperCase();
    return ALL_VARIANTS.some((x) => x.key === raw) ? raw : "R3-A";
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
    el.innerHTML = "";
    const msg = document.createElement("span");
    msg.className = "proto-toast-msg";
    msg.textContent = toast.message;
    el.appendChild(msg);
    if (toast.action && typeof toast.action.onClick === "function") {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "proto-toast-btn";
      btn.textContent = toast.action.label || "Undo";
      btn.addEventListener("click", () => {
        toast.action.onClick();
        renderToast(null);
      });
      el.appendChild(btn);
    }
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
            <h2 id="ps-guide-title">Holocron UX/UI Rethink · Round 3 Polish (#87)</h2>
            <p class="ps-guide-sub">Refining Wiki Prism (R3-A) and Clean Desk (R3-B) with Mark Read + Archive, glitch-free live updates, complete Needs Fix recovery, natural 2-button Capture / Advanced bar, and an upgraded Knowledge Map.</p>
          </div>
          <button type="button" class="ps-guide-close" data-guide-close>Close (Esc)</button>
        </div>
        <div class="ps-guide-grid" style="grid-template-columns:repeat(2,1fr)">
          <div class="ps-guide-col">
            <h3>R3-A · Wiki Prism (Recommended)</h3>
            <p>No sidebar. 3-column Wikipedia Reader (sticky TOC · 70ch doc w/ [1] jumps &amp; ↩ Return · Infobox with live sliders), Domain→Topic Folder Tree Library (1,000 items), full Needs Fix recovery, upgraded Map, and full Engine.</p>
          </div>
          <div class="ps-guide-col">
            <h3>R3-B · Clean Desk (Minimalist)</h3>
            <p>Crisp slate with zero sidebar. Single-column Wikipedia Reader with sticky section bar &amp; inline [1] quote callouts, Cluster Ribbon + Group-By Library with List | Map switch, and J/K/Enter Today triage.</p>
          </div>
        </div>
        <ol class="ps-guide-list">
          <li><strong>Mark Read &amp; Archive:</strong> On Today, click <strong>✓ Mark read</strong> or <strong>Dismiss</strong>. Either triggers an <strong>Undo</strong> toast and moves the item into the <strong>Archive</strong> tab where you can filter and restore anytime.</li>
          <li><strong>Natural 2-button Capture bar:</strong> Focus the top input — zero popup! Paste a single URL and hit <strong>Capture</strong> (or Enter) to save silently. Type words to search. Click <strong>Advanced</strong> (or paste a batch / LinkedIn post) for full options.</li>
          <li><strong>Complete Needs Fix recovery:</strong> Check <em>Needs Fix</em> on Today or click either blocked item to see the original external link (<code>Open original ↗</code> / <code>Open LinkedIn post ↗</code>), 4 MB one-time override, manual text paste, and social unblock helper.</li>
          <li><strong>Zero-glitch live updates:</strong> Watch the background queue item advance in real time — progress bars animate smoothly in place with zero full-page flicker.</li>
          <li><strong>Upgraded Knowledge Map:</strong> Explore 4 domain quadrants, curved Bezier edges, active-node focus dimming, pill-backed labels, and a structured Inspector with clickable neighbors.</li>
        </ol>
        <p class="ps-guide-note">Toggle <strong>R2</strong> or <strong>R1</strong> in the bottom bar anytime to compare earlier rounds. All data is synthetic and in-memory only.</p>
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
        <button type="button" class="ps-round-btn ${r === "R3" ? "is-active" : ""}" data-ps-round="R3">R3</button>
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
        mountVariant(target === "R3" ? "R3-A" : target === "R2" ? "R2-A" : "A");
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
    if (!ALL_VARIANTS.some((v) => v.key === key)) key = "R3-A";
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
