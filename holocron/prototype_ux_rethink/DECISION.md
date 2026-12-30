# Holocron UX/UI Rethink — Design Decision (Issue #87)

**Selected Direction:** **R3-A · Wiki Prism**  
**Branch:** `prototype/87-ux-rethink` (isolated prototype study; no production changes merged to `main`)  
**Evaluation:** Completed across 3 iterative browser-prototype rounds with owner feedback after each round.

## Why R3-A · Wiki Prism Won

R3-A combines the simplicity and spatial clarity of Round 1's **Prism** concept with the full usability, telemetry, and Engine depth of **Instrument**, while replacing cramped stacked reading panes and sparse sidebars with calm, Wikipedia-style full-page reading and a folder-based Library that scales cleanly to 1,000+ items.

## Validated UX/UI Decisions

1. **Navigation & Shell**
   - Zero left sidebar; persistent sticky top header containing brand mark, primary pill nav (`Today`, `Library`, `Map`, `Engine`), natural 2-button Capture/Search bar, and live Engine status chip.
   - Intentional mobile bottom navigation (`<= 820px`) with full-width stacked reading flow.
   - Zero right-hand slide-over reader drawers.

2. **Universal Capture & Search Bar (`Capture` + `Advanced`)**
   - Focusing an empty top input opens nothing (no unsolicited modal/popover).
   - Pasting a single `http(s)` URL and clicking **Capture** (or pressing `Enter`) queues immediately without a popup; duplicates show a concise 1-line inline notice (`Already saved` + `Open page` / `Dismiss`).
   - Typing non-URL keywords opens a compact, search-only dropdown.
   - Clicking **Advanced** (or pasting multiline batches / social posts containing URLs + commentary) opens the contextual drawer with line-by-line batch validation (invalid lines remain editable), 3-way social evidence scope (`Article only`, `Post only`, `Both items`), owner-supplied excerpts with explicit coverage (`full` / `excerpt` / `abstract-only`), and a separate local-only **Personal note** field excluded from inference.

3. **Today Reading Selection & Reversible Archive**
   - Budgeted daily list with three clear actions per row: **Read page**, **✓ Mark read**, and **Dismiss**.
   - **✓ Mark read** is also available in the Wikipedia Reader top bar.
   - Neither **Mark read** nor **Dismiss** makes items vanish silently: both trigger an **Undo** toast and move the item into a dedicated **Archive** tab (`All | Read | Dismissed`) with timestamps and one-click **Restore to Today**.

4. **Glitch-Free Live Background Updates**
   - Persistent shell (`header` / `main` / `mob-nav`) with targeted in-place DOM patching (`[data-live-bar]`, `[data-live-pct]`, `[data-live-stage]`, queue zone, library results, map zone, and Engine usage zone).
   - No full-page `innerHTML` replacement or fade-in animation during background ticks, preserving focus, scroll position, and smooth progress-bar transitions.

5. **Complete `Needs Fix` Recovery**
   - Each Recovery card and Recovery Workbench displays **exactly one** external link button (`Open original ↗` / `Open LinkedIn post ↗`) rather than duplicating the URL above the button.
   - Oversized HTML items (`src-8` pattern): visual `512 KB` default vs `4.00 MB` one-time override gauge, explicit note about the separate `40,000`-character text extraction limit (`truncated` coverage), one-time retry button, and manual text paste fallback with coverage selector and local-only private note.
   - Sign-in blocked social posts (`src-9` pattern): clear 2-step flow without scraping or importing cookies, single external button to open the post, direct URL / pasted post input, and inline 3-way scope picker when pasted text contains links.

6. **Wikipedia-Style 3-Column Reader**
   - Sticky left Table of Contents (`Overview`, `Takeaways`, `Detailed Explanation`, `Claims & Citations`, `Original Source`, `See Also`, `Personal Note`).
   - Calm `~70ch` central column with typed takeaways (`claim` / `interpretation` / `application`), inline `[N]` citation jumps to exact retained passages with a `↩ Return to claim` control, explicit coverage boundary warnings, separate Discovery Context attribution, and local-only Personal Note.
   - Sticky right Infobox with publisher, authors, published date, read time, coverage, and live-updating Rating sliders.

7. **1,000-Item Scalable Library & Knowledge Map Bridge**
   - Domain → Topic collapsible/browsable folder tree paired with a paginated, sortable table (verified with the 1,000-item synthetic scale toggle).
   - Direct bridge to the interactive **Knowledge Map** featuring 4 domain quadrants (`AI Research`, `Cybersecurity`, `Economics`, `Software Engineering`), curved quadratic Bezier edges, active-node focus highlighting/dimming, pill-backed labels preventing line collisions, status/edge legend, and a structured Inspector for both Topic clusters (including unresolved disagreements) and Source items (with clickable neighbor relationships).

8. **Dedicated Engine Settings & Honest Usage Accounting**
   - Side-by-side provider cards for **ChatGPT** (`chatgpt_auth`, provider-reported measured tokens) and **Google Antigravity** (`agy` headless CLI opt-in isolated inference, local estimate / unavailable usage).
   - Refreshable model picker, connection and usage-consent toggles, explanation depth (`Modest` / `Fuller` / `Deep`), daily reading budget, allowed background hours & timezone, rolling 24h workload cap (explicitly an operational brake, not a provider balance), personal capture/safety policy controls, saved host approvals, and attempt/usage ledger keeping interrupted/failed runs visible.

## Preserved Prototype Alternatives

All explored options remain preserved intact on branch `prototype/87-ux-rethink` (accessible via the bottom `R3 | R2 | R1` switcher) so every trade-off remains inspectable without cluttering `main`:

- **Round 3:** `R3-A · Wiki Prism` (**selected**), `R3-B · Clean Desk` (minimalist runner-up)
- **Round 2:** `R2-A · Wiki Prism`, `R2-B · Clean Desk`, `R2-C · Atlas Wiki`
- **Round 1:** `A · Archive`, `B · Instrument`, `C · Prism`

## Suggested Next Step (Production Implementation)

When ready to implement in production, break `R3-A · Wiki Prism` into focused vertical slices aligned with issues `#83`–`#90` rather than a single giant rewrite: shell + persistent live patching (`#84`), 2-button Capture / Advanced (`#83`, `#88`, `#89`), Recovery Workbench (`#85`), Wikipedia Reader + Today/Archive (`#87`), Engine Console (`#86`, `#90`), and Folder-Tree Library + Knowledge Map bridge.
