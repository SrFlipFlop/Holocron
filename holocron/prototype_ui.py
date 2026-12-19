"""THROWAWAY UI PROTOTYPE (Round 3 — Unified B + C + A Hybrid) — do not merge into production routes.

Plan: Combine the owner's chosen elements into one unified Holocron UI (C's familiar
organized sidebar + A's always-visible instant URL drop bar + inline 5s unblock without
extra page navigation + B's clean full-width Bento card grid + uncluttered Mobile bottom
tab bar and floating '+' capture sheet), comparing 2 reader presentations (Slide-Over vs
Centered Focus Reader) via ?variant=1|2 and the floating bottom bar on /prototype.

Run with:
    python3 -m holocron.prototype_ui
"""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

PROTOTYPE_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>Holocron · Unified Hybrid Prototype (B + C + A)</title>
<style>
:root {
  --bg: #090b10;
  --bg-elev: #0e121a;
  --surface: #131823;
  --surface-2: #19202e;
  --surface-hover: #1b2333;
  --border: rgba(255, 255, 255, 0.08);
  --border-strong: rgba(255, 255, 255, 0.15);
  --ink: #f3f5f9;
  --ink-2: #a5b0c4;
  --ink-3: #6c778e;
  --kyber: #4cc9f0;
  --kyber-soft: rgba(76, 201, 240, 0.12);
  --kyber-ring: rgba(76, 201, 240, 0.34);
  --gold: #e6b84c;
  --gold-soft: rgba(230, 184, 76, 0.13);
  --gold-ring: rgba(230, 184, 76, 0.36);
  --ok: #34d399;
  --ok-soft: rgba(52, 211, 153, 0.13);
  --font: -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", Roboto, sans-serif;
}

*, *::before, *::after { box-sizing: border-box; }
html, body {
  margin: 0;
  padding: 0;
  min-height: 100%;
  background: var(--bg);
  color: var(--ink);
  font: 14px/1.55 var(--font);
  -webkit-font-smoothing: antialiased;
  font-variant-numeric: tabular-nums;
}
button, input, textarea, select { font: inherit; color: inherit; }
button { cursor: pointer; }
a { color: inherit; }
h1, h2, h3, h4 { letter-spacing: -0.025em; margin: 0; font-weight: 600; }

body::before {
  content: "";
  position: fixed;
  inset: 0 0 auto 0;
  height: 360px;
  background:
    radial-gradient(640px 250px at 26% -20%, rgba(76, 201, 240, 0.09), transparent 70%),
    radial-gradient(500px 220px at 82% -25%, rgba(230, 184, 76, 0.06), transparent 70%);
  pointer-events: none;
  z-index: 0;
}

/* ============================================================================
   PHONE PREVIEW FRAME
   ============================================================================ */
body.phone-preview {
  background: #050608;
  display: flex;
  align-items: flex-start;
  justify-content: center;
  padding: 20px 16px 86px;
}
body.phone-preview #viewport {
  width: 393px;
  height: 780px;
  border-radius: 38px;
  border: 8px solid #1d222e;
  box-shadow: 0 30px 90px rgba(0, 0, 0, 0.72), 0 0 0 1px rgba(255,255,255,0.12);
  overflow: hidden;
  position: relative;
  background: var(--bg);
  transform: translateZ(0);
}
body:not(.phone-preview) #viewport {
  width: 100%;
  min-height: 100vh;
  position: relative;
  z-index: 1;
}

/* ============================================================================
   FLOATING PROTOTYPE SWITCHER BAR
   ============================================================================ */
#proto-switcher {
  position: fixed;
  left: 50%;
  bottom: 14px;
  transform: translateX(-50%);
  z-index: 9999;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 8px;
  border-radius: 999px;
  background: rgba(15, 17, 23, 0.94);
  backdrop-filter: blur(14px);
  color: #f4f4f5;
  border: 1px solid rgba(255, 255, 255, 0.18);
  box-shadow: 0 14px 40px rgba(0, 0, 0, 0.55);
  font: 600 12px/1 var(--font);
  user-select: none;
  max-width: calc(100vw - 20px);
}
#proto-switcher .ps-tag {
  font-size: 9px;
  letter-spacing: 0.1em;
  text-transform: uppercase;
  padding: 4px 7px;
  border-radius: 999px;
  background: var(--kyber);
  color: #06131c;
  font-weight: 800;
}
#proto-switcher .ps-btn {
  width: 26px;
  height: 26px;
  border-radius: 999px;
  border: 1px solid rgba(255,255,255,0.14);
  background: rgba(255,255,255,0.07);
  color: #fff;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 0;
}
#proto-switcher .ps-btn:hover { background: rgba(255,255,255,0.18); }
#proto-switcher .ps-label { padding: 0 6px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
#proto-switcher .ps-sep { width: 1px; height: 16px; background: rgba(255,255,255,0.14); margin: 0 2px; }
#proto-switcher .ps-mode {
  border: 1px solid rgba(255,255,255,0.14);
  background: transparent;
  color: #a1a1aa;
  border-radius: 999px;
  padding: 5px 9px;
  font-size: 11px;
  font-weight: 600;
}
#proto-switcher .ps-mode.active { background: #fff; color: #090b10; border-color: #fff; }
#proto-switcher .ps-reset {
  border: 0;
  background: transparent;
  color: #94a3b8;
  font-size: 11px;
  padding: 4px 7px;
  border-radius: 999px;
}
#proto-switcher .ps-reset:hover { color: #fff; background: rgba(255,255,255,0.1); }
body:has(.overlay) #proto-switcher { display: none; }
@media (max-width: 860px) {
  #proto-switcher { bottom: 76px; left: 12px; transform: none; }
  #proto-switcher > :not(.ps-reset) { display: none !important; }
}

#proto-toast {
  position: fixed;
  top: 16px;
  right: 16px;
  z-index: 9998;
  background: #171c28;
  color: var(--ink);
  border: 1px solid var(--border-strong);
  padding: 10px 14px;
  border-radius: 12px;
  font-size: 13px;
  font-weight: 500;
  box-shadow: 0 14px 36px rgba(0, 0, 0, 0.48);
  opacity: 0;
  transform: translateY(-8px);
  pointer-events: none;
  transition: opacity 0.16s ease, transform 0.16s ease;
  max-width: 320px;
}
#proto-toast.show { opacity: 1; transform: translateY(0); }

/* ============================================================================
   PRIMITIVES
   ============================================================================ */
.holo-mark { width: 24px; height: 24px; flex: 0 0 auto; display: inline-flex; align-items: center; justify-content: center; }
.holo-mark.spin .hm-outer { animation: spin 16s linear infinite; transform-origin: 12px 12px; }
@keyframes spin { to { transform: rotate(360deg); } }

.dot { width: 7px; height: 7px; border-radius: 50%; display: inline-block; flex: 0 0 auto; }
.dot.ready { background: var(--ok); }
.dot.blocked { background: var(--gold); box-shadow: 0 0 8px rgba(230, 184, 76, 0.7); }
.dot.working { background: var(--kyber); box-shadow: 0 0 8px rgba(76, 201, 240, 0.7); }
.dot.paused { background: var(--gold); }

.pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11px;
  font-weight: 600;
  padding: 3px 8px;
  border-radius: 999px;
  white-space: nowrap;
}
.pill.ready { background: var(--ok-soft); color: #6ee7b7; }
.pill.blocked { background: var(--gold-soft); color: #f6d57a; }
.pill.working { background: var(--kyber-soft); color: #8ce0fa; }
.pill.neutral { background: rgba(255,255,255,0.06); color: var(--ink-2); }

.btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  border-radius: 9px;
  border: 1px solid var(--border-strong);
  background: var(--surface-2);
  color: var(--ink);
  padding: 8px 13px;
  font-size: 13px;
  font-weight: 500;
  text-decoration: none;
  transition: background 0.13s ease, border-color 0.13s ease, filter 0.13s ease;
}
.btn:hover { background: #222b3d; border-color: rgba(255,255,255,0.24); }
.btn.primary { background: linear-gradient(135deg, #56ccf2, #38bdf8); color: #06131c; border-color: transparent; font-weight: 650; }
.btn.primary:hover { filter: brightness(1.07); }
.btn.gold { background: linear-gradient(135deg, #f2c95c, #e0a932); color: #161002; border-color: transparent; font-weight: 650; }
.btn.gold:hover { filter: brightness(1.07); }
.btn.ghost { background: transparent; border-color: transparent; color: var(--ink-2); }
.btn.ghost:hover { background: rgba(255,255,255,0.06); color: var(--ink); }
.btn.sm { padding: 5px 10px; font-size: 12px; border-radius: 7px; }
.muted { color: var(--ink-3); font-size: 12.5px; }

/* ============================================================================
   UNIFIED DESKTOP LAYOUT (C's Familiar Sidebar + A's Instant Drop + B's Bento)
   ============================================================================ */
.app-layout {
  display: grid;
  grid-template-columns: 236px minmax(0, 1fr);
  min-height: 100vh;
  transition: grid-template-columns 0.18s ease;
}
.app-layout.collapsed {
  grid-template-columns: 64px minmax(0, 1fr);
}
.sidebar {
  background: var(--bg-elev);
  border-right: 1px solid var(--border);
  padding: 16px 12px 76px;
  display: flex;
  flex-direction: column;
  position: sticky;
  top: 0;
  height: 100vh;
  overflow: hidden;
}
.app-layout.collapsed .sidebar {
  padding: 16px 10px 76px;
  align-items: center;
}
.brand-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 4px 6px 18px 10px;
  width: 100%;
}
.app-layout.collapsed .brand-row {
  flex-direction: column;
  padding: 4px 0 14px;
  gap: 10px;
}
.collapse-btn {
  width: 28px;
  height: 28px;
  border-radius: 8px;
  border: 1px solid var(--border);
  background: transparent;
  color: var(--ink-3);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 13px;
  flex: 0 0 auto;
}
.collapse-btn:hover { background: rgba(255,255,255,0.06); color: var(--ink); border-color: var(--border-strong); }
.app-layout.collapsed .side-label,
.app-layout.collapsed .side-group,
.app-layout.collapsed .side-topics,
.app-layout.collapsed .side-count,
.app-layout.collapsed .engine-text { display: none; }
.app-layout.collapsed .side-btn {
  width: 42px;
  height: 42px;
  padding: 0;
  justify-content: center;
  position: relative;
}
.app-layout.collapsed .engine-card {
  width: 42px;
  height: 42px;
  padding: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  position: relative;
}
.brand-name { font-size: 15.5px; font-weight: 700; letter-spacing: -0.01em; }
.side-group {
  font-size: 10.5px;
  text-transform: uppercase;
  letter-spacing: 0.1em;
  color: var(--ink-3);
  padding: 14px 10px 6px;
  font-weight: 700;
}
.side-btn {
  width: 100%;
  border: 1px solid transparent;
  background: transparent;
  color: var(--ink-2);
  padding: 8px 10px;
  border-radius: 9px;
  font-size: 13.5px;
  font-weight: 500;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  text-align: left;
  margin-bottom: 2px;
  transition: background 0.12s ease, color 0.12s ease;
}
.side-btn:hover { background: rgba(255,255,255,0.05); color: var(--ink); }
.side-btn.active {
  background: var(--surface-2);
  border-color: var(--border-strong);
  color: var(--ink);
}
.side-btn-left { display: inline-flex; align-items: center; gap: 9px; min-width: 0; }
.side-btn-left svg { opacity: 0.8; flex: 0 0 auto; }
.side-btn.active .side-btn-left svg { color: var(--kyber); opacity: 1; }

.engine-card {
  margin-top: auto;
  width: 100%;
  text-align: left;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 12px 13px;
  transition: border-color 0.14s ease, background 0.14s ease;
}
.engine-card:hover { border-color: var(--kyber-ring); background: var(--surface-hover); }

.main-area {
  min-width: 0;
  display: flex;
  flex-direction: column;
}

/* Sticky Top Instant-Drop Bar (A's best feature, zero modal click!) */
.drop-header {
  position: sticky;
  top: 0;
  z-index: 30;
  background: rgba(9, 11, 16, 0.86);
  backdrop-filter: blur(16px);
  border-bottom: 1px solid var(--border);
  padding: 14px 28px;
  display: flex;
  align-items: center;
  gap: 14px;
}
.drop-bar {
  flex: 1;
  display: flex;
  align-items: center;
  gap: 10px;
  background: var(--surface);
  border: 1px solid var(--border-strong);
  border-radius: 12px;
  padding: 6px 8px 6px 14px;
  transition: border-color 0.14s ease, box-shadow 0.14s ease;
}
.drop-bar:focus-within {
  border-color: var(--kyber);
  box-shadow: 0 0 0 3px rgba(76, 201, 240, 0.14);
}
.drop-bar input {
  flex: 1;
  border: 0;
  background: transparent;
  outline: none;
  font-size: 14px;
  color: var(--ink);
  min-width: 0;
}
.drop-bar input::placeholder { color: var(--ink-3); }
.search-box {
  width: min(260px, 26vw);
  display: flex;
  align-items: center;
  gap: 8px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 11px;
  padding: 8px 12px;
}
.search-box input {
  flex: 1;
  border: 0;
  background: transparent;
  outline: none;
  font-size: 13px;
  min-width: 0;
}
.search-box input::placeholder { color: var(--ink-3); }

.content-pad {
  padding: 22px 28px 96px;
  width: 100%;
}

/* Inline 5-Second Unblock Card (fix right on Home without navigating anywhere!) */
.inline-unblock {
  background: linear-gradient(125deg, rgba(230, 184, 76, 0.1), rgba(19, 24, 35, 0.94) 48%);
  border: 1px solid var(--gold-ring);
  border-radius: 15px;
  padding: 16px 20px;
  margin-bottom: 20px;
}
.inline-unblock-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.inline-unblock-row {
  display: flex;
  align-items: stretch;
  gap: 10px;
  margin-top: 12px;
  flex-wrap: wrap;
}
.inline-unblock-input {
  flex: 1;
  min-width: 240px;
  background: rgba(9, 11, 16, 0.85);
  border: 1px solid var(--border-strong);
  border-radius: 10px;
  padding: 9px 13px;
  color: var(--ink);
  font-size: 13.5px;
  outline: none;
  resize: none;
  height: 40px;
  line-height: 1.45;
  transition: height 0.15s ease, border-color 0.14s ease;
}
.inline-unblock-input:focus,
.inline-unblock-input.expanded {
  height: 84px;
  border-color: var(--kyber);
  box-shadow: 0 0 0 3px rgba(76, 201, 240, 0.14);
}
.inline-unblock-input::placeholder { color: var(--ink-3); }

/* B's Clean Full-Width Bento Card Grid */
.section-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
}
.bento-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(310px, 1fr));
  gap: 14px;
}
.bento-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 14px;
  padding: 18px 20px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  cursor: pointer;
  transition: transform 0.14s ease, border-color 0.14s ease, background 0.14s ease;
}
.bento-card:hover {
  transform: translateY(-2px);
  border-color: var(--kyber-ring);
  background: var(--surface-hover);
}
.bento-card.working { border-style: dashed; border-color: var(--kyber-ring); }
.bento-title { font-size: 16px; line-height: 1.34; font-weight: 600; color: var(--ink); }
.bento-body { font-size: 13.5px; color: var(--ink-2); line-height: 1.54; flex: 1; }
.bento-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-top: 10px;
  border-top: 1px solid var(--border);
  font-size: 12px;
  color: var(--ink-3);
}

/* Reader & Overlays */
.overlay {
  position: fixed;
  inset: 0;
  z-index: 600;
  background: rgba(4, 6, 10, 0.68);
  backdrop-filter: blur(6px);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 18px;
}
.overlay.right { justify-content: flex-end; align-items: stretch; padding: 0; }
.sheet-panel {
  position: relative;
  width: min(var(--sheet-width, 640px), 94vw);
  min-width: 380px;
  max-width: 94vw;
  height: 100%;
  overflow-y: auto;
  background: #10141e;
  border-left: 1px solid var(--border-strong);
  padding: 24px 26px 96px;
  box-shadow: -20px 0 60px rgba(0,0,0,0.6);
}
.sheet-resizer {
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  width: 10px;
  cursor: ew-resize;
  touch-action: none;
  z-index: 20;
  display: flex;
  align-items: center;
  justify-content: center;
}
.sheet-resizer::after {
  content: "";
  width: 3px;
  height: 44px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.16);
  transition: background 0.14s ease, height 0.14s ease;
}
.sheet-resizer:hover::after,
body.resizing-sheet .sheet-resizer::after {
  background: var(--kyber);
  height: 72px;
}
body.resizing-sheet { user-select: none; cursor: ew-resize; }
.focus-modal {
  width: min(920px, 100%);
  max-height: 88vh;
  overflow-y: auto;
  background: #10141e;
  border: 1px solid var(--border-strong);
  border-radius: 18px;
  padding: 26px 30px 30px;
  box-shadow: 0 28px 80px rgba(0,0,0,0.7);
}
.focus-cols {
  display: grid;
  grid-template-columns: minmax(0, 1.15fr) minmax(260px, 0.85fr);
  gap: 22px;
  margin-top: 14px;
}
.modal-card {
  width: min(520px, 100%);
  background: #121722;
  border: 1px solid var(--border-strong);
  border-radius: 16px;
  padding: 20px;
  box-shadow: 0 24px 70px rgba(0, 0, 0, 0.65);
}
.seg-tabs {
  display: inline-flex;
  background: rgba(255,255,255,0.05);
  border: 1px solid var(--border);
  border-radius: 9px;
  padding: 3px;
  gap: 2px;
  margin-bottom: 14px;
}
.seg-tabs button {
  border: 0;
  background: transparent;
  color: var(--ink-2);
  padding: 5px 12px;
  border-radius: 6px;
  font-size: 12.5px;
  font-weight: 500;
}
.seg-tabs button.active { background: var(--surface-2); color: var(--ink); }
.digest-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 13px;
  padding: 18px 20px;
  margin-bottom: 14px;
}
.takeaway-item {
  padding: 13px 15px;
  border-radius: 11px;
  background: var(--surface);
  border: 1px solid var(--border);
  margin-bottom: 9px;
}
.takeaway-kind { font-size: 10.5px; text-transform: uppercase; letter-spacing: 0.09em; color: var(--kyber); font-weight: 700; margin-bottom: 4px; }
.takeaway-kind.app { color: var(--gold); }
.takeaway-quote { margin-top: 6px; padding-left: 10px; border-left: 2px solid var(--border-strong); font-size: 12.5px; color: var(--ink-3); font-style: italic; }
.note-card { border-radius: 11px; background: rgba(230,184,76,0.06); border: 1px solid rgba(230,184,76,0.22); padding: 13px 15px; margin-top: 12px; }
.field-input {
  width: 100%;
  background: rgba(9, 11, 16, 0.85);
  border: 1px solid var(--border-strong);
  border-radius: 8px;
  padding: 8px 11px;
  color: var(--ink);
  font-size: 13px;
  outline: none;
  margin: 4px 0 10px;
}
.field-input:focus { border-color: var(--kyber); }

