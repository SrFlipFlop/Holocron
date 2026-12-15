# Holocron UX/UI Redesign — Validated Prototype Verdict

Status: owner-validated prototype direction, 2026-12-16.
Primary-source interactive prototype: `holocron/prototype_ui.py` on branch `ux-ui-redesign` (run with `python3 -m holocron.prototype_ui` → `http://127.0.0.1:8777/prototype?variant=1`).

> **Throwaway rule:** `holocron/prototype_ui.py` is a primary-source interactive prototype for reference during implementation. Remove it from `ux-ui-redesign` before merging into `main`; preserve its commit in git history.

## Problem this redesign solves

Testing the existing workspace (`workspace.py`, `reader_ui.py`, `recovery_ui.py`, `runtime.py`) exposed four core UX failures:

1. **Inverted information architecture:** 7 equal technical tabs (`Map`, `Inbox`, `Review`, `Library`, `Sources`, `Processing & usage`, `Settings`) opening on an empty `Map` with a collapsed capture box.
2. **Noisy/cryptic background state:** Fresh installs greet the owner with a yellow *"Background analysis is paused"* warning and require manually typing comma-separated hostnames and multiple consent checkboxes in Settings before anything happens.
3. **High-friction failure recovery:** Failed source items stack three separate recovery forms and lead into a 6-field form + mandatory second review page without clearly stating in one plain line *why* acquisition stopped.
4. **Desktop/mobile mismatch:** Earlier layouts either wasted horizontal desktop space (`max-width` dead margins) or crowded mobile headers and hid essential card details.

## Validated design verdict (Rounds 1–3)

The owner evaluated 3 rounds of live interactive browser prototypes on both desktop and phone viewports and converged on the **Unified Hybrid (B + C + A)**:

### Visual direction
- Sleek modern dark app aesthetic (Linear / Perplexity / Arc craft) with **subtle Star Wars Holocron accents** — Kyber blue (`#4cc9f0`) for active background work/focus and Holocron warm gold (`#e6b84c`) for items needing 5-second attention and brand trim. Refined, not neon sci-fi.

### Desktop layout (100% viewport utilization)
- **Collapsible left sidebar** (`236px` expanded ↔ `64px` minimized icon rail via `«`/`»` button or `[` key):
  - Primary spaces: **Home**, **Library**, **Sources** (cleanly scales to Wiki/Map in Slices 2–3 and 15-min focus/Teacher in Slices 4–5).
  - Quick Status views (`Needs 5s fix`, `Ready`, `Working`) and Topic filters.
  - Pinned clickable **Engine status** widget at the bottom (live status dot + daily usage) opening a rich slide-over **Background Engine & Settings** drawer.
- **Always-visible instant URL drop bar** pinned at the top of the workspace (paste single URL or multiline batch + hit Enter — no modal click required) paired with quick filter/search.
- **Inline 5-second unblock strip** right at the top of `Home` whenever an item is blocked:
  - One plain-English reason explaining the failure (e.g., *"LinkedIn requires sign-in, so Holocron couldn't read this post automatically."*).
  - `1. Open ↗` ordinary link to the original page.
  - **One smart input box** that auto-detects direct article URL, URL + pasted text, or standalone pasted text, silently autosaving locally (`#24` draft backend).
  - Single **Unblock & analyze** button with concise inline data-boundary notice.
  - Optional title, attribution, coverage, and private note collapsed behind **More details**.
- **Full-width Bento card grid** for ready and processing source items (no permanent 50/50 split-pane repeating the same list).
- **Drag-resizable Slide-Over Reader** when clicking any card:
  - Draggable left-edge resize handle (`380px` up to `94vw`, double-click to reset to `640px`, persisted preference).
  - Automatically switches to a 2-column reading layout (Summary left, Key Takeaways + quotes right) when dragged wide (`>= 820px`).
  - Clean `Brief / Fuller / Retained Text` tabs, source-linked supporting quotes, and visually distinct private notes.

### Mobile layout (`<= 860px`)
- Sidebar hidden; replaced by a clean single-row top header (`Holocron` + clickable live status pill).
- Spacious single-column touch cards showing full title + 2-line summary or plain-English blocker (no truncated/hidden table columns).
- **Fixed bottom tab bar**: `Home`, `Library`, `Sources`, `Engine`.
- **Floating `+` action button** opening a bottom-sheet capture modal for effortless one-thumb URL/note submission.
- Tapping any card opens a full-screen slide-over reader or 5-second unblock sheet.

## Open policy decision (tracked as HITL issue)

During UX alignment, the owner expressed wanting captured links to *"work like if I was accessing it in a regular browser"* without manual per-domain allowlist friction or `robots.txt` handicaps. Because changing domain allowlist and `robots.txt` rules alters settled policy in `docs/grill.md`, `docs/specs/0002-ingestion-and-source-understanding.md`, and `#23`, that policy change is tracked as an explicit HITL decision issue before modifying fetch-policy code.
