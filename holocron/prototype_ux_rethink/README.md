# Holocron UX/UI Rethink Prototypes (Issue #87)

Interactive multi-round browser prototypes built in an isolated branch (`prototype/87-ux-rethink`) to discover the best UX/UI for Holocron before making production changes.

All content, timing, provider calls, and usage counts are **synthetic and in-memory only**.

## Run

```bash
python3 holocron/prototype_ux_rethink/serve.py --port 48787
```

### Round 2 — Hybrids (combining C's simplicity + B's usability + Wikipedia reading)
- **R2-A · Wiki Prism:** `http://127.0.0.1:48787/prototype/ux-rethink/?variant=R2-A`
- **R2-B · Clean Desk:** `http://127.0.0.1:48787/prototype/ux-rethink/?variant=R2-B`
- **R2-C · Atlas Wiki:** `http://127.0.0.1:48787/prototype/ux-rethink/?variant=R2-C`

### Round 1 — Preserved for Comparison
Toggle **`R1`** in the bottom switcher pill, or visit `?variant=A` (Archive), `?variant=B` (Instrument), or `?variant=C` (Prism).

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