.stat-row { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; margin-bottom: 18px; }
.stat-tile { background: var(--surface); border: 1px solid var(--border); border-radius: 11px; padding: 12px; }
.stat-tile small { display: block; color: var(--ink-3); font-size: 11px; }
.stat-tile strong { font-size: 18px; display: block; margin-top: 2px; }
.set-row { display: flex; align-items: flex-start; justify-content: space-between; gap: 14px; padding: 14px 0; border-bottom: 1px solid var(--border); }
.set-row p { margin: 3px 0 0; font-size: 12.5px; color: var(--ink-3); }
.switch { flex: 0 0 auto; padding: 5px 12px; border-radius: 999px; border: 1px solid var(--border-strong); background: var(--surface); color: var(--ink-2); font-size: 12px; font-weight: 600; }
.switch.on { background: var(--kyber-soft); border-color: var(--kyber-ring); color: #8ce0fa; }
.switch.ok { background: var(--ok-soft); border-color: rgba(52,211,153,0.4); color: #6ee7b7; }

.lib-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 12px; margin: 14px 0 22px; }
.lib-topic { background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 15px; cursor: pointer; }
.lib-topic:hover { border-color: var(--kyber-ring); background: var(--surface-hover); }
.feed-card { display: flex; align-items: center; justify-content: space-between; gap: 14px; padding: 14px 16px; background: var(--surface); border: 1px solid var(--border); border-radius: 12px; margin-bottom: 10px; }

/* ============================================================================
   UNCLUTTERED MOBILE SHELL (Bottom Tab Bar + Floating '+' Capture FAB)
   ============================================================================ */
.desktop-only { display: block; }
.mobile-only { display: none; }

.mob-header {
  display: none;
  position: sticky;
  top: 0;
  z-index: 40;
  height: 54px;
  padding: 0 16px;
  background: rgba(9, 11, 16, 0.9);
  backdrop-filter: blur(14px);
  border-bottom: 1px solid var(--border);
  align-items: center;
  justify-content: space-between;
}
.mob-tabbar {
  display: none;
  position: fixed;
  left: 0;
  right: 0;
  bottom: 0;
  z-index: 120;
  height: 62px;
  padding: 0 8px env(safe-area-inset-bottom, 0);
  background: rgba(13, 16, 24, 0.94);
  backdrop-filter: blur(18px);
  border-top: 1px solid var(--border);
  grid-template-columns: repeat(4, 1fr);
  align-items: center;
}
.mob-tabbar button {
  border: 0;
  background: transparent;
  color: var(--ink-3);
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 3px;
  font-size: 10.5px;
  font-weight: 600;
  height: 100%;
  position: relative;
}
.mob-tabbar button.active { color: var(--kyber); }
.mob-tabbar .mb-badge { position: absolute; top: 8px; right: calc(50% - 18px); width: 7px; height: 7px; border-radius: 50%; background: var(--gold); }
.mob-fab {
  display: none;
  position: fixed;
  right: 16px;
  bottom: 76px;
  z-index: 130;
  width: 52px;
  height: 52px;
  border-radius: 16px;
  border: 0;
  background: linear-gradient(135deg, #56ccf2, #38bdf8);
  color: #06131c;
  font-size: 26px;
  line-height: 1;
  box-shadow: 0 12px 28px rgba(56, 189, 248, 0.35), 0 0 0 1px rgba(255,255,255,0.22);
  align-items: center;
  justify-content: center;
}
.mob-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 14px;
  padding: 14px 15px;
  margin-bottom: 10px;
  cursor: pointer;
}
.mob-card.blocked {
  border-color: var(--gold-ring);
  background: linear-gradient(145deg, rgba(230,184,76,0.09), var(--surface) 55%);
}
.mob-card-title { font-weight: 600; font-size: 15px; line-height: 1.32; color: var(--ink); }
.mob-card-snip {
  margin-top: 5px;
  font-size: 13px;
  color: var(--ink-2);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

@media (max-width: 860px) {
  .desktop-only { display: none !important; }
  .mobile-only { display: block !important; }
  .mob-header { display: flex !important; }
  .mob-tabbar { display: grid !important; }
  .mob-fab { display: inline-flex !important; }
  .focus-cols { grid-template-columns: 1fr; }
  .overlay { align-items: flex-end; padding: 0; }
  .modal-card, .focus-modal { border-radius: 20px 20px 0 0; padding: 20px 18px 28px; max-height: 92vh; }
  .sheet-panel { width: 100%; min-width: 0; max-width: 100%; border-left: 0; padding: 18px 16px 96px; }
}
body.phone-preview .desktop-only { display: none !important; }
body.phone-preview .mobile-only { display: block !important; }
body.phone-preview .mob-header { display: flex !important; }
body.phone-preview .mob-tabbar { display: grid !important; }
body.phone-preview .mob-fab { display: inline-flex !important; }
body.phone-preview .mob-scroll { height: calc(780px - 54px - 62px); overflow-y: auto; padding: 14px 14px 86px; }
body:not(.phone-preview) .mob-scroll { padding: 14px 14px 144px; }
body.phone-preview .focus-cols { grid-template-columns: 1fr; }
body.phone-preview .overlay { align-items: flex-end; padding: 0; }
body.phone-preview .modal-card, body.phone-preview .focus-modal { border-radius: 20px 20px 0 0; padding: 20px 18px 28px; max-height: 90%; }
body.phone-preview .sheet-panel { width: 100%; min-width: 0; max-width: 100%; border-left: 0; padding: 18px 16px 86px; }
</style>
</head>
<body>
<div id="viewport"><div id="app"></div></div>
<div id="proto-toast" role="status" aria-live="polite"></div>

<div id="proto-switcher" aria-label="Prototype switcher">
  <span class="ps-tag">Hybrid</span>
  <button class="ps-btn" id="ps-prev" title="Previous reader style (←)" aria-label="Previous">←</button>
  <span class="ps-label" id="ps-label">1 · Slide-Over Reader</span>
  <button class="ps-btn" id="ps-next" title="Next reader style (→)" aria-label="Next">→</button>
  <span class="ps-sep ps-device-wrap"></span>
  <span class="ps-device-wrap" style="display:inline-flex;gap:4px;">
    <button class="ps-mode active" id="ps-desktop">Desktop</button>
    <button class="ps-mode" id="ps-phone">Phone</button>
  </span>
  <span class="ps-sep"></span>
  <button class="ps-reset" id="ps-reset">Reset</button>
</div>

<script>
(() => {
  const STORAGE_KEY = "holocron:ui-prototype:r3:v1";
  const VARIANTS = [
    { key: "1", name: "Winner · Resizable Slide-Over" },
  ];

  function initialData() {
    return {
      tab: "home",
      filter: "all",
      topicFilter: "",
      readerTab: "brief",
      activeItemId: null,
      sidebarCollapsed: false,
      sheetWidth: 640,
      captureModalOpen: false,
      engineOpen: false,
      search: "",
      settings: {
        magicEnabled: true,
        autoFetchSubmitted: true,
        robotsMode: "browser-like",
        depth: "fuller",
        model: "gpt-5.4 · ChatGPT plan",
        usedToday: 7,
        dailyCap: 20,
      },
      drafts: {},
      items: [
        {
          id: 1,
          status: "blocked",
          url: "https://lnkd.in/p/epDnMxJS",
          host: "lnkd.in",
          title: "LinkedIn post · lnkd.in/p/epDnMxJS",
          capturedAt: "2m ago",
          readTime: "5s fix",
          topic: "Agent Architecture",
          blockerPlain: "LinkedIn requires sign-in, so Holocron couldn't read this post automatically.",
          brief: "",
          detailed: "",
          takeaways: [],
          originalText: "",
          note: "Check the architecture diagram mentioned in the comments.",
        },
        {
          id: 2,
          status: "ready",
          url: "https://arxiv.org/html/2601.04812v1",
          host: "arxiv.org",
          title: "Bounded Context Compaction for Long-Horizon Tool Agents",
          capturedAt: "24m ago",
          readTime: "4 min",
          topic: "Agent Architecture",
          coverage: "Full paper HTML",
          brief: "Replaces raw tool transcripts with span-verified state checkpoints, cutting token drift by 61% without losing auditability.",
          detailed: "Long-running coding and research agents degrade not simply from context length, but because stale intermediate tool errors stay visually indistinguishable from current state. Separating immutable observation logs from a verified working summary matched full-context replay at a third of the inference cost across 140 multi-hour tasks.",
          takeaways: [
            { kind: "Claim", text: "Span-linked state checkpoints reduced regression errors by 38% on 50+ turn tasks.", quote: "Table 3: 74.2% task completion vs 53.8% for sliding-window truncation." },
            { kind: "Interpretation", text: "Most agent 'forgetting' comes from noise interference of resolved stack traces rather than missing raw text.", quote: "Section 4.1: Retained failed traces triggered 44% of retry loops." },
            { kind: "Application", text: "Keep passage pointers attached to synthesized wiki claims so future compaction stays auditable.", quote: "Section 5: Pointer-backed summaries allow instant drill-down." },
          ],
          originalText: "Abstract — Autonomous tool-using agents frequently operate over horizons where raw interaction traces exceed effective attention budgets...",
          note: "Great pattern for how Holocron links claims back to passages.",
        },
        {
          id: 3,
          status: "ready",
          url: "https://simonwillison.net/2026/dec/12/prompt-injection-defenses/",
          host: "simonwillison.net",
          title: "Practical Boundaries Between Untrusted Content and Tool Execution",
          capturedAt: "3h ago",
          readTime: "3 min",
          topic: "AI Security",
          coverage: "Full article",
          brief: "Prompt instructions alone cannot stop indirect prompt injection; real safety comes from architectural privilege separation and strict data boundaries.",
          detailed: "Whenever a language model reads web articles while holding access to private tools or notes, every fetched page is untrusted input. Partitioning private annotations outside outbound prompts and isolating read-only ingestion from state-changing actions removes the confused-deputy surface.",
          takeaways: [
            { kind: "Claim", text: "System-prompt-only defenses failed against multi-step payload framing across every tested model.", quote: "No prompt-only mitigation held under adversarial framing." },
            { kind: "Application", text: "Keep personal notes structurally outside AI requests by default.", quote: "Partition private annotations from untrusted source ingestion." },
          ],
          originalText: "Every time you let a language model read a web page and also hold access to private tools, you have created a confused deputy...",
          note: "",
        },
        {
          id: 4,
          status: "ready",
          url: "https://engineering.atspotify.com/2026/11/background-sync-patterns/",
          host: "engineering.atspotify.com",
          title: "Designing Calm Background Pipelines Users Never Have to Babysit",
          capturedAt: "Yesterday",
          readTime: "3 min",
          topic: "Software Design",
          coverage: "Full article",
          brief: "Great local-first tools hide queue mechanics behind a single truthful status indicator and only interrupt the user when human input is genuinely required.",
          detailed: "Most developer-built productivity tools expose internal job tables, retry counters, and configuration forms to the main screen. Inverting the hierarchy—putting finished outcomes first and folding queue telemetry into an inspectable status pill—cut user abandonment by more than half.",
          takeaways: [
            { kind: "Claim", text: "Exposing internal queue jargon on the home screen increased first-session drop-off by 54%.", quote: "Users cared whether an item was ready or needed help, not job lease states." },
            { kind: "Application", text: "Surface one plain-English blocker and a single paste action when automated fetch fails.", quote: "Progressive disclosure preserves power controls without taxing common actions." },
          ],
          originalText: "When engineers build personal tools, the temptation is to expose every database table as a top-level navigation tab...",
          note: "",
        },
        {
          id: 5,
          status: "working",
          url: "https://martinfowler.com/articles/exploring-gen-ai/patterns.html",
          host: "martinfowler.com",
          title: "Acquiring from martinfowler.com…",
          capturedAt: "1m ago",
          readTime: "Working",
          topic: "Software Design",
          brief: "Fetching readable content and distilling summary in background.",
          detailed: "",
          takeaways: [],
          originalText: "",
          note: "",
        },
      ],
      feeds: [
        { id: "f1", name: "arXiv · cs.AI", kind: "arXiv", cadence: "Daily", enabled: true, lastPull: "Today 08:15 · 6 new", items: 42 },
        { id: "f2", name: "Hacker News · Top", kind: "HN", cadence: "Every 3h", enabled: true, lastPull: "40m ago · 3 matched", items: 28 },
        { id: "f3", name: "CISA KEV Advisory", kind: "Security", cadence: "Hourly", enabled: true, lastPull: "12m ago · synced", items: 19 },
        { id: "f4", name: "Simon Willison's Weblog", kind: "RSS", cadence: "Every 6h", enabled: false, lastPull: "Paused", items: 11 },
      ],
    };
  }

  function loadState() {
    try { const s = sessionStorage.getItem(STORAGE_KEY); if (s) return JSON.parse(s); } catch (_) {}
    return initialData();
  }
  let state = loadState();
  function saveState() { try { sessionStorage.setItem(STORAGE_KEY, JSON.stringify(state)); } catch (_) {} }

  function getParams() {
    const p = new URLSearchParams(window.location.search);
    const v = p.get("variant") || "1";
    const d = (p.get("device") || "desktop").toLowerCase();
    return {
      variant: VARIANTS.some(x => x.key === v) ? v : "1",
      device: d === "phone" ? "phone" : "desktop",
    };
  }
  let { variant: currentVariant, device: currentDevice } = getParams();
  function syncUrl() {
    const u = new URL(window.location.href);
    u.searchParams.set("variant", currentVariant);
    if (currentDevice === "phone") u.searchParams.set("device", "phone");
    else u.searchParams.delete("device");
    history.replaceState(history.state, "", u.toString());
  }

  // Keep the panel in browser history so Back returns to the current workspace.
  function setPanel(panel) {
    state.activeItemId = panel?.itemId ?? null;
    state.engineOpen = panel?.kind === "engine";
    state.captureModalOpen = panel?.kind === "capture";
  }

  function openPanel(kind, itemId = null) {
    const panel = { kind, itemId };
    history.pushState({ panel }, "");
    setPanel(panel);
    state.readerTab = "brief";
    saveState();
    render();
  }

  function closePanel() {
    if (history.state?.panel) history.back();
  }

  window.addEventListener("popstate", event => {
    setPanel(event.state?.panel);
    saveState();
    render();
  });
  setPanel(history.state?.panel);

  let toastTimer = null;
  function toast(msg) {
    const el = document.getElementById("proto-toast");
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove("show"), 2400);
  }
  function esc(str) {
    return String(str ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  function holocronMark(spinning) {
    return `<span class="holo-mark ${spinning ? "spin" : ""}" aria-hidden="true">
      <svg width="24" height="24" viewBox="0 0 24 24" fill="none">
        <g class="hm-outer"><polygon points="12,2 21,7 21,17 12,22 3,17 3,7" stroke="#4cc9f0" stroke-width="1.5" fill="rgba(76,201,240,0.08)"/></g>
        <polygon points="12,6.5 17,9.5 17,14.5 12,17.5 7,14.5 7,9.5" stroke="#e6b84c" stroke-width="1.2" fill="rgba(230,184,76,0.08)"/>
        <circle cx="12" cy="12" r="2" fill="#4cc9f0"/>
      </svg>
    </span>`;
  }

  const ICONS = {
    home: `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 10.5L12 3l9 7.5"/><path d="M5 9.5V20h14V9.5"/></svg>`,
    library: `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg>`,
    sources: `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 11a9 9 0 0 1 9 9"/><path d="M4 4a16 16 0 0 1 16 16"/><circle cx="5" cy="19" r="1.5"/></svg>`,
    engine: `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.6.85 1 1.51 1H21a2 2 0 1 1 0 4h-.09c-.66 0-1.25.4-1.51 1z"/></svg>`,
  };

  function detectSmart(raw) {
    const t = (raw || "").trim();
    if (!t) return { kind: "empty", label: "Paste the real article URL OR copied post text — auto-detected & autosaved" };
    const lines = t.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
    const urlRe = /^https?:\/\/[^\s]+$/i;
    if (lines.length === 1 && urlRe.test(lines[0])) return { kind: "url", url: lines[0], label: "Detected: Direct article URL · will fetch & summarize right away" };
    if (lines.length >= 2 && urlRe.test(lines[0])) {
      const rest = lines.slice(1).join("\n");
      return { kind: "url+text", url: lines[0], text: rest, label: `Detected: Article URL + pasted text (${rest.length} chars)` };
    }
    return { kind: "text", text: t, label: `Detected: Pasted text (${t.length} chars) · analyzed on submit` };
  }

  function getDraft(id) {
    return state.drafts[id] || { raw: "", title: "", attribution: "", coverage: "excerpt", note: "", savedAt: "" };
  }
  function updateDraft(id, patch) {
    const now = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    state.drafts[id] = { ...getDraft(id), ...patch, savedAt: now };
    saveState();
  }

  function capture(raw, note = "") {
    const lines = (raw || "").split(/\r?\n/).map(s => s.trim()).filter(Boolean);
    if (!lines.length) { toast("Paste a URL or note first."); return; }
    lines.forEach(line => {
      const id = Math.max(0, ...state.items.map(i => i.id)) + 1;
      const isUrl = /^https?:\/\//i.test(line);
      let host = "note";
      if (isUrl) { try { host = new URL(line).hostname.replace(/^www\./, ""); } catch (_) { host = "link"; } }
      const blockedSocial = /(lnkd\.in|linkedin\.com|x\.com|twitter\.com)/i.test(host);
      const item = blockedSocial
        ? {
            id, status: "blocked", url: line, host,
            title: `${host.includes("x.") || host.includes("twitter") ? "X" : "LinkedIn"} post · ${line.replace(/^https?:\/\//, "").slice(0, 32)}`,
            capturedAt: "Just now", readTime: "5s fix", topic: "Inbox",
            blockerPlain: `${host.includes("x.") || host.includes("twitter") ? "X" : "LinkedIn"} requires sign-in, so Holocron couldn't read this post automatically.`,
            brief: "", detailed: "", takeaways: [], originalText: "", note,
          }
        : isUrl
        ? {
            id, status: "working", url: line, host,
            title: `Acquiring from ${host}…`,
            capturedAt: "Just now", readTime: "Working", topic: "Incoming",
            blockerPlain: "",
            brief: state.settings.magicEnabled ? "Fetching & summarizing quietly in background." : "Saved safely. Resume engine when ready.",
            detailed: "", takeaways: [], originalText: "", note,
          }
        : {
            id, status: "ready", url: "", host: "note",
            title: line.slice(0, 66), capturedAt: "Just now", readTime: "1 min", topic: "Notes",
            coverage: "Owner-supplied text",
            brief: "Retained from your pasted text and summarized automatically.",
            detailed: line, takeaways: [{ kind: "Claim", text: line.slice(0, 140), quote: line.slice(0, 140) }],
            originalText: line, note,
          };
      state.items.unshift(item);

      if (item.status === "working" && state.settings.magicEnabled) {
        setTimeout(() => {
          const f = state.items.find(x => x.id === id);
          if (f && f.status === "working") {
            f.status = "ready";
            f.title = `Summary from ${f.host}`;
            f.readTime = "3 min";
            f.coverage = "Full article";
            f.brief = `Fetched automatically from ${f.host} and distilled into a clean digest without interrupting you.`;
            f.detailed = `Holocron retrieved ${f.url} in the background, extracted readable content, and generated this digest with source-linked takeaways.`;
            f.takeaways = [
              { kind: "Claim", text: `Core argument extracted automatically from ${f.host}.`, quote: "Supporting passage preserved from retained source." },
              { kind: "Application", text: "Indexed in your Library for future wiki synthesis.", quote: "Connected to your growing archive." },
            ];
            f.originalText = `Retained article text from ${f.url}…`;
            state.settings.usedToday += 1;
            saveState();
            toast(`Ready: ${f.title}`);
            render();
          }
        }, 2000);
      }
    });
    saveState();
    toast(lines.length > 1 ? `Captured ${lines.length} links — working quietly.` : "Captured — handling in background.");
    if (state.captureModalOpen) closePanel();
    else render();
  }

  function submitUnblock(id) {
    const item = state.items.find(i => i.id === id);
    if (!item) return;
    const draft = getDraft(id);
    const det = detectSmart(draft.raw);
    if (det.kind === "empty") { toast("Paste the article URL or copied post text first."); return; }
    const targetUrl = det.url || item.url;
    let targetHost = item.host;
    if (det.url) { try { targetHost = new URL(det.url).hostname.replace(/^www\./, ""); } catch (_) {} }
    item.status = "ready";
    item.url = targetUrl;
    item.host = targetHost;
    item.title = draft.title.trim() || (det.url ? `Article from ${targetHost}` : (det.text || "").slice(0, 62));
    item.readTime = "2 min";
    item.coverage = det.kind === "url" ? "Fetched after unblock" : `Pasted (${draft.coverage})`;
    item.blockerPlain = "";
    item.brief = det.kind === "url"
      ? `Resolved to ${targetHost} while keeping your original discovery link attached. Fetched and summarized automatically.`
      : `Summarized from your pasted text while keeping your original post and private note separate.`;
    item.detailed = det.text
      ? `Retained your supplied text (${det.text.length} chars) and distilled key takeaways with quotes. Original encounter remains linked.`
      : `Holocron fetched ${targetUrl} right after you supplied the link and generated this digest.`;
    item.takeaways = [
      { kind: "Claim", text: det.text ? det.text.slice(0, 140) : `Main point extracted from ${targetHost}.`, quote: (det.text || "Retained passage from linked article.").slice(0, 140) },
      { kind: "Application", text: "Discovery link and private note remain preserved separately.", quote: "Original encounter linked." },
    ];
    item.originalText = det.text || `Retained content from ${targetUrl}.`;
    if (draft.note.trim()) item.note = draft.note.trim();
    delete state.drafts[id];
    state.settings.usedToday += 1;
    toast("Unblocked & summarized!");
    if (!state.activeItemId) return openPanel("reader", id);
    saveState();
    render();
  }

  function filteredItems() {
    const q = state.search.trim().toLowerCase();
    return state.items.filter(item => {
      if (state.tab === "home" && state.filter !== "all" && item.status !== state.filter) return false;
      if (state.topicFilter && item.topic !== state.topicFilter) return false;
      if (q && !(item.title + " " + item.brief + " " + item.host + " " + item.topic + " " + item.blockerPlain).toLowerCase().includes(q)) return false;
      return true;
    });
  }

  /* Inline 5-Second Unblock (zero page switch!) */
  function renderInlineUnblock(item) {
    const draft = getDraft(item.id);
    const det = detectSmart(draft.raw);
    return `
      <div class="inline-unblock">
        <div class="inline-unblock-top">
          <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
            <span class="pill blocked"><span class="dot blocked"></span> 5s unblock</span>
            <strong style="font-size:14px;">${esc(item.blockerPlain)}</strong>
          </div>
          <span class="muted">${draft.savedAt ? `Draft saved ${esc(draft.savedAt)}` : esc(item.url)}</span>
        </div>

        <div class="inline-unblock-row">
          <a class="btn sm" style="align-self:flex-start;height:40px;" href="${esc(item.url)}" target="_blank" rel="noopener noreferrer">1. Open ↗</a>
          <textarea
            class="inline-unblock-input ${draft.raw ? "expanded" : ""}"
            data-draft-raw="${item.id}"
            placeholder="2. Paste the real article URL OR copied post text right here…"
          >${esc(draft.raw)}</textarea>
          <button class="btn gold" style="align-self:flex-start;height:40px;" data-action="unblock-submit" data-id="${item.id}">Unblock &amp; analyze</button>
        </div>

        <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;margin-top:8px;">
          <span class="muted" data-detect-label="${item.id}">${esc(det.label)}</span>
          <details style="font-size:12px;color:var(--ink-3);">
            <summary style="cursor:pointer;">More details</summary>
            <div style="margin-top:10px;display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:8px;max-width:740px;">
              <input class="field-input" style="margin:0;" data-draft-field="title" data-id="${item.id}" value="${esc(draft.title)}" placeholder="Optional title">
              <input class="field-input" style="margin:0;" data-draft-field="attribution" data-id="${item.id}" value="${esc(draft.attribution)}" placeholder="Optional author">
              <select class="field-input" style="margin:0;" data-draft-field="coverage" data-id="${item.id}">
                <option value="excerpt" ${draft.coverage === "excerpt" ? "selected" : ""}>Excerpt</option>
                <option value="full" ${draft.coverage === "full" ? "selected" : ""}>Full post / article</option>
                <option value="abstract-only" ${draft.coverage === "abstract-only" ? "selected" : ""}>Abstract only</option>
              </select>
              <input class="field-input" style="margin:0;" data-draft-field="note" data-id="${item.id}" value="${esc(draft.note || item.note)}" placeholder="Private note (never sent)">
            </div>
          </details>
        </div>
      </div>
    `;
  }

  function renderReaderContent(item, wideTwoCol) {
    if (item.status === "blocked") {
      return `
        <h2 style="font-size:20px;margin-bottom:14px;">${esc(item.title)}</h2>
        ${renderInlineUnblock(item)}
        ${item.note ? `<div class="note-card"><div class="muted" style="color:var(--gold);font-weight:700;font-size:10.5px;text-transform:uppercase;letter-spacing:0.08em;margin-bottom:4px;">Your private note</div><div>${esc(item.note)}</div></div>` : ""}
      `;
    }
    if (item.status === "working") {
      return `
        <div style="display:flex;align-items:center;gap:8px;margin-bottom:10px;">
          <span class="pill working"><span class="dot working"></span> Working in background</span>
          <span class="muted">${esc(item.host)}</span>
        </div>
        <h2 style="font-size:22px;margin-bottom:14px;">${esc(item.title)}</h2>
        <div class="digest-card"><p style="margin:0;">${esc(item.brief)}</p></div>
      `;
    }

    const summaryPane = `
      <div class="seg-tabs">
        <button class="${state.readerTab === "brief" ? "active" : ""}" data-action="reader-tab" data-rtab="brief">Brief</button>
        <button class="${state.readerTab === "full" ? "active" : ""}" data-action="reader-tab" data-rtab="full">Fuller</button>
        <button class="${state.readerTab === "original" ? "active" : ""}" data-action="reader-tab" data-rtab="original">Retained Text</button>
      </div>
      <div class="digest-card">
        <div class="muted" style="text-transform:uppercase;letter-spacing:0.08em;font-size:10.5px;margin-bottom:6px;color:var(--kyber);">
          ${state.readerTab === "brief" ? "In brief" : state.readerTab === "full" ? "Detailed explanation" : `Retained text · ${esc(item.coverage || "Full")}`}
        </div>
        <p style="margin:0;font-size:14.5px;line-height:1.68;">
          ${esc(state.readerTab === "brief" ? item.brief : state.readerTab === "full" ? item.detailed : item.originalText)}
        </p>
      </div>
      ${item.note ? `<div class="note-card"><div class="muted" style="color:var(--gold);font-weight:700;font-size:10.5px;text-transform:uppercase;letter-spacing:0.08em;margin-bottom:4px;">Your private note · never sent to AI</div><div>${esc(item.note)}</div></div>` : ""}
    `;

    const takeawaysPane = `
      <div>
        <div class="muted" style="text-transform:uppercase;letter-spacing:0.09em;font-size:11px;font-weight:700;margin-bottom:10px;">Key takeaways &amp; evidence</div>
        ${item.takeaways.map(t => `
          <div class="takeaway-item">
            <div class="takeaway-kind ${t.kind === "Application" ? "app" : ""}">${esc(t.kind)}</div>
            <div style="font-size:13.5px;">${esc(t.text)}</div>
            <div class="takeaway-quote">"${esc(t.quote)}"</div>
          </div>
        `).join("")}
      </div>
    `;

    return `
      <div>
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:10px;">
          <span class="pill ready"><span class="dot ready"></span> Ready</span>
          <span class="pill neutral">${esc(item.topic)}</span>
          <span class="muted">${esc(item.host)} · ${esc(item.readTime)}</span>
          ${item.url ? `<a class="btn ghost sm" style="margin-left:auto;color:var(--kyber);" href="${esc(item.url)}" target="_blank" rel="noopener noreferrer">Open original ↗</a>` : ""}
        </div>
        <h2 style="font-size:23px;line-height:1.25;margin-bottom:14px;">${esc(item.title)}</h2>
        ${wideTwoCol
          ? `<div class="focus-cols"><div>${summaryPane}</div><div>${takeawaysPane}</div></div>`
          : `${summaryPane}<div style="margin-top:16px;">${takeawaysPane}</div>`}
      </div>
    `;
  }

  function renderReaderOverlay() {
    if (!state.activeItemId) return "";
    const item = state.items.find(i => i.id === state.activeItemId);
    if (!item) return "";
    const isDesktop = currentDevice !== "phone" && window.innerWidth > 860;
    const widthStyle = isDesktop ? `style="--sheet-width:${Math.round(state.sheetWidth || 640)}px;"` : "";
    const twoCol = isDesktop && (state.sheetWidth || 640) >= 820;
    return `
      <div class="overlay right">
        <aside class="sheet-panel" id="reader-sheet" ${widthStyle}>
          ${isDesktop ? `<div class="sheet-resizer" id="sheet-resizer" title="Drag to resize reader (double-click to reset)"></div>` : ""}
          <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:14px;">
            <button class="btn ghost sm" data-action="close-overlays">← Back</button>
            <div style="display:flex;align-items:center;gap:8px;">
              ${isDesktop ? `<span class="muted" style="font-size:11.5px;">Drag left edge to resize</span>` : ""}
              <button class="btn sm" data-action="close-overlays">✕</button>
            </div>
          </div>
          ${renderReaderContent(item, twoCol)}
        </aside>
      </div>
    `;
  }

  function renderLibrary() {
    const ready = state.items.filter(i => i.status === "ready");
    const q = state.search.trim().toLowerCase();
    const matched = ready.filter(i => !q || (i.title + " " + i.brief + " " + i.topic + " " + i.host).toLowerCase().includes(q));
    const topics = [
      { name: "Agent Architecture", desc: "Compaction, memory, tool loops" },
      { name: "AI Security", desc: "Prompt boundaries & private notes" },
      { name: "Software Design", desc: "Calm local-first UX & architecture" },
    ];
    return `
      <div>
        <h2 style="font-size:20px;margin-bottom:4px;">Library</h2>
        <div class="muted" style="margin-bottom:14px;">Your searchable source archive · grows into Wiki &amp; Relationship Map in Slices 2–3</div>
        <div class="lib-grid">
          ${topics.map(t => {
            const c = state.items.filter(i => i.topic === t.name).length;
            return `<div class="lib-topic" data-action="c-topic" data-topic="${esc(t.name)}">
              <div style="font-weight:600;">${esc(t.name)}</div>
              <div class="muted" style="margin-top:4px;">${c} source${c === 1 ? "" : "s"} · ${esc(t.desc)}</div>
            </div>`;
          }).join("")}
        </div>
        <div class="muted" style="margin-bottom:10px;font-weight:600;text-transform:uppercase;letter-spacing:0.08em;font-size:11px;">Analyzed sources (${matched.length})</div>
        <div class="bento-grid">
          ${matched.map(item => `
            <article class="bento-card" data-action="open-item" data-id="${item.id}">
              <div style="display:flex;align-items:center;justify-content:space-between;">
                <span class="pill neutral">${esc(item.topic)}</span>
                <span class="muted">${esc(item.readTime)}</span>
              </div>
              <div class="bento-title">${esc(item.title)}</div>
              <div class="bento-body">${esc(item.brief)}</div>
              <div class="bento-foot"><span>${esc(item.host)}</span><span>${item.takeaways.length} takeaways</span></div>
            </article>
          `).join("")}
        </div>
      </div>
    `;
  }

  function renderSources() {
    return `
      <div>
        <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:16px;">
          <div>
            <h2 style="font-size:20px;">Automatic Sources</h2>
            <div class="muted" style="margin-top:2px;">Holocron quietly gathers from these feeds in the background</div>
          </div>
          <button class="btn primary sm" data-action="add-feed">+ Add feed</button>
        </div>
        ${state.feeds.map(f => `
          <div class="feed-card">
            <div>
              <div style="font-weight:600;">${esc(f.name)} <span class="pill neutral" style="margin-left:6px;">${esc(f.kind)}</span></div>
              <div class="muted" style="margin-top:4px;">${esc(f.cadence)} · ${esc(f.lastPull)} · ${f.items} items</div>
            </div>
            <button class="switch ${f.enabled ? "ok" : ""}" data-action="toggle-feed" data-feed="${f.id}">${f.enabled ? "Active" : "Paused"}</button>
          </div>
        `).join("")}
      </div>
    `;
  }

  function renderEngineDrawer() {
    if (!state.engineOpen) return "";
    const ready = state.items.filter(i => i.status === "ready").length;
    const working = state.items.filter(i => i.status === "working").length;
    const blocked = state.items.filter(i => i.status === "blocked").length;
    return `
      <div class="overlay right">
        <aside class="sheet-panel" style="width:min(460px,100%);">
          <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:18px;">
            <div>
              <div class="muted" style="text-transform:uppercase;letter-spacing:0.1em;font-size:10.5px;color:var(--kyber);">Engine &amp; Settings</div>
              <h2 style="font-size:20px;margin-top:2px;">Background Magic</h2>
            </div>
            <button class="btn sm" data-action="close-overlays">✕ Close</button>
          </div>
          <div class="stat-row">
            <div class="stat-tile"><small>Ready</small><strong>${ready}</strong></div>
            <div class="stat-tile"><small>Working</small><strong style="color:var(--kyber);">${working}</strong></div>
            <div class="stat-tile"><small>Needs 5s fix</small><strong style="color:${blocked ? "var(--gold)" : "inherit"};">${blocked}</strong></div>
          </div>
          <div class="set-row">
            <div><strong>Background magic</strong><p>Automatically acquire and summarize links &amp; feeds quietly.</p></div>
            <button class="switch ${state.settings.magicEnabled ? "ok" : ""}" data-action="toggle-magic">${state.settings.magicEnabled ? "Running" : "Paused"}</button>
          </div>
          <div class="set-row">
            <div><strong>Auto-fetch submitted URLs</strong><p>Fetch any public URL you drop in without manual domain allowlisting.</p></div>
            <button class="switch ${state.settings.autoFetchSubmitted ? "on" : ""}" data-action="toggle-autofetch">${state.settings.autoFetchSubmitted ? "On" : "Manual"}</button>
          </div>
          <div class="set-row">
            <div><strong>Fetch policy (robots.txt)</strong><p>${state.settings.robotsMode === "browser-like" ? "Browser-like access for your personal captures." : "Strict robots.txt enforcement."}</p></div>
            <button class="switch ${state.settings.robotsMode === "browser-like" ? "on" : ""}" data-action="toggle-robots">${state.settings.robotsMode === "browser-like" ? "Browser-like" : "Strict"}</button>
          </div>
          <div class="set-row">
            <div><strong>Explanation depth</strong><p>Summary &amp; takeaway length for new analyses.</p></div>
            <select class="field-input" style="width:auto;margin:0;" data-action="set-depth">
              <option value="modest" ${state.settings.depth === "modest" ? "selected" : ""}>Modest</option>
              <option value="fuller" ${state.settings.depth === "fuller" ? "selected" : ""}>Fuller</option>
              <option value="deep" ${state.settings.depth === "deep" ? "selected" : ""}>Deep</option>
            </select>
          </div>
          <div class="set-row" style="border-bottom:0;">
            <div><strong>Usage &amp; privacy</strong><p>${esc(state.settings.model)} · ${state.settings.usedToday}/${state.settings.dailyCap} today · Private notes never leave your device.</p></div>
          </div>
        </aside>
      </div>
    `;
  }

  function renderCaptureModal() {
    if (!state.captureModalOpen) return "";
    return `
      <div class="overlay">
        <div class="modal-card">
          <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:10px;">
            <div><h3 style="font-size:17px;">Send to Holocron</h3><div class="muted">Paste URL(s) or a snippet — handled quietly in background</div></div>
            <button class="btn ghost sm" data-action="close-overlays">✕</button>
          </div>
          <form data-action="modal-capture-form">
            <textarea class="field-input" style="min-height:92px;" name="raw" autofocus placeholder="https://arxiv.org/html/…&#10;https://lnkd.in/p/…"></textarea>
            <input class="field-input" name="note" placeholder="Optional private note (never sent to AI)…">
            <div style="display:flex;justify-content:flex-end;gap:8px;margin-top:6px;">
              <button type="button" class="btn ghost" data-action="close-overlays">Cancel</button>
              <button type="submit" class="btn primary">Send</button>
            </div>
          </form>
        </div>
      </div>
    `;
  }

  /* ==========================================================================
     UNIFIED DESKTOP VIEW (C Sidebar + A Instant Drop + Inline Unblock + B Bento)
     ========================================================================== */
  function renderDesktop() {
    const blocked = state.items.filter(i => i.status === "blocked");
    const working = state.items.filter(i => i.status === "working");
    const ready = state.items.filter(i => i.status === "ready");
    const list = filteredItems();
    const visibleBlocked = list.filter(i => i.status === "blocked");
    const visibleCards = list.filter(i => i.status !== "blocked");
    const topics = ["Agent Architecture", "AI Security", "Software Design"];

    const heading = state.topicFilter
      ? state.topicFilter
      : state.filter === "blocked" ? "Needs 5s fix"
      : state.filter === "ready" ? "Ready to read"
      : state.filter === "working" ? "Working in background"
      : "Your archive";

    return `
      <div class="desktop-only">
        <div class="app-layout ${state.sidebarCollapsed ? "collapsed" : ""}">
          <aside class="sidebar">
            <div class="brand-row">
              <div style="display:flex;align-items:center;gap:10px;">
                ${holocronMark(state.settings.magicEnabled && working.length > 0)}
                <span class="brand-name side-label">Holocron</span>
              </div>
              <button class="collapse-btn" data-action="toggle-sidebar" title="${state.sidebarCollapsed ? "Expand sidebar ([)" : "Minimize sidebar ([)"}" aria-label="Toggle sidebar">
                ${state.sidebarCollapsed ? "»" : "«"}
              </button>
            </div>

            <button class="side-btn ${state.tab === "home" && state.filter === "all" && !state.topicFilter ? "active" : ""}" data-action="c-nav" data-tab="home" data-filter="all" title="Home">
              <span class="side-btn-left">${ICONS.home}<span class="side-label">Home</span></span>
              <span class="muted side-count">${state.items.length}</span>
            </button>
            <button class="side-btn ${state.tab === "library" ? "active" : ""}" data-action="c-nav" data-tab="library" data-filter="all" title="Library">
              <span class="side-btn-left">${ICONS.library}<span class="side-label">Library</span></span>
              <span class="muted side-count">${ready.length}</span>
            </button>
            <button class="side-btn ${state.tab === "sources" ? "active" : ""}" data-action="c-nav" data-tab="sources" data-filter="all" title="Sources">
              <span class="side-btn-left">${ICONS.sources}<span class="side-label">Sources</span></span>
              <span class="muted side-count">${state.feeds.filter(f => f.enabled).length}</span>
            </button>

            <div class="side-group">Status</div>
            <button class="side-btn ${state.tab === "home" && state.filter === "blocked" ? "active" : ""}" data-action="c-nav" data-tab="home" data-filter="blocked" title="Needs 5s fix (${blocked.length})">
              <span class="side-btn-left"><span class="dot blocked"></span><span class="side-label">Needs 5s fix</span></span>
              ${blocked.length ? `<span class="pill blocked side-count">${blocked.length}</span>` : `<span class="muted side-count">0</span>`}
            </button>
            <button class="side-btn ${state.tab === "home" && state.filter === "ready" ? "active" : ""}" data-action="c-nav" data-tab="home" data-filter="ready" title="Ready (${ready.length})">
              <span class="side-btn-left"><span class="dot ready"></span><span class="side-label">Ready</span></span>
              <span class="muted side-count">${ready.length}</span>
            </button>
            <button class="side-btn ${state.tab === "home" && state.filter === "working" ? "active" : ""}" data-action="c-nav" data-tab="home" data-filter="working" title="Working (${working.length})">
              <span class="side-btn-left"><span class="dot working"></span><span class="side-label">Working</span></span>
              <span class="muted side-count">${working.length}</span>
            </button>

            <div class="side-group">Topics</div>
            <div class="side-topics">
              ${topics.map(t => `
                <button class="side-btn ${state.topicFilter === t ? "active" : ""}" data-action="c-topic" data-topic="${esc(t)}">
                  <span>${esc(t)}</span>
                  <span class="muted">${state.items.filter(i => i.topic === t).length}</span>
                </button>
              `).join("")}
            </div>

            <button class="engine-card" data-action="open-engine" title="Engine &amp; Settings (${state.settings.usedToday}/${state.settings.dailyCap} today)">
              ${state.sidebarCollapsed
                ? `${ICONS.engine}<span class="dot ${state.settings.magicEnabled ? "working" : "paused"}" style="position:absolute;bottom:7px;right:7px;"></span>`
                : `<div style="display:flex;align-items:center;gap:8px;font-size:12.5px;font-weight:600;">
                     <span class="dot ${state.settings.magicEnabled ? "working" : "paused"}"></span>
                     <span class="engine-text">${state.settings.magicEnabled ? "Engine running" : "Engine paused"}</span>
                   </div>
                   <div class="muted engine-text" style="margin-top:4px;font-size:11.5px;">${state.settings.usedToday}/${state.settings.dailyCap} today · Settings &amp; queue →</div>`
              }
            </button>
          </aside>

          <main class="main-area">
            <header class="drop-header">
              <form class="drop-bar" data-action="inline-capture-form">
                <span style="color:var(--kyber);font-weight:700;font-size:15px;">+</span>
                <input name="raw" type="text" placeholder="Drop a URL (article, paper, LinkedIn, X) and hit Enter — Holocron handles the rest…">
                <button class="btn primary sm" type="submit">Send</button>
              </form>
              <div class="search-box">
                <input data-action="search-input" value="${esc(state.search)}" placeholder="Filter or search…">
              </div>
            </header>

            <div class="content-pad">
              ${state.tab === "library" ? renderLibrary() : state.tab === "sources" ? renderSources() : `
                <div class="section-bar">
                  <div style="display:flex;align-items:center;gap:10px;">
                    <h1 style="font-size:19px;">${esc(heading)}</h1>
                    ${state.topicFilter ? `<button class="btn ghost sm" data-action="c-topic" data-topic="">Clear</button>` : ""}
                  </div>
                  <span class="muted">Click any card to read · Drag reader edge to resize · Press [ to minimize menu</span>
                </div>

                ${visibleBlocked.map(renderInlineUnblock).join("")}

                <div class="bento-grid">
                  ${visibleCards.map(item => `
                    <article class="bento-card ${item.status === "working" ? "working" : ""}" data-action="open-item" data-id="${item.id}">
                      <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
                        <span class="pill ${item.status}"><span class="dot ${item.status}"></span> ${item.status === "working" ? "Processing" : item.topic}</span>
                        <span class="muted">${esc(item.readTime)}</span>
                      </div>
                      <div class="bento-title">${esc(item.title)}</div>
                      <div class="bento-body">${esc(item.brief)}</div>
                      <div class="bento-foot">
                        <span>${esc(item.host)} · ${esc(item.capturedAt)}</span>
                        <span>${item.takeaways.length ? `${item.takeaways.length} takeaways` : "Working quietly…"}</span>
                      </div>
                    </article>
                  `).join("")}
                </div>
              `}
            </div>
          </main>
        </div>
      </div>
    `;
  }

  /* ==========================================================================
     MOBILE VIEW (Bottom Tab Bar + Floating '+' + Clean Cards + Inline 5s Fix)
     ========================================================================== */
  function renderMobile() {
    const blocked = state.items.filter(i => i.status === "blocked");
    const working = state.items.filter(i => i.status === "working");
    const list = filteredItems();
    const title = state.tab === "home" ? "Home" : state.tab === "library" ? "Library" : "Sources";

    let content = "";
    if (state.tab === "library") content = renderLibrary();
    else if (state.tab === "sources") content = renderSources();
    else {
      content = `
        <div style="display:flex;gap:6px;overflow-x:auto;padding-bottom:10px;margin-bottom:4px;">
          ${[
            ["all", `All (${state.items.length})`],
            ["blocked", `5s fix (${blocked.length})`],
            ["ready", `Ready (${state.items.filter(i => i.status === "ready").length})`],
            ["working", `Working (${working.length})`],
          ].map(([k, lbl]) => `
            <button class="btn sm ${state.filter === k ? "primary" : ""}" style="flex:0 0 auto;" data-action="set-filter" data-filter="${k}">${lbl}</button>
          `).join("")}
        </div>
        ${list.map(item => `
          <div class="mob-card ${item.status === "blocked" ? "blocked" : ""}" data-action="open-item" data-id="${item.id}">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:6px;">
              <span class="pill ${item.status}"><span class="dot ${item.status}"></span> ${item.status === "blocked" ? "5s fix" : item.status === "working" ? "Working" : item.readTime}</span>
              <span class="muted">${esc(item.host)} · ${esc(item.capturedAt)}</span>
            </div>
            <div class="mob-card-title">${esc(item.title)}</div>
            <div class="mob-card-snip" style="${item.status === "blocked" ? "color:#f6d57a;" : ""}">${esc(item.status === "blocked" ? item.blockerPlain : item.brief)}</div>
          </div>
        `).join("")}
      `;
    }

    return `
      <div class="mobile-only">
        <header class="mob-header">
          <div style="display:flex;align-items:center;gap:9px;">
            ${holocronMark(state.settings.magicEnabled && working.length > 0)}
            <strong style="font-size:15px;">${title}</strong>
          </div>
          <button class="btn sm" style="border-radius:999px;" data-action="open-engine">
            <span class="dot ${state.settings.magicEnabled ? "working" : "paused"}"></span>
            <span>${state.settings.magicEnabled ? (working.length ? `${working.length} working` : "Live") : "Paused"}</span>
          </button>
        </header>

        <div class="mob-scroll">${content}</div>

        <button class="mob-fab" data-action="open-capture" aria-label="Send URL or note">+</button>

        <nav class="mob-tabbar" aria-label="Mobile navigation">
          <button class="${state.tab === "home" ? "active" : ""}" data-action="nav" data-tab="home">
            ${ICONS.home}<span>Home</span>
            ${blocked.length ? `<span class="mb-badge"></span>` : ""}
          </button>
          <button class="${state.tab === "library" ? "active" : ""}" data-action="nav" data-tab="library">
            ${ICONS.library}<span>Library</span>
          </button>
          <button class="${state.tab === "sources" ? "active" : ""}" data-action="nav" data-tab="sources">
            ${ICONS.sources}<span>Sources</span>
          </button>
          <button class="${state.engineOpen ? "active" : ""}" data-action="open-engine">
            ${ICONS.engine}<span>Engine</span>
          </button>
        </nav>
      </div>
    `;
  }

  function render() {
    document.body.classList.toggle("phone-preview", currentDevice === "phone");
    document.getElementById("ps-desktop").classList.toggle("active", currentDevice === "desktop");
    document.getElementById("ps-phone").classList.toggle("active", currentDevice === "phone");
    const v = VARIANTS.find(x => x.key === currentVariant);
    document.getElementById("ps-label").textContent = `${v.key} · ${v.name}`;
    document.getElementById("app").innerHTML =
      renderDesktop() +
      renderMobile() +
      renderReaderOverlay() +
      renderCaptureModal() +
      renderEngineDrawer();
  }

  document.addEventListener("submit", e => {
    const inlineForm = e.target.closest("[data-action='inline-capture-form']");
    if (inlineForm) {
      e.preventDefault();
      const input = inlineForm.querySelector("[name='raw']");
      const val = input ? input.value : "";
      if (input) input.value = "";
      capture(val);
      return;
    }
    const modalForm = e.target.closest("[data-action='modal-capture-form']");
    if (modalForm) {
      e.preventDefault();
      capture(modalForm.querySelector("[name='raw']")?.value || "", modalForm.querySelector("[name='note']")?.value || "");
    }
  });

  document.addEventListener("input", e => {
    const rawBox = e.target.closest("[data-draft-raw]");
    if (rawBox) {
      const id = Number(rawBox.getAttribute("data-draft-raw"));
      updateDraft(id, { raw: rawBox.value });
      rawBox.classList.toggle("expanded", Boolean(rawBox.value));
      const lbl = rawBox.closest(".inline-unblock").querySelector(`[data-detect-label="${id}"]`);
      if (lbl) lbl.textContent = detectSmart(rawBox.value).label;
      return;
    }
    const fieldEl = e.target.closest("[data-draft-field]");
    if (fieldEl) {
      updateDraft(Number(fieldEl.getAttribute("data-id")), { [fieldEl.getAttribute("data-draft-field")]: fieldEl.value });
      return;
    }
    const searchEl = e.target.closest("[data-action='search-input']");
    if (searchEl) {
      state.search = searchEl.value;
      saveState();
      render();
      const ref = document.querySelector("[data-action='search-input']");
      if (ref) { ref.focus(); ref.setSelectionRange(ref.value.length, ref.value.length); }
    }
  });

  document.addEventListener("change", e => {
    const d = e.target.closest("[data-action='set-depth']");
    if (d) { state.settings.depth = d.value; saveState(); toast(`Depth set to ${d.value}.`); render(); }
  });

  document.addEventListener("click", e => {
    if (e.target.matches(".overlay")) return closePanel();
    const el = e.target.closest("[data-action]");
    if (!el) return;
    const action = el.getAttribute("data-action");
    if (action === "nav") { state.tab = el.getAttribute("data-tab"); state.topicFilter = ""; state.activeItemId = null; saveState(); render(); }
    else if (action === "c-nav") { state.tab = el.getAttribute("data-tab"); state.filter = el.getAttribute("data-filter") || "all"; state.topicFilter = ""; state.activeItemId = null; saveState(); render(); }
    else if (action === "c-topic") { state.tab = "home"; state.filter = "all"; state.topicFilter = el.getAttribute("data-topic") || ""; saveState(); render(); }
    else if (action === "set-filter") { state.filter = el.getAttribute("data-filter"); saveState(); render(); }
    else if (action === "open-item") openPanel("reader", Number(el.dataset.id));
    else if (action === "reader-tab") { state.readerTab = el.getAttribute("data-rtab"); saveState(); render(); }
    else if (action === "open-capture") openPanel("capture");
    else if (action === "open-engine") openPanel("engine");
    else if (action === "close-overlays") closePanel();
    else if (action === "toggle-sidebar") { state.sidebarCollapsed = !state.sidebarCollapsed; saveState(); render(); }
    else if (action === "toggle-magic") { state.settings.magicEnabled = !state.settings.magicEnabled; saveState(); toast(state.settings.magicEnabled ? "Background magic running." : "Paused."); render(); }
    else if (action === "toggle-autofetch") { state.settings.autoFetchSubmitted = !state.settings.autoFetchSubmitted; saveState(); render(); }
    else if (action === "toggle-robots") { state.settings.robotsMode = state.settings.robotsMode === "browser-like" ? "strict" : "browser-like"; saveState(); render(); }
    else if (action === "unblock-submit") { submitUnblock(Number(el.getAttribute("data-id"))); }
    else if (action === "toggle-feed") {
      const f = state.feeds.find(x => x.id === el.getAttribute("data-feed"));
      if (f) { f.enabled = !f.enabled; f.lastPull = f.enabled ? "Active · next check in 15m" : "Paused"; saveState(); render(); }
    } else if (action === "add-feed") {
      state.feeds.push({ id: "f" + (state.feeds.length + 1), name: "Custom RSS Feed #" + state.feeds.length, kind: "RSS", cadence: "Every 6h", enabled: true, lastPull: "Queued", items: 0 });
      saveState(); toast("Feed added."); render();
    }
  });

  function cycle(delta) {
    const idx = VARIANTS.findIndex(v => v.key === currentVariant);
    currentVariant = VARIANTS[(idx + delta + VARIANTS.length) % VARIANTS.length].key;
    syncUrl();
    render();
  }
  document.getElementById("ps-prev").addEventListener("click", () => cycle(-1));
  document.getElementById("ps-next").addEventListener("click", () => cycle(1));
  document.getElementById("ps-desktop").addEventListener("click", () => { currentDevice = "desktop"; syncUrl(); render(); });
  document.getElementById("ps-phone").addEventListener("click", () => { currentDevice = "phone"; syncUrl(); render(); });
  document.getElementById("ps-reset").addEventListener("click", () => { state = initialData(); saveState(); toast("Demo state reset."); render(); });

  // Drag-to-resize Slide-Over Reader
  let resizeStart = null;
  document.addEventListener("pointerdown", e => {
    const handle = e.target.closest("#sheet-resizer");
    if (!handle || e.button !== 0) return;
    e.preventDefault();
    resizeStart = { x: e.clientX, width: state.sheetWidth };
    handle.setPointerCapture(e.pointerId);
    document.body.classList.add("resizing-sheet");
  });
  document.addEventListener("pointermove", e => {
    if (!resizeStart) return;
    const minW = 380;
    const maxW = Math.floor(window.innerWidth * 0.94);
    const nextW = Math.max(minW, Math.min(maxW, resizeStart.width + resizeStart.x - e.clientX));
    state.sheetWidth = nextW;
    const sheet = document.getElementById("reader-sheet");
    if (sheet) sheet.style.setProperty("--sheet-width", `${Math.round(nextW)}px`);
  });
  function finishResize() {
    if (!resizeStart) return;
    const changed = state.sheetWidth !== resizeStart.width;
    resizeStart = null;
    document.body.classList.remove("resizing-sheet");
    // Preserve the handle between clicks so double-click can reset the width.
    if (changed) {
      saveState();
      render();
    }
  }
  document.addEventListener("pointerup", finishResize);
  document.addEventListener("pointercancel", finishResize);
  document.addEventListener("dblclick", e => {
    if (!e.target.closest("#sheet-resizer")) return;
    state.sheetWidth = 640;
    saveState();
    render();
  });

  document.addEventListener("keydown", e => {
    if (e.key === "Escape" && !e.isComposing && history.state?.panel) {
      closePanel();
      return;
    }
    const tag = (e.target && e.target.tagName) ? e.target.tagName.toLowerCase() : "";
    if (tag === "input" || tag === "textarea" || tag === "select" || (e.target && e.target.isContentEditable)) return;
    if (e.key === "[") { e.preventDefault(); state.sidebarCollapsed = !state.sidebarCollapsed; saveState(); render(); }
    else if (e.key === "ArrowLeft") { e.preventDefault(); cycle(-1); }
    else if (e.key === "ArrowRight") { e.preventDefault(); cycle(1); }
  });

  render();
})();
</script>
</body>
</html>
"""


class PrototypeHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = urlsplit(self.path).path
        if path in ("/", ""):
            self.send_response(302)
            self.send_header("Location", "/prototype?variant=1")
            self.end_headers()
            return
        if path == "/prototype":
            payload = PROTOTYPE_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        self.send_response(404)
        self.end_headers()

    def log_message(self, fmt, *args):
        return


def main():
    parser = argparse.ArgumentParser(description="Run throwaway Holocron UX/UI prototype server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8777)
    args = parser.parse_args()
    with ThreadingHTTPServer((args.host, args.port), PrototypeHandler) as server:
        print(f"Holocron UI Prototype (Unified Hybrid) running at http://{args.host}:{server.server_port}/prototype?variant=1", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
