# Holocron UX/UI Rethink Prototypes (Issue #87)

Three radically different, interactive browser concepts built in an isolated branch (`prototype/87-ux-rethink`) to rethink Holocron before making production changes.

All content, timing, provider calls, and usage counts are **synthetic and in-memory only**. No live inference calls, private captures, or database writes occur.

## Run

```bash
python3 holocron/prototype_ux_rethink/serve.py --port 48787
```

- **Concept A — Archive:** `http://127.0.0.1:48787/prototype/ux-rethink/?variant=A`
- **Concept B — Instrument:** `http://127.0.0.1:48787/prototype/ux-rethink/?variant=B`
- **Concept C — Prism:** `http://127.0.0.1:48787/prototype/ux-rethink/?variant=C`

Use the floating bottom bar or `←` / `→` arrow keys (when not typing) to switch concepts. Each concept keeps its own independent in-memory dataset; click **Reset** to restore the initial state.

## Design Hypotheses

| Concept | Center of Gravity | Reader Architecture | Visual Identity | Best For | Key Trade-off |
| --- | --- | --- | --- | --- | --- |
| **A · Archive** | Curated ~15-minute Daily Edition | Full-page editorial document (`68ch` serif) + quiet right-hand **Evidence Margin** | Warm obsidian (`#0D0C0B`), alabaster ink, `Newsreader` serif, burnished gold & glacier blue | Deep, calm reading and careful citation checking | Queue disappears while reading; more trips back for batch triage |
| **B · Instrument** | Unified Today & Live Queue | Persistent index pane + **full-height native reader / recovery canvas** (`Focus` toggle) | Crisp slate (`#090B10`), hairline dividers, `Inter` + `JetBrains Mono`, Kyber & amber | Fast triage, watching batches, keyboard (`J`/`K`) navigation, dense Engine console | Higher chrome density on smaller laptops |
| **C · Prism** | Asymmetric Daily Prism + Live Pulse | **Horizontally stacked spatial panes** (Synthesis → Original → Topic) + zero sidebar | Nocturnal void (`#070911`), faceted translucent panels, morphing **Omni-Lens**, interactive SVG Constellation | Continuous non-linear exploration across sources and topics | Stacked horizontal panes require deliberate scrolling/trail awareness |

None of the three concepts use a right-hand slide-over drawer.

## What to Try

1. **Live background updates (#84):** Wait ~6 seconds after opening — *Memory-Safe Parsers* advances from `46% analyzing` to `Ready` automatically without reloading or stealing focus.
2. **Oversized article recovery (#85):** Find *Incremental Static Analysis* (hit the 512 KB HTML limit) and approve the **one-time 4 MB download**. Global defaults stay 512 KB; extraction caps separately at 40,000 chars (`truncated`).
3. **Universal & social capture (#83, #88, #89):** Click the sample presets (*Single URL*, *Mixed batch*, *LinkedIn post w/ links*, *Oversized HTML URL*, *Plain excerpt*). Verify invalid lines stay editable after submitting a mixed batch and that social posts require choosing *Article only / Post only / Both*.
4. **Citations & Original Text (#87):** Open *Test-Time Compute Scaling*, compare Brief / Detailed / Takeaways / Original, and click any citation to inspect its exact retained passage.
5. **Unresolved disagreement:** Inspect *AI Economics & Capex* in Atlas / Knowledge / Constellation to compare Brookings (full text) vs. NBER (abstract-only).
6. **Engine & Antigravity CLI (#86, #90):** Open Engine, switch between **ChatGPT** (provider-reported tokens) and **Antigravity CLI** (isolated mode, local estimate), refresh models, and pause/resume background analysis.
