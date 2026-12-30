# Holocron UX/UI Rethink Prototypes (Issue #87)

Interactive multi-round browser prototypes built in an isolated branch (`prototype/87-ux-rethink`) to discover the best UX/UI for Holocron before making production changes.

All content, timing, provider calls, and usage counts are **synthetic and in-memory only**.

## Run

```bash
python3 holocron/prototype_ux_rethink/serve.py --port 48787
```

> **Selected direction:** **R3-A · Wiki Prism** — see [DECISION.md](./DECISION.md) for the full validated UX/UI rationale and next-step breakdown. All Round 1, Round 2, and Round 3 concepts remain preserved on branch `prototype/87-ux-rethink`.

### Round 3 — Refined Finalists (current default)
- **R3-A · Wiki Prism (recommended):** `http://127.0.0.1:48787/prototype/ux-rethink/?variant=R3-A`
- **R3-B · Clean Desk (minimalist):** `http://127.0.0.1:48787/prototype/ux-rethink/?variant=R3-B`

### Round 2 — Preserved Hybrids
- **R2-A · Wiki Prism:** `http://127.0.0.1:48787/prototype/ux-rethink/?variant=R2-A`
- **R2-B · Clean Desk:** `http://127.0.0.1:48787/prototype/ux-rethink/?variant=R2-B`
- **R2-C · Atlas Wiki:** `http://127.0.0.1:48787/prototype/ux-rethink/?variant=R2-C`

### Round 1 — Preserved for Comparison
Toggle **`R3 | R2 | R1`** in the bottom switcher pill, or visit `?variant=A` (Archive), `?variant=B` (Instrument), or `?variant=C` (Prism).

## Round 3 Refinements (from Round 2 Owner Feedback)

- **Today `✓ Mark read` + `Archive`:** Added an explicit **Mark read** button next to **Dismiss** on Today rows (and inside the Wikipedia Reader bar). Both record reversible entries in a new **Archive** tab (`All | Read | Dismissed`) with timestamps, **Restore to Today**, and an **Undo** toast action.
- **Zero-glitch live updates:** Replaced full-page `innerHTML` re-renders on background ticks with a persistent shell (`header` / `main` / `mob-nav`) and targeted in-place DOM patching (`[data-live-bar]`, `[data-live-pct]`, `[data-live-stage]`, `[data-r3-queue-zone]`, `[data-r3-lib-results]`, `[data-r3-map-zone]`, `[data-r3-usage-zone]`). Removed fade-in animation from data updates.
- **Complete `Needs Fix` recovery:** Restored external links (`Open original ↗` / `Open LinkedIn post ↗`) on both compact Today cards and full Recovery Workbench pages. Oversized HTML shows the exact `512 KB` vs `4 MB` gauge, separate `40,000`-char extraction note, and manual paste fallback; sign-in blocked social posts offer a 2-step flow with a 3-way scope picker and sample post helper.
- **Natural 2-button Capture bar (`Capture` + `Advanced`):** Focusing the empty top input no longer pops open advanced options. Pasting a single URL and clicking **Capture** (or pressing Enter) queues immediately; typing plain words shows a clean search-only dropdown; **Advanced** (or pasting multiline/social text) opens batch, social scope, prose, presets, and local private note controls.
- **Upgraded Knowledge Map:** Added 4 subtle domain quadrant regions, curved quadratic Bezier edges, active-node focus highlighting/dimming, pill-backed labels preventing line collisions, a status/edge legend, and a structured Inspector with clickable neighbors and topic summaries.

## Round 1 Owner Feedback Summary

- Best directions: **B (Instrument)** and **C (Prism)**.
- Loved from **C**: Simplicity, clean header, metadata presentation, and the Constellation / Knowledge Map for connecting related knowledge.
- Loved from **B**: Usability, rich Engine settings, telemetry, and folder-like Library feel.
- Fixed from **C**: Replaced cramped stacked reading panes with calm **Wikipedia-style full-page reading**, and upgraded **Engine settings** to full B-grade capability.
- Fixed from **B**: Removed the sparse 4-button left sidebar, and redesigned **Library** to scale cleanly to **1,000+ items** (with a working **"Preview 1,000-item scale"** toggle and direct bridge to the Knowledge Map).

## Round 2 Comparison

| Concept | Visual Feel | Wikipedia Reader Layout | 1,000-Item Library Strategy |
| --- | --- | --- | --- |
| **R2-A · Wiki Prism** | C's nocturnal dark (`#070911`), Kyber + gold | Classic **3-column Wikipedia** (TOC · `70ch` doc w/ `[1]` jumps & `↩ return` · Infobox) | **Domain → Topic Folder Tree** + paginated sortable table + Map bridge |
| **R2-B · Clean Desk** | B's crisp slate (`#0A0C10`), 1px hairlines | **Single-column Wikipedia** + sticky jump bar + inline expandable `[1]` quote callouts | **Topic Cluster Ribbon** + `Group By` (`Topic`/`Domain`/`Status`/`Flat`) + `List | Map` toggle |
| **R2-C · Atlas Wiki** | Warm slate (`#0B0D12`), serif titles + sans body | **2-column Wikipedia** (doc + Related & Rabbit-Hole rail) | **Unified 3-Mode Explorer** (`Topic Shelves` | `Compact Table` | `Knowledge Map`) |
