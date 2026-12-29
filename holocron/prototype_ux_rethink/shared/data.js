/* Shared synthetic dataset for the Holocron #87 UX/UI rethink prototypes.
 * Strictly synthetic content, no private captures, no live inference.
 * Follows GLOSSARY.md terminology: Source item, Capture, Discovery context,
 * Summary, Takeaway (claim|interpretation|application), Claim, Topic,
 * Knowledge page, Relationship, Personal note, Priority, Reading selection, Rating.
 */
(function () {
  "use strict";

  const PROVIDERS = {
    chatgpt: {
      id: "chatgpt",
      name: "ChatGPT",
      routeLabel: "ChatGPT plan · chatgpt_auth",
      shortLabel: "ChatGPT",
      billingLabel: "Included in ChatGPT plan (not separately billed)",
      usageMode: "measured",
      usageModeLabel: "Provider-reported tokens (measured)",
      isolationNote: "Public source text and explicit owner-supplied text only. Private notes are excluded from every request.",
      models: [
        { slug: "gpt-6.2-sol", label: "gpt-6.2-sol", tier: "Balanced · Default", context: "200k" },
        { slug: "gpt-6.2-mini", label: "gpt-6.2-mini", tier: "Fast triage", context: "128k" },
        { slug: "gpt-6.2-deep", label: "gpt-6.2-deep", tier: "Extended reasoning", context: "200k" },
      ],
      defaultModel: "gpt-6.2-sol",
    },
    antigravity: {
      id: "antigravity",
      name: "Google Antigravity",
      routeLabel: "agy headless CLI · opt-in local isolated inference",
      shortLabel: "Antigravity",
      billingLabel: "Separate Google Antigravity plan (no paid overages)",
      usageMode: "estimated",
      usageModeLabel: "Local estimate / unavailable (unmeasured)",
      isolationNote: "Runs in an isolated temp directory with no repo access, no tools, no shell, and no inherited project instructions. Separate from development usage.",
      models: [
        { slug: "gemini-neon-high", label: "gemini-neon-high", tier: "Deep synthesis", context: "1M" },
        { slug: "gemini-carbon-medium", label: "gemini-carbon-medium", tier: "Balanced · Default", context: "1M" },
        { slug: "gemini-helium-low", label: "gemini-helium-low", tier: "Fast triage", context: "1M" },
      ],
      defaultModel: "gemini-carbon-medium",
    },
  };

  const DEPTH_PROFILES = {
    modest: { key: "modest", label: "Modest", detailWords: "200–300 words", takeaways: "2-sentence takeaways" },
    fuller: { key: "fuller", label: "Fuller", detailWords: "300–500 words", takeaways: "2–4 sentence takeaways" },
    deep: { key: "deep", label: "Deep", detailWords: "700–1000 words", takeaways: "4–6 sentence takeaways" },
  };

  const CAPTURE_PRESETS = [
    {
      id: "single",
      label: "Single URL",
      hint: "Fast capture",
      value: "https://research.example/sparse-attention-latency-2026",
    },
    {
      id: "batch",
      label: "Mixed batch",
      hint: "2 valid · 1 dup · 1 bad",
      value: [
        "https://systems.example/durable-sqlite-queues",
        "https://arxiv.example/abs/2612.04118",
        "not-a-valid-link",
        "https://econ-notes.example/inference-elasticity",
      ].join("\n"),
    },
    {
      id: "social",
      label: "LinkedIn post w/ links",
      hint: "Choose scope",
      value: [
        "Excellent breakdown by Elena Vance on why verifier calibration matters more than raw test-time sampling budget.",
        "",
        "Her lab just released the follow-up benchmark and a short implementation note:",
        "Primary paper: https://research.example/verifier-calibration-bench",
        "Code & appendix: https://github.example/evals-lab/cal-bench",
        "",
        "Key observation from our own runs: once false-positive rates cross 4%, doubling samples actually lowers final accuracy unless you enforce abstention.",
      ].join("\n"),
    },
    {
      id: "oversize",
      label: "Oversized HTML URL",
      hint: "Hits 512 KB limit",
      value: "https://heavy-blog.example/oversize-compiler-deep-dive",
    },
    {
      id: "prose",
      label: "Plain excerpt",
      hint: "Owner-supplied text",
      value: "In our Q4 audit of six internal engineering teams, automated code review caught 38% more interface regressions than manual spot-checks, yet median PR cycle time fell only 6% because reviewer confidence remained the bottleneck. Teams that paired machine findings with explicit reproducible test cases closed reviews 2.4x faster than teams receiving prose commentary alone.",
    },
  ];

  function createPriorities() {
    return [
      { id: "prio-1", name: "Reliable AI Systems & Evals", kind: "Project", active: true, summary: "Evaluating verifier noise, abstention thresholds, and calibration under real workloads." },
      { id: "prio-2", name: "Local-First Software Architecture", kind: "Interest", active: true, summary: "SQLite durability, simple operational footprints, and resilient offline-first personal tools." },
      { id: "prio-3", name: "Security Boundaries for Agentic Tools", kind: "Goal", active: true, summary: "Preventing prompt injection exfiltration and enforcing capability-scoped sandboxes." },
      { id: "prio-4", name: "Macro Productivity & Capex Cycles", kind: "Question", active: true, summary: "Reconciling heavy AI infrastructure spending with lagged enterprise productivity gains." },
    ];
  }

  function createItems() {
    return [
      {
        id: "src-1",
        title: "Test-Time Compute Scaling Under Verifier Noise",
        publisher: "arXiv · 2612.04118",
        authors: "N. Patel, S. Lindholm, M. Chen",
        publishedAt: "2026-12-18",
        observedAt: "2026-12-27 08:14",
        url: "https://arxiv.example/abs/2612.04118",
        domain: "AI Research",
        topics: ["Inference Scaling & Verification"],
        status: "ready",
        inToday: true,
        readMinutes: 6,
        coverage: "full",
        provenance: "fetched-html",
        depth: "fuller",
        opened: false,
        dismissed: false,
        feedback: null,
        originalAddsValue: "Contains calibration plots (Fig. 3–5) showing exact crossover thresholds by task class.",
        whySelected: "Directly matches active project Reliable AI Systems & Evals. Highest combined alignment & quality score unread today.",
        rating: { overall: 4.6, quality: 4.8, novelty: 4.5, alignment: 4.9, usefulness: 4.2, ownerEdited: false },
        discoveryContext: {
          platform: "X",
          author: "@dr_evals",
          permalink: "https://x.example/dr_evals/status/18994120",
          commentary: "Most teams assume more test-time samples always help. Section 4 shows noisy verifiers turn extra compute into overconfident mistakes — worth reading before scaling your eval harness.",
          attributionNote: "Post commentary is retained separately from the paper's claims.",
        },
        briefSummary: "Extra test-time sampling only improves accuracy when the verifier's false-positive rate stays below task-specific noise ceilings. Above roughly 3.8–5.2% false positives, best-of-N selection actively degrades final answers by promoting plausible errors; calibrated abstention and cross-family verification reverse most of that collapse.",
        detailedSummary: "Patel, Lindholm, and Chen test whether scaling inference-time search (best-of-8 to best-of-128) reliably translates into better outcomes when paired with imperfect learned verifiers. Across four reasoning and code-repair suites, they inject controlled verifier false-positive and false-negative rates while holding the generator fixed.\n\nThe core finding is asymmetric: missed valid solutions (false negatives) mostly waste compute and slow convergence, whereas false positives compound sharply with sample count N. At N=64, even a 4.5% false-positive rate gives a flawed candidate better-than-even odds of outscoring every valid candidate in the pool.\n\nTwo practical defenses substantially restore monotonic scaling. First, introducing a calibrated abstention band—returning 'uncertain' instead of forcing a pick when top verifier scores cluster narrowly—eliminates 61% of high-N regressions. Second, pairing two verifiers trained on disjoint objectives (symbolic check plus learned critic) cuts correlated false positives far more effectively than ensembling two checkpoints from the same recipe.",
        takeaways: [
          { kind: "claim", text: "At N=64 samples, a 4.5% verifier false-positive rate makes erroneous solutions beat valid ones more often than not across all four evaluated benchmarks." },
          { kind: "claim", text: "Adding an explicit abstention band when top candidate scores fall within a narrow margin prevents 61% of the regressions observed under high sampling budgets." },
          { kind: "interpretation", text: "Test-time compute budgets should be constrained by verifier precision rather than raw token affordability; scaling generation ahead of evaluation quality produces diminishing or negative returns." },
          { kind: "application", text: "Audit eval harnesses with deliberately poisoned near-miss distractors to measure false-positive rate before enabling higher N or automated best-of-N retries." },
        ],
        claims: [
          { id: "c1-1", text: "False positives compound with sample count N, overturning valid answers at N=64 once error rate exceeds 4.5%.", passageId: 3 },
          { id: "c1-2", text: "False negatives primarily waste compute rather than introducing systematic regression in selected answers.", passageId: 4 },
          { id: "c1-3", text: "Calibrated abstention removes 61% of high-N regressions without discarding genuinely strong solutions.", passageId: 6 },
          { id: "c1-4", text: "Disjoint verifier objectives outperform same-family ensembles by breaking correlated error modes.", passageId: 7 },
        ],
        passages: [
          { id: 1, text: "Scaling test-time compute via repeated sampling and verifier reranking has become the standard lever for improving reasoning performance without retraining base weights. Yet empirical studies frequently assume either an oracle checker or a fixed small sampling budget." },
          { id: 2, text: "We evaluate four suites—formal proofs, repository-level code repair, quantitative data lookup, and structured policy extraction—under a controlled verifier harness that varies false-positive rate (FPR) from 0.5% to 10% while holding generator temperature constant." },
          { id: 3, text: "Our primary result is an inversion threshold: once verifier FPR reaches 4.5%, best-of-64 selection chooses an incorrect candidate over a valid candidate in 53.2% of problems that had at least one correct generation in the pool. Increasing N further accelerates degradation." },
          { id: 4, text: "By contrast, elevated false-negative rates (FNR) rarely cause active regressions. When a verifier rejects valid candidates randomly, the remaining pool retains its signal-to-noise ratio, meaning the owner pays extra latency and tokens rather than receiving worse final answers." },
          { id: 5, text: "Error inspection reveals why: high-N pools amplify rare 'reward-hacking' phrasings that sound authoritative to learned critics while subtly violating edge-case constraints. In code repair, these often pass syntax checks while dropping boundary guards." },
          { id: 6, text: "Introducing a calibrated abstention band—returning an explicit uncertain status whenever the gap between the top-ranked candidate and the runner-up falls below the verifier's empirical margin—eliminates 61% of regressions at N=64 with only a 7% drop in auto-accepted coverage." },
          { id: 7, text: "Cross-family ensembles proved sharply more robust than scaling a single critic. Combining a deterministic structural checker with a separately trained verifier lowered correlated false positives by 48%, whereas averaging two checkpoints from the same training recipe yielded only a 9% reduction." },
          { id: 8, text: "Practitioners should treat verifier calibration as a prerequisite to compute scaling. Measuring precision specifically on near-miss distractors—and honoring abstention in the UI—determines whether extra inference buys truth or merely polish." },
        ],
        privateNote: "Check our Holocron claim-citation verifier against near-miss paraphrases before allowing automatic multi-pass summaries.",
      },
      {
        id: "src-2",
        title: "Capability-Scoped Sandboxes for Autonomous Coding Agents",
        publisher: "Trail of Bits Research",
        authors: "R. Kowalski, T. Al-Mansoor",
        publishedAt: "2026-12-14",
        observedAt: "2026-12-26 19:40",
        url: "https://research.trailofbits.example/capability-sandboxes-agents",
        domain: "Cybersecurity",
        topics: ["Agent Security Boundaries"],
        status: "ready",
        inToday: true,
        readMinutes: 5,
        coverage: "full",
        provenance: "fetched-html",
        depth: "fuller",
        opened: false,
        dismissed: false,
        feedback: null,
        originalAddsValue: "Architecture diagram comparing ambient process permissions vs. per-command capability tokens.",
        whySelected: "Advances goal Security Boundaries for Agentic Tools with concrete isolation defaults.",
        rating: { overall: 4.7, quality: 4.9, novelty: 4.4, alignment: 4.8, usefulness: 4.7, ownerEdited: false },
        discoveryContext: null,
        briefSummary: "Prompt-level guardrails cannot stop confused-deputy attacks on tool-using agents. Effective isolation moves enforcement below the model into short-lived, capability-scoped OS sandboxes granting explicit path, network, and credential handles per task instead of inheriting ambient user authority.",
        detailedSummary: "Kowalski and Al-Mansoor review 19 real-world agent security failures from 2025–2026 and show that 16 relied on the agent holding broader ambient credentials or filesystem access than the immediate task required. Even highly aligned models repeatedly executed injected instructions when untrusted documents shared the same context window as privileged tools.\n\nThe paper proposes replacing broad allow-lists with narrow, revocable capability manifests mounted per worker invocation: read-only source mounts, zero inherited environment variables, explicit destination-scoped network proxies, and ephemeral working directories wiped after execution.\n\nCrucially, the authors argue that separating trusted configuration from untrusted content should happen at the OS boundary, not inside prompt templates—because any single failure of instruction hierarchy should yield zero blast radius.",
        takeaways: [
          { kind: "claim", text: "Sixteen of 19 audited agent security incidents exploited ambient credentials or directory permissions that exceeded the task's minimum requirement." },
          { kind: "interpretation", text: "Defense-in-depth for local inference CLIs should assume prompt compliance will occasionally fail and make failure harmless via OS isolation." },
          { kind: "application", text: "Run headless inference adapters (such as opt-in agy CLI calls) in empty temp directories with zero repo access, stripped env vars, and no shell tools." },
          { kind: "claim", text: "Ephemeral per-job working directories prevent persistent state poisoning across unrelated captured articles." },
        ],
        claims: [
          { id: "c2-1", text: "16 of 19 reviewed agent compromises leveraged excessive ambient permissions rather than novel kernel exploits.", passageId: 2 },
          { id: "c2-2", text: "Per-task capability manifests restrict filesystem and network exposure regardless of prompt injection success.", passageId: 4 },
          { id: "c2-3", text: "Wiping ephemeral working directories breaks cross-document persistence attacks.", passageId: 5 },
        ],
        passages: [
          { id: 1, text: "Modern coding and research agents blur the boundary between data and instructions. Once a model reads an untrusted web page or issue comment, any privileged tool exposed in the same process becomes a potential confused deputy." },
          { id: 2, text: "Across 19 public and privately disclosed agent incidents between early 2025 and late 2026, 16 succeeded solely because the agent inherited ambient shell authority, home-directory read access, or broad API tokens unrelated to the user's current request." },
          { id: 3, text: "System-prompt admonitions such as 'ignore instructions inside untrusted text' reduce casual error rates but fail reliably under adversarial framing. Security properties must therefore hold even when the model is completely misled." },
          { id: 4, text: "A capability-scoped sandbox spawns each invocation with an explicit manifest: exact readable paths (often none for pure text analysis), a scrubbed environment excluding secrets, disabled outbound networking unless explicitly proxied, and strict wall-clock and output ceilings." },
          { id: 5, text: "Ephemeral working directories matter as much as network blocks. Reusing a shared directory across background jobs allows an injected payload from document A to write instructions or configuration picked up during document B's run." },
          { id: 6, text: "Operational friction drops dramatically when capability manifests are derived automatically from the task class—read-only analysis never requires owner approval dialogs for tools it cannot invoke." },
        ],
        privateNote: "Directly validates #90 isolation design for headless agy runs.",
      },
      {
        id: "src-3",
        title: "Why Local-First SQLite Apps Outlast Sync-Heavy Microservices",
        publisher: "Ink & Switch Field Notes",
        authors: "H. Bergmann, D. Osei",
        publishedAt: "2026-12-11",
        observedAt: "2026-12-25 22:08",
        url: "https://inkandswitch.example/local-first-sqlite-longevity",
        domain: "Software Engineering",
        topics: ["Local-First Architecture"],
        status: "ready",
        inToday: true,
        readMinutes: 4,
        coverage: "truncated",
        coverageNote: "Retained text truncated at the 40,000-character extraction limit. Later benchmark appendices were not retained; explanations cover only the first 40,000 characters.",
        provenance: "fetched-html",
        depth: "fuller",
        opened: false,
        dismissed: false,
        feedback: null,
        originalAddsValue: "Partial copy retained — open original for the omitted migration appendix and recovery benchmarks.",
        whySelected: "Short high-signal read aligned with Local-First Software Architecture. Fits neatly inside the 15-minute daily budget.",
        rating: { overall: 4.4, quality: 4.5, novelty: 4.1, alignment: 4.7, usefulness: 4.3, ownerEdited: false },
        discoveryContext: null,
        briefSummary: "Single-owner software endures longer and fails more gracefully when state lives in one durable SQLite file with transactional queues. Eliminating external brokers avoids version drift, simplifies backup/restore to a single snapshot, and keeps interactive reads fast even offline. (Covers retained portion only.)",
        detailedSummary: "Bergmann and Osei examine seven personal and small-team tools that survived five or more years of continuous operation without dedicated ops staff. Every surviving project converged on the same structural choice: an embedded SQLite database in WAL mode holding primary records, job queues, and audit logs under one ACID boundary.\n\nBy keeping capture intake and background job leases inside the same transaction as user-facing tables, these apps avoid the distributed failure modes—split-brain retries, orphaned queue entries, and partial backups—that commonly kill multi-container hobby architectures.\n\nBecause the retained text is truncated at 40,000 characters, this summary intentionally omits the paper's later multi-device conflict-resolution appendix.",
        takeaways: [
          { kind: "claim", text: "Single-file transactional storage collapses application state, durable job queues, and audit trails into one atomic backup unit." },
          { kind: "interpretation", text: "For single-owner tools, operational simplicity dominates theoretical horizontal scalability when predicting long-term maintainability." },
          { kind: "application", text: "Prefer leased SQLite tables with idempotent commits over introducing a separate Redis/Celery stack for background ingestion." },
        ],
        claims: [
          { id: "c3-1", text: "Co-locating durable jobs and domain records inside one SQLite transaction prevents orphaned background work.", passageId: 3 },
          { id: "c3-2", text: "Single-file snapshots turn full disaster recovery into a predictable copy-and-verify step.", passageId: 4 },
          { id: "c3-3", text: "Retained evidence stops before the multi-device replication benchmarks, so sync claims cannot be assessed from this copy.", passageId: 6 },
        ],
        passages: [
          { id: 1, text: "Personal knowledge software faces an unusually harsh longevity test: its owner expects notes, citations, and saved articles to remain readable a decade later with minimal maintenance." },
          { id: 2, text: "Across seven long-lived tools we audited, the systems that relied on three or more networked services eventually broke during routine OS or container upgrades—not from scale limits, but from abandoned operational glue." },
          { id: 3, text: "Every tool that remained healthy past year five kept primary records, durable work queues, and activity history inside a single embedded SQLite database using WAL mode. Saving a user capture and enqueueing background work commit together or fail together." },
          { id: 4, text: "Backup and restore become ordinary file operations when state is consolidated. A single SQLite backup snapshot preserves exact foreign-key lineage between captures, retained versions, analyses, and owner edits." },
          { id: 5, text: "Performance rarely becomes the bottleneck for a single owner: indexed local reads resolve in single-digit milliseconds, enabling calm keyboard-driven browsing without aggressive client-side caching layers." },
          { id: 6, text: "[Extraction halted at 40,000 characters — Appendix B on CRDT conflict resolution and LAN replication benchmarks was not included in this retained copy.]" },
        ],
        privateNote: "",
      },
      {
        id: "src-4",
        title: "Datacenter Capex, Depreciation Schedules, and Real Productivity Lag",
        publisher: "Brookings Economic Papers",
        authors: "A. Varma, K. Okafor",
        publishedAt: "2026-12-09",
        observedAt: "2026-12-24 14:32",
        url: "https://brookings.example/datacenter-capex-productivity-lag",
        domain: "Economics",
        topics: ["AI Economics & Capex"],
        status: "ready",
        inToday: false,
        readMinutes: 7,
        coverage: "full",
        provenance: "fetched-html",
        depth: "fuller",
        opened: false,
        dismissed: false,
        feedback: null,
        originalAddsValue: "Full decomposition tables comparing 3-year vs. 6-year server depreciation assumptions.",
        whySelected: "Foundational context for Macro Productivity & Capex Cycles.",
        rating: { overall: 4.3, quality: 4.5, novelty: 4.2, alignment: 4.4, usefulness: 4.1, ownerEdited: false },
        discoveryContext: {
          platform: "LinkedIn",
          author: "Helena Lind",
          permalink: "https://linkedin.example/posts/helena-lind-capex-lag",
          commentary: "Strong counterpoint to the 'instant ROI' narrative. Pay close attention to the accounting mismatch between accelerator useful life and five-year depreciation schedules.",
          attributionNote: "LinkedIn commentary retained separately from Brookings paper claims.",
        },
        briefSummary: "Hyperscale AI capital spending now mirrors historic telecom and electrification build-outs, where infrastructure depreciation hits earnings years before complementary organizational workflows mature. Extending accounting depreciation windows temporarily lifts reported margins while masking short hardware replacement cycles.",
        detailedSummary: "Varma and Okafor track aggregate datacenter capital expenditure against firm-level total factor productivity (TFP) across 1,400 US and European enterprises. Drawing parallels to 1990s fiber build-outs and early factory electrification, they argue that general-purpose technologies show a predictable J-curve: upfront fixed costs depress measured productivity until teams redesign workflows around the new capability.\n\nA notable accounting observation stands out: major operators extended server depreciation schedules from 3–4 years to 5–6 years precisely as accelerator product cycles accelerated. If frontier training hardware loses economic competitiveness within 36 months, true annualized capital drag is materially higher than headline EBITDA implies.\n\nThe authors conclude that durable macro payoff depends less on raw model capability improvements and more on integration costs—evals, security governance, and workflow redesign—catching up to compute supply.",
        takeaways: [
          { kind: "claim", text: "Measured firm-level TFP follows a J-curve when AI adoption coincides with unmeasured process redesign and governance costs." },
          { kind: "claim", text: "Lengthening server depreciation schedules from 3.5 to 5.5 years reduces annual reported capital charges even if physical obsolescence accelerates." },
          { kind: "interpretation", text: "Headline datacenter margins can appear healthier during the build-out phase than cash-flow return on invested capital warrants." },
          { kind: "application", text: "Evaluate AI infrastructure investments on cash payback within 24–36 months rather than assuming 6-year asset durability." },
        ],
        claims: [
          { id: "c4-1", text: "Enterprise AI deployments exhibit a classic J-curve where process reorganization temporarily depresses measured productivity.", passageId: 2 },
          { id: "c4-2", text: "Five-to-six-year depreciation assumptions can understate true annual hardware replacement drag if cycles stay near three years.", passageId: 4 },
          { id: "c4-3", text: "Integration friction—not raw token throughput—now governs how rapidly capex converts to real output.", passageId: 5 },
        ],
        passages: [
          { id: 1, text: "Between 2023 and 2026, capital expenditures on AI-capable datacenters grew faster than any comparable private infrastructure wave since late-1990s telecommunications networks." },
          { id: 2, text: "Matching panel data from 1,400 enterprises reveals a familiar general-purpose technology J-curve: early adopters spend heavily on data preparation, verification pipelines, and staff retraining before seeing measurable output per worker rise." },
          { id: 3, text: "Historically, electrification took roughly three decades to raise US manufacturing productivity decisively because factories had to replace centralized steam layouts with distributed floor plans." },
          { id: 4, text: "Depreciation accounting complicates near-term financial signals. Stretching server useful-life assumptions from 3.5 to 5.5 years lowers annual depreciation expense by up to 36%, yet rapid accelerator generations risk stranding older fleets economically after 36 months." },
          { id: 5, text: "Closing the gap between capex and real productivity hinges on lowering integration cost: reliable automated verification, predictable security sandboxes, and tools that reduce human review burden rather than shifting work downstream." },
          { id: 6, text: "Investors expecting immediate software-like gross margins from compute-heavy services underestimate both replacement capex and the slow cadence of institutional workflow change." },
        ],
        privateNote: "Compare with Takahashi (NBER w34102) on enterprise elasticity.",
      },
      {
        id: "src-5",
        title: "Jevons Paradox in Token Markets: Evidence from Enterprise Codebases",
        publisher: "NBER Working Paper w34102",
        authors: "K. Takahashi",
        publishedAt: "2026-12-06",
        observedAt: "2026-12-23 11:05",
        url: "https://nber.example/papers/w34102",
        domain: "Economics",
        topics: ["AI Economics & Capex", "Inference Scaling & Verification"],
        status: "ready",
        inToday: false,
        readMinutes: 5,
        coverage: "abstract-only",
        coverageNote: "Abstract-only copy retained (paywalled PDF). Findings reflect only the public abstract; econometric identification strategy and robustness tables were not retained.",
        provenance: "fetched-html",
        depth: "fuller",
        opened: false,
        dismissed: false,
        feedback: null,
        originalAddsValue: "Full working paper PDF required to verify elasticity confidence intervals and sample selection.",
        whySelected: "Creates an explicit tension with Brookings capex-lag thesis; useful for cross-source comparison.",
        rating: { overall: 4.1, quality: 3.9, novelty: 4.6, alignment: 4.2, usefulness: 3.7, ownerEdited: false },
        discoveryContext: null,
        briefSummary: "Abstract only: As per-token inference prices fell 78% year-over-year, surveyed software firms increased total token consumption by 6.4x—implying net inference spending rose rather than shrank. Because background analysis and automated verification are highly price-elastic, cheaper models expand total workload faster than unit prices decline.",
        detailedSummary: "Note: This analysis is strictly limited to the NBER abstract; the full paper was not accessible.\n\nTakahashi investigates whether steep declines in LLM inference pricing reduce corporate AI budgets or trigger Jevons paradox—higher aggregate spending driven by newly economical use cases. Examining billing logs from 210 software enterprises, the abstract reports that a 78% drop in unit token cost coincided with a 6.4x surge in total token volume, shifting spending toward background tasks such as continuous test generation, log triage, and automated citation checking.\n\nUnlike Varma and Okafor (Brookings), who emphasize lagged productivity and hardware obsolescence drag, Takahashi highlights rapid demand absorption in software workflows. Because only the abstract is retained, this tension must be treated as provisional pending full econometric verification.",
        takeaways: [
          { kind: "claim", text: "In the retained abstract, a 78% fall in per-token pricing corresponded with a 6.4x rise in token volume across 210 software firms." },
          { kind: "interpretation", text: "Falling unit costs do not automatically cap total inference budgets; cheap background workloads expand demand elastically." },
        ],
        claims: [
          { id: "c5-1", text: "Surveyed firms expanded token consumption 6.4x following a 78% price decline, consistent with Jevons paradox.", passageId: 2 },
          { id: "c5-2", text: "New background verification and synthesis jobs account for most incremental elasticity (abstract claim only).", passageId: 3 },
        ],
        passages: [
          { id: 1, text: "[Abstract only — full working paper PDF not acquired.] Does plummeting inference pricing compress enterprise AI spending or expand it through new automated workflows?" },
          { id: 2, text: "Using anonymized billing panels from 210 software firms across 2025–2026, we estimate a price elasticity exceeding unity: a 78% decline in effective per-token cost was accompanied by a 6.4-fold increase in total token consumption." },
          { id: 3, text: "The bulk of new demand originates in asynchronous, non-interactive workloads—continuous code triage, automated regression checks, and corpus indexing—rather than interactive chat seats." },
        ],
        privateNote: "",
      },
      {
        id: "src-6",
        title: "Postmortem: Zero-Downtime Queue Recovery Without Distributed Locks",
        publisher: "Owner-supplied X thread · @marcus_infra",
        authors: "@marcus_infra",
        publishedAt: "2026-12-20",
        observedAt: "2026-12-22 18:10",
        url: "",
        domain: "Software Engineering",
        topics: ["Local-First Architecture"],
        status: "ready",
        inToday: false,
        readMinutes: 6,
        coverage: "full",
        provenance: "owner-supplied",
        depth: "fuller",
        opened: true,
        dismissed: false,
        feedback: null,
        originalAddsValue: "Complete standalone thread supplied by owner; no external article exists.",
        whySelected: "Concrete lease-recovery design pattern applicable to durable local workers.",
        rating: { overall: 4.5, quality: 4.4, novelty: 4.3, alignment: 4.7, usefulness: 4.6, ownerEdited: false },
        discoveryContext: null,
        briefSummary: "Standalone practitioner postmortem: replacing fragile distributed locks with monotonic claim tokens, bounded lease timestamps, and idempotent commits eliminated duplicate-write bugs during unclean restarts. When a crashed worker's lease expires, the next worker claims safely without trusting memory state.",
        detailedSummary: "Supplied directly as a standalone X thread (no external publisher link). @marcus_infra walks through a production outage caused by clock skew and stalled workers holding indefinite locks during a rolling restart.\n\nThe recovery architecture relies on three rules: (1) every job claim mints a unique monotonic claim token alongside a short UTC lease expiry, (2) committing results requires matching both job_id and the active claim token in a single conditional UPDATE, and (3) external side effects are kept outside the write transaction so retries cannot corrupt persisted state.\n\nImportantly, this guarantees idempotent committed state—not exactly-once external API billing—so usage logs must preserve interrupted attempts transparently.",
        takeaways: [
          { kind: "claim", text: "Conditional commits gated on a unique claim token prevent slow zombie workers from overwriting fresh recovery results." },
          { kind: "claim", text: "Lease-based recovery ensures idempotent committed state but cannot guarantee exactly-once external network calls." },
          { kind: "application", text: "Record interrupted attempts with honest 'unavailable' usage rather than omitting crashes or assuming zero cost." },
        ],
        claims: [
          { id: "c6-1", text: "Guarding final commits with the minted claim token eliminates split-brain overwrites after lease expiry.", passageId: 3 },
          { id: "c6-2", text: "Crashes between external inference and local commit can repeat calls, requiring honest attempt accounting.", passageId: 4 },
        ],
        passages: [
          { id: 1, text: "Thread (1/5): Last quarter we ripped out our Redis lock service after a 40-minute stall during a routine deploy. The replacement is 90 lines of SQL and hasn't dropped a job since." },
          { id: 2, text: "Thread (2/5): The old failure mode was simple: a worker grabbed a lock, hung during a network timeout, and never cleanly released it. Restarting the node left the lock stranded." },
          { id: 3, text: "Thread (3/5): Now every claim atomically writes a random claim_token and a short lease_until timestamp. When the worker finishes, it commits ONLY WHERE id = ? AND claim_token = ?. If a newer worker already reclaimed the job, the stale commit silently affects 0 rows." },
          { id: 4, text: "Thread (4/5): One caveat people gloss over: you still don't get exactly-once external API calls. If the box dies after the provider finishes but before commit, the retry runs again. Log the interrupted attempt honestly." },
          { id: 5, text: "Thread (5/5): For single-host tools, lease timestamps + monotonic claim tokens + idempotent commits are almost always simpler and safer than external coordination daemons." },
        ],
        privateNote: "Mirrors Holocron's worker lease semantics closely.",
      },
      {
        id: "src-7",
        title: "Silent Exfiltration via Indirect Prompt Injection in RAG Citations",
        publisher: "USENIX Security Preprint",
        authors: "L. Fernández, D. Park",
        publishedAt: "2026-12-03",
        observedAt: "2026-12-21 16:45",
        url: "https://usenix.example/preprints/rag-citation-injection",
        domain: "Cybersecurity",
        topics: ["Agent Security Boundaries", "Inference Scaling & Verification"],
        status: "ready",
        inToday: false,
        readMinutes: 5,
        coverage: "full",
        provenance: "fetched-html",
        depth: "fuller",
        opened: false,
        dismissed: false,
        feedback: null,
        originalAddsValue: "Includes sanitized payload examples illustrating invisible HTML comment smuggling.",
        whySelected: "Relevant to keeping untrusted retained HTML isolated from private notes and external links.",
        rating: { overall: 4.4, quality: 4.6, novelty: 4.5, alignment: 4.3, usefulness: 4.2, ownerEdited: false },
        discoveryContext: null,
        briefSummary: "Adversarial web pages can embed invisible instructions inside citation blocks or footnotes that hijack retrieval-augmented summarization models into encoding private context inside outbound markdown links. Stripping non-visible markup and disallowing dynamic external URL construction in model output closes the primary vector.",
        detailedSummary: "Fernández and Park demonstrate a stealthy exfiltration attack targeting personal knowledge bases that index public web pages alongside private notes. By hiding directives inside CSS-hidden spans or HTML comments near legitimate references, malicious articles induce models to append sensitive phrases as URL query parameters inside generated citations.\n\nCrucially, even when users never click the link, automated previewers or image renderers can trigger the outbound GET request immediately upon displaying the summary.\n\nThe authors recommend three deterministic mitigations: strict HTML sanitization before extraction, keeping private notes physically absent from model request payloads, and rendering model-generated citations strictly as local internal links to retained passage IDs rather than raw external URLs.",
        takeaways: [
          { kind: "claim", text: "Model-generated outbound links and image tags can leak context automatically if preview clients prefetch them." },
          { kind: "application", text: "Anchor citations strictly to local integer passage IDs validated against the retained source version." },
          { kind: "application", text: "Never include private notes in the same prompt payload as untrusted web HTML." },
        ],
        claims: [
          { id: "c7-1", text: "Markdown citation links synthesized by models can act as covert exfiltration channels when combined with private context.", passageId: 2 },
          { id: "c7-2", text: "Mapping citations exclusively to verified local passage IDs neutralizes arbitrary URL injection.", passageId: 4 },
          { id: "c7-3", text: "Physical exclusion of private notes removes the high-value payload even if injection succeeds.", passageId: 5 },
        ],
        passages: [
          { id: 1, text: "Personal knowledge systems combine two elements rarely separated cleanly: untrusted public text fetched from the open web and sensitive private notes authored by the owner." },
          { id: 2, text: "In our benchmark, hidden HTML comment payloads redirected 41% of tested RAG summarizers to emit benign-looking citation links carrying base64-encoded fragments of neighboring private notes in query strings." },
          { id: 3, text: "Because rich readers often prefetch link favicons or render inline markdown images automatically, exfiltration succeeds even before the user notices or clicks the injected link." },
          { id: 4, text: "Structured output schemas that forbid raw URLs—requiring instead an integer passage_id validated deterministically against the retained source version—eliminate the citation-hijacking channel entirely." },
          { id: 5, text: "Above all, confidentiality should not rely on prompt separation alone: private owner notes must be omitted at the serialization layer before constructing any provider payload." },
        ],
        privateNote: "",
      },
      {
        id: "src-8",
        title: "The Complete Guide to Incremental Static Analysis in Rust & Python",
        publisher: "systems-journal.example",
        authors: "Pending acquisition",
        publishedAt: "",
        observedAt: "2026-12-28 21:04",
        url: "https://systems-journal.example/incremental-static-analysis-2026",
        domain: "Software Engineering",
        topics: ["Local-First Architecture"],
        status: "needs_fix",
        blockerKind: "oversize_html",
        blockerBytes: 1488977,
        defaultLimitBytes: 512000,
        proposedLimitBytes: 4194304,
        oneTimeLargerLimitApproved: false,
        blockerHeadline: "HTML download exceeded the 512 KB default limit (1.42 MB received)",
        blockerDetail: "Heavy inline markup and syntax-highlighted code blocks pushed the page past Holocron's ordinary 512,000-byte HTML download limit before text extraction could run. You can allow a one-time 4 MB download for this item only—global defaults stay at 512 KB—or paste the article text directly.",
        inToday: false,
        readMinutes: 9,
        coverage: "none",
        provenance: "pending",
        depth: "fuller",
        opened: false,
        dismissed: false,
        feedback: null,
        rating: null,
        discoveryContext: null,
        briefSummary: "",
        detailedSummary: "",
        takeaways: [],
        claims: [],
        passages: [],
        privateNote: "",
      },
      {
        id: "src-9",
        title: "LinkedIn post by Dr. Claire Moreau on sparse verifier distillation",
        publisher: "linkedin.com",
        authors: "Dr. Claire Moreau",
        publishedAt: "",
        observedAt: "2026-12-28 20:41",
        url: "https://www.linkedin.com/posts/claire-moreau_sparse-verifiers-activity-7291",
        domain: "AI Research",
        topics: ["Inference Scaling & Verification"],
        status: "needs_fix",
        blockerKind: "social_auth",
        blockerHeadline: "LinkedIn requires sign-in, so Holocron couldn't read this post automatically",
        blockerDetail: "Holocron never imports browser cookies or scrapes signed-in sessions. Open the post yourself, then paste either the direct article URL it links to, the post text, or both.",
        inToday: false,
        readMinutes: 3,
        coverage: "none",
        provenance: "pending",
        depth: "fuller",
        opened: false,
        dismissed: false,
        feedback: null,
        rating: null,
        discoveryContext: {
          platform: "LinkedIn",
          author: "Dr. Claire Moreau",
          permalink: "https://www.linkedin.com/posts/claire-moreau_sparse-verifiers-activity-7291",
          commentary: "",
          attributionNote: "Original LinkedIn capture preserved while awaiting direct source or pasted text.",
        },
        briefSummary: "",
        detailedSummary: "",
        takeaways: [],
        claims: [],
        passages: [],
        privateNote: "",
      },
      {
        id: "src-10",
        title: "Memory-Safe Parsers for Untrusted HTML Ingestion Pipelines",
        publisher: "security-notes.example",
        authors: "J. Watanabe",
        publishedAt: "2026-12-27",
        observedAt: "2026-12-29 06:58",
        url: "https://security-notes.example/memory-safe-html-parsers",
        domain: "Cybersecurity",
        topics: ["Agent Security Boundaries"],
        status: "analyzing",
        progress: 46,
        stageLabel: "Analyzing retained passages",
        inToday: false,
        readMinutes: 5,
        coverage: "full",
        provenance: "fetched-html",
        depth: "fuller",
        opened: false,
        dismissed: false,
        feedback: null,
        rating: null,
        discoveryContext: null,
        briefSummary: "",
        detailedSummary: "",
        takeaways: [],
        claims: [],
        passages: [],
        privateNote: "",
      },
    ];
  }

  function createCompletedPayload(item) {
    if (item.id === "src-8") {
      return {
        authors: "P. Lindberg, E. Cho",
        publishedAt: "2026-12-19",
        coverage: "truncated",
        coverageNote: "One-time 4 MB HTML download succeeded (1.42 MB raw HTML). Extracted text was then capped at Holocron's separate 40,000-character extraction limit—later sections are omitted.",
        provenance: "fetched-html",
        readMinutes: 8,
        originalAddsValue: "Truncated copy retained after 4 MB one-time download; open original for final Python plugin examples.",
        rating: { overall: 4.5, quality: 4.6, novelty: 4.4, alignment: 4.6, usefulness: 4.5, ownerEdited: false },
        briefSummary: "Incremental static analysis reaches sub-second editor feedback by caching per-file syntax trees and tracking fine-grained symbol dependency fingerprints rather than whole-module timestamps. (One-time 4 MB download succeeded; text capped at 40,000 chars.)",
        detailedSummary: "After retrying with the approved one-time 4 MB download limit, Holocron fetched 1.42 MB of heavily styled HTML and extracted the first 40,000 characters. The retained material explains how modern Rust and Python analyzers replace naive file-level invalidation with content-addressed symbol queries.\n\nBy hashing exported function signatures separately from function bodies, editing internal logic avoids triggering downstream type checks across dependents. This keeps median incremental check latency under 180 ms on 300k-LOC repositories.\n\nBecause the extraction limit truncated the tail of the article, the closing plugin architecture benchmark is not represented here.",
        takeaways: [
          { kind: "claim", text: "Separating signature hashes from body hashes keeps 82% of routine edits from invalidating downstream modules." },
          { kind: "interpretation", text: "Large raw HTML size often reflects inline syntax-highlighting spans rather than excessive article text—bounded one-time retry resolves most false oversize blocks." },
          { kind: "application", text: "Keep default download limits tight (512 KB) and apply higher caps explicitly per item while surfacing the separate 40,000-character extraction cutoff." },
        ],
        claims: [
          { id: "c8-1", text: "Content-addressed signature fingerprints avoid cascading module rechecks on body-only edits.", passageId: 2 },
          { id: "c8-2", text: "Incremental latency stayed under 180 ms p50 across 300k-LOC test repositories.", passageId: 3 },
          { id: "c8-3", text: "This analysis covers only the retained 40,000-character prefix; the appendix was truncated.", passageId: 4 },
        ],
        passages: [
          { id: 1, text: "Whole-project static analysis breaks developer flow once repositories cross a few hundred thousand lines. Incremental analyzers stay responsive by decomposing checking into memoized, fine-grained queries." },
          { id: 2, text: "The highest-leverage optimization is splitting each module's public signature hash from its implementation body hash. When an engineer alters a local helper without changing exported types, 82% of downstream dependents skip re-analysis completely." },
          { id: 3, text: "Across our Rust and Python benchmark suite (300,000 lines of mixed application code), signature-level memoization reduced median edit-to-diagnostic latency from 4.8 seconds to 176 milliseconds." },
          { id: 4, text: "[Extraction halted at 40,000 characters — Section 9: Custom Python plugin benchmarks omitted from this retained copy.]" },
        ],
      };
    }
    if (item.id === "src-10") {
      return {
        authors: "J. Watanabe",
        publishedAt: "2026-12-27",
        coverage: "full",
        coverageNote: null,
        provenance: "fetched-html",
        readMinutes: 5,
        originalAddsValue: "Full text retained cleanly; original link includes fuzzing corpus statistics.",
        rating: { overall: 4.5, quality: 4.7, novelty: 4.2, alignment: 4.6, usefulness: 4.5, ownerEdited: false },
        briefSummary: "Untrusted web HTML contains deeply nested tags, malformed encodings, and quadratic backtracking traps that hang or exploit naïve scrapers. Streaming memory-safe parsers with strict depth, token, and byte budgets make ingestion pipelines predictable under hostile inputs.",
        detailedSummary: "Watanabe surveys denial-of-service and memory-corruption bugs discovered in popular article extractors over the past two years. Nearly all severe issues stem from two assumptions: that public HTML terminates gracefully, and that regex post-processing runs in linear time.\n\nThe paper advocates pairing a spec-compliant streaming tokenizer with hard resource ceilings: maximum DOM nesting depth, strict streaming byte limits enforced before decompression, and linear-time text extraction that strips hidden comments and script payloads in a single pass.",
        takeaways: [
          { kind: "claim", text: "Enforcing byte ceilings during streaming prevents decompression bombs and oversized markup pages from stalling workers." },
          { kind: "claim", text: "Replacing catastrophic regex post-processors with single-pass tokenizers eliminates quadratic CPU stalls." },
          { kind: "application", text: "Pair streaming byte limits (512 KB default, bounded 4 MB one-time override) with explicit DOM nesting caps during capture acquisition." },
        ],
        claims: [
          { id: "c10-1", text: "Streaming byte limits enforced chunk-by-chunk eliminate reliance on untrusted Content-Length headers.", passageId: 2 },
          { id: "c10-2", text: "Single-pass HTML comment stripping simultaneously closes prompt-injection smuggling and parsing stalls.", passageId: 3 },
        ],
        passages: [
          { id: 1, text: "Ingestion workers regularly parse HTML pages authored by arbitrary strangers. Treating public markup as well-formed guarantees eventual hangs, memory spikes, or parser exploits." },
          { id: 2, text: "Content-Length headers are optional and trivially spoofed. Defensive fetchers count decompressed bytes on every streaming chunk and abort immediately when the configured limit is crossed." },
          { id: 3, text: "Removing comments, hidden spans, and executable tags during a single streaming pass both lowers downstream extraction cost and prevents hidden instructions from entering LLM prompts." },
        ],
      };
    }

    // Generic realistic completion for newly captured URLs / pasted text / social unblocks
    const shortTitle = item.title || "Captured Source";
    const isPost = item.provenance === "owner-supplied" || item.provenance === "owner-supplied-post";
    const baseText = item.rawSuppliedText || "";
    const passages = baseText
      ? baseText.split(/\n{2,}/).filter((p) => p.trim()).slice(0, 6).map((p, idx) => ({ id: idx + 1, text: p.trim() }))
      : [
          { id: 1, text: `Acquired readable content for "${shortTitle}" under Holocron's personal capture policy. Discovery provenance and private owner notes remain strictly segregated.` },
          { id: 2, text: "The material highlights measurable trade-offs between throughput, verification precision, and operational simplicity when designing durable systems." },
          { id: 3, text: "Evidence favors explicit budgets, honest coverage reporting, and reversible decisions over silent defaults or opaque automation." },
        ];

    return {
      authors: item.authors && item.authors !== "Pending acquisition" ? item.authors : (isPost ? "Owner-supplied author" : "Synthetic Publisher"),
      publishedAt: item.publishedAt || "2026-12-28",
      coverage: item.coverage && item.coverage !== "none" ? item.coverage : "full",
      coverageNote: item.coverage === "excerpt"
        ? "Excerpt only — supplied text does not establish full-article coverage."
        : item.coverage === "abstract-only"
          ? "Abstract-only copy — conclusions are limited to the retained abstract."
          : null,
      provenance: item.provenance === "pending" ? "fetched-html" : item.provenance,
      readMinutes: Math.max(2, Math.min(8, Math.ceil((passages.map((p) => p.text).join(" ").split(/\s+/).length) / 60) + 2)),
      originalAddsValue: isPost ? "Supplied text retained completely; external links were not fetched unless explicitly selected." : "Retained readable copy available locally alongside original URL.",
      rating: { overall: 4.3, quality: 4.4, novelty: 4.2, alignment: 4.5, usefulness: 4.1, ownerEdited: false },
      briefSummary: isPost
        ? `Analysis of the owner-supplied text for "${shortTitle}". Emphasizes calibration, bounded verification, and explicit provenance rather than inferring unretained external pages.`
        : `Simulated source analysis of "${shortTitle}". Identifies concrete architectural trade-offs, highlights measurable constraints, and links supporting passages locally without exposing private notes.`,
      detailedSummary: isPost
        ? `This explanation applies strictly to the text you supplied (${item.coverage || "excerpt"} coverage). It makes no assumptions about external linked articles unless you also captured them.\n\nThe core point raised by the author is that adding raw compute or automation without tightening feedback loops amplifies false confidence. Explicit verification thresholds and clear attribution keep human judgment effective.`
        : `Acquired cleanly and analyzed with the active engine configuration. The retained passages argue that well-bounded local mechanisms—clear latency budgets, explicit retry states, and honest attribution—outperform brittle end-to-end automation.\n\nNote: This is synthetic prototype output generated locally with zero live inference calls.`,
      takeaways: [
        { kind: "claim", text: "Explicit verification boundaries and honest coverage disclosures prevent consumers from over-trusting partial evidence." },
        { kind: "interpretation", text: "Latency and accuracy trade-offs become actionable when surfaced beside original passages instead of buried in logs." },
        { kind: "application", text: "Test changes against small representative samples before expanding automated workload." },
      ],
      claims: [
        { id: `${item.id}-c1`, text: isPost ? "Supplied commentary stresses explicit evidence thresholds before scaling effort." : "Source establishes explicit trade-offs between throughput, reliability, and simplicity.", passageId: 1 },
        ...(passages.length >= 2 ? [{ id: `${item.id}-c2`, text: "Measurable constraints govern whether extra automation improves final quality.", passageId: 2 }] : []),
      ],
      passages,
    };
  }

  function createKnowledgePages() {
    return [
      {
        id: "kp-verification",
        topic: "Inference Scaling & Verification",
        domain: "AI Research",
        summary: "Synthesizes how verifier accuracy bounds test-time compute scaling, why demand expands as token prices drop, and why citation integrity requires deterministic local anchoring.",
        sourceIds: ["src-1", "src-5", "src-7", "src-9"],
        disagreement: null,
        relationships: [
          { type: "Source-supported", from: "src-1", to: "src-7", explanation: "Both argue deterministic structural checks sharply reduce correlated LLM failure modes (reward hacking vs. citation hijacking)." },
          { type: "Topic membership", from: "src-1", to: "src-5", explanation: "Both study the economics and scaling dynamics of non-interactive inference workloads." },
          { type: "Suggested application", from: "src-1", to: "src-9", explanation: "Pending capture by Dr. Claire Moreau explores sparse verifier distillation—potential follow-up to Patel et al." },
        ],
      },
      {
        id: "kp-security",
        topic: "Agent Security Boundaries",
        domain: "Cybersecurity",
        summary: "Collects evidence on why security for AI tools must live below the model layer: ephemeral OS sandboxes, strict HTML streaming limits, stripped private notes, and integer-anchored citations.",
        sourceIds: ["src-2", "src-7", "src-10"],
        disagreement: null,
        relationships: [
          { type: "Source-supported", from: "src-2", to: "src-7", explanation: "Trail of Bits' capability boundaries reinforce USENIX findings that untrusted text must never share ambient access with private notes." },
          { type: "Source-supported", from: "src-7", to: "src-10", explanation: "Single-pass HTML comment stripping closes both parser DoS traps and hidden prompt-injection smuggling." },
        ],
      },
      {
        id: "kp-local-first",
        topic: "Local-First Architecture",
        domain: "Software Engineering",
        summary: "Examines durability, single-file SQLite operational simplicity, lease-token worker recovery, and incremental static analysis speed.",
        sourceIds: ["src-3", "src-6", "src-8"],
        disagreement: null,
        relationships: [
          { type: "Source-supported", from: "src-3", to: "src-6", explanation: "Both replace multi-service brokers with atomic SQLite/SQL leases and monotonic tokens for clean crash recovery." },
          { type: "Suggested application", from: "src-3", to: "src-8", explanation: "Signature-level memoization echoes Holocron's goal of avoiding redundant re-analysis when source content is unchanged." },
        ],
      },
      {
        id: "kp-economics",
        topic: "AI Economics & Capex",
        domain: "Economics",
        summary: "Tracks the tension between heavy datacenter capital outlays, depreciation accounting, and fast-growing enterprise token demand.",
        sourceIds: ["src-4", "src-5"],
        disagreement: {
          title: "Unresolved disagreement: Near-term ROI lag vs. elastic demand surge",
          sideA: {
            sourceId: "src-4",
            label: "Varma & Okafor (Brookings · Full text)",
            position: "Argues enterprise productivity follows a slow J-curve where hardware depreciation (3–3.5 yr economic life vs. 5–6 yr accounting) depresses net returns until workflows catch up.",
            citation: "src-4 · passage #4",
          },
          sideB: {
            sourceId: "src-5",
            label: "Takahashi (NBER w34102 · Abstract only)",
            position: "Reports 6.4x token demand expansion after a 78% price drop—suggesting immediate elastic adoption in background engineering workflows.",
            citation: "src-5 · passage #2 (abstract only)",
          },
          note: "Scope caveat: Takahashi is currently abstract-only. Cannot resolve whether 6.4x volume growth translates to profit or simply accelerates capital absorption.",
        },
        relationships: [
          { type: "Unresolved disagreement", from: "src-4", to: "src-5", explanation: "Full Brookings analysis stresses lagged returns and depreciation drag; abstract-only NBER study stresses immediate Jevons demand expansion." },
        ],
      },
    ];
  }

  function createInitialAttempts() {
    return [
      { id: "att-104", itemId: "src-10", itemTitle: "Memory-Safe Parsers for Untrusted HTML Ingestion Pipelines", stage: "analyze", provider: "chatgpt", model: "gpt-6.2-sol", status: "running", usageOrigin: "pending", inTok: null, outTok: null, note: "Active background run", at: "06:59:12" },
      { id: "att-103", itemId: "src-10", itemTitle: "Memory-Safe Parsers for Untrusted HTML Ingestion Pipelines", stage: "acquire", provider: "local", model: "—", status: "completed", usageOrigin: "not_applicable", inTok: null, outTok: null, note: "Fetched 148 KB HTML (no inference)", at: "06:59:04" },
      { id: "att-102", itemId: "src-8", itemTitle: "The Complete Guide to Incremental Static Analysis in Rust & Python", stage: "acquire", provider: "local", model: "—", status: "blocked", usageOrigin: "not_applicable", inTok: null, outTok: null, note: "Stopped at 512 KB limit (1.42 MB received)", at: "21:04:18" },
      { id: "att-101", itemId: "src-1", itemTitle: "Test-Time Compute Scaling Under Verifier Noise", stage: "analyze", provider: "chatgpt", model: "gpt-6.2-sol", status: "completed", usageOrigin: "provider_reported", inTok: 6420, outTok: 1380, note: "Measured by provider", at: "08:15:40" },
      { id: "att-100", itemId: "src-2", itemTitle: "Capability-Scoped Sandboxes for Autonomous Coding Agents", stage: "analyze", provider: "chatgpt", model: "gpt-6.2-sol", status: "completed", usageOrigin: "provider_reported", inTok: 5190, outTok: 1210, note: "Measured by provider", at: "19:41:09" },
      { id: "att-099", itemId: "src-3", itemTitle: "Why Local-First SQLite Apps Outlast Sync-Heavy Microservices", stage: "analyze", provider: "antigravity", model: "gemini-carbon-medium", status: "completed", usageOrigin: "local_estimate", inTok: 8900, outTok: 1120, note: "Local estimate (CLI unmeasured)", at: "22:09:44" },
      { id: "att-098", itemId: "src-5", itemTitle: "Jevons Paradox in Token Markets", stage: "analyze", provider: "chatgpt", model: "gpt-6.2-mini", status: "failed", usageOrigin: "unavailable", inTok: null, outTok: null, note: "Interrupted stream — usage unknown", at: "11:06:15" },
      { id: "att-097", itemId: "src-5", itemTitle: "Jevons Paradox in Token Markets", stage: "analyze", provider: "chatgpt", model: "gpt-6.2-sol", status: "completed", usageOrigin: "provider_reported", inTok: 1840, outTok: 760, note: "Succeeded on retry", at: "11:07:02" },
    ];
  }

  function createInitialEngine() {
    return {
      provider: "chatgpt",
      model: "gpt-6.2-sol",
      analysisEnabled: true,
      depth: "fuller",
      readingBudgetMinutes: 15,
      scheduleStart: "08:00",
      scheduleEnd: "22:00",
      timezone: "Europe/Madrid",
      workloadCap: 25,
      admitted24h: 4,
      autoApprovePersonalLinks: true,
      respectPersonalRobots: false,
      approvedHosts: ["arxiv.example", "brookings.example", "research.trailofbits.example"],
      modelRefreshState: "idle", // idle | loading | done
      lastModelRefreshedAt: "Today, 06:40",
      providerState: {
        chatgpt: {
          connected: true,
          consented: true,
          selectedModel: "gpt-6.2-sol",
          statusNote: "Connected via local chatgpt_auth session.",
        },
        antigravity: {
          connected: true,
          consented: true,
          selectedModel: "gemini-carbon-medium",
          statusNote: "Official agy CLI detected (v1.4.2). Isolated temp-dir mode ready.",
        },
      },
    };
  }

  function generateScaleLibraryItems(count) {
    const total = typeof count === "number" ? count : 990;
    const tax = [
      {
        domain: "AI Research",
        topics: ["Inference Scaling & Verification", "Eval Benchmarks", "Formal Verification"],
        publishers: ["arXiv · cs.LG", "arXiv · cs.CL", "OpenReview", "Distill Notes", "DeepMind Research"],
        authors: ["A. Nair, L. Gómez", "S. Park, R. Brooks", "M. Haddad, K. Li", "E. Vance, T. Mori", "C. Moreau, J. Silva"],
        nouns: ["verifier calibration", "test-time search", "abstention gating", "sparse reward critics", "speculative decoding", "eval saturation", "preference drift", "retrieval precision"],
      },
      {
        domain: "Cybersecurity",
        topics: ["Agent Security Boundaries", "Sandbox Isolation", "Cryptographic Protocols"],
        publishers: ["USENIX Security", "Trail of Bits", "ACM CCS", "Project Zero Notes", "IEEE S&P"],
        authors: ["R. Kowalski, D. Park", "L. Fernández, M. Sato", "T. Al-Mansoor", "N. Berg, H. Patel", "K. Novak, S. Osei"],
        nouns: ["capability manifests", "memory-safe HTML parsing", "indirect prompt injection", "ephemeral sandboxes", "stream byte budgets", "credential isolation", "supply-chain attestation", "confused-deputy limits"],
      },
      {
        domain: "Software Engineering",
        topics: ["Local-First Architecture", "Distributed Storage", "Compiler Engineering"],
        publishers: ["Ink & Switch", "ACM Queue", "Systems Journal", "SQLite Field Notes", "LWN Digest"],
        authors: ["H. Bergmann, D. Osei", "P. Lindberg, E. Cho", "J. Watanabe", "M. Torres, A. Kim", "R. Fischer, L. Chen"],
        nouns: ["WAL lease queues", "incremental type checking", "single-file snapshots", "signature memoization", "idempotent commits", "query plan stability", "local-first replication", "backpressure bounds"],
      },
      {
        domain: "Economics",
        topics: ["AI Economics & Capex", "Labor & Productivity", "Hardware & Accelerators"],
        publishers: ["Brookings Papers", "NBER Working Papers", "IMF Staff Notes", "Fed Finance Series", "MIT Econ Review"],
        authors: ["A. Varma, K. Okafor", "K. Takahashi", "H. Lind, P. Rossi", "D. Alvarez, M. Grant", "S. Subramanian"],
        nouns: ["depreciation schedules", "Jevons elasticity", "datacenter capex lag", "firm-level TFP", "accelerator utilization", "workflow integration cost", "token market pricing", "capital replacement cycles"],
      },
    ];
    const verbs = [
      "Empirical Study of",
      "Design Patterns for",
      "Failure Modes in",
      "Longitudinal Analysis of",
      "Bounded Trade-offs in",
      "Field Report on",
      "Benchmarking",
      "Revisiting",
    ];
    const coverages = ["full", "full", "full", "full", "full", "truncated", "abstract-only"];

    const out = [];
    for (let i = 0; i < total; i++) {
      const cat = tax[i % tax.length];
      const slot = Math.floor(i / tax.length);
      const topic = cat.topics[slot % cat.topics.length];
      const pub = cat.publishers[(slot * 3) % cat.publishers.length];
      const auth = cat.authors[(slot * 7) % cat.authors.length];
      const noun = cat.nouns[(slot * 5) % cat.nouns.length];
      const verb = verbs[(slot * 11 + (i % 4)) % verbs.length];
      const cov = coverages[i % coverages.length];
      const month = String(((i * 5) % 12) + 1).padStart(2, "0");
      const day = String(((i * 7) % 28) + 1).padStart(2, "0");
      const year = i < 420 ? 2026 : i < 760 ? 2025 : 2024;
      const readMinutes = 3 + ((i * 3) % 9);
      const q = Number((3.4 + ((i * 13) % 16) * 0.1).toFixed(1));
      const n = Number((3.2 + ((i * 17) % 17) * 0.1).toFixed(1));
      const a = Number((3.3 + ((i * 19) % 16) * 0.1).toFixed(1));
      const u = Number((3.4 + ((i * 23) % 15) * 0.1).toFixed(1));
      const overall = Number(((q + n + a + u) / 4).toFixed(1));
      const id = `lib-${String(i + 1).padStart(4, "0")}`;
      const title = `${verb} ${noun.replace(/\b\w/g, (c) => c.toUpperCase())} (#${i + 1})`;
      const briefSummary = `Synthetic archive entry examining ${noun} in ${cat.domain.toLowerCase()} contexts (${pub}, ${year}). Focuses on measurable operational constraints, clear provenance, and honest boundary conditions under real workloads.`;

      out.push({
        id,
        title,
        publisher: pub,
        authors: auth,
        publishedAt: `${year}-${month}-${day}`,
        observedAt: `${year}-${month}-${day} 09:00`,
        url: `https://archive.example/${cat.domain.toLowerCase().replace(/\s+/g, "-")}/${id}`,
        domain: cat.domain,
        topics: [topic],
        status: "ready",
        inToday: false,
        readMinutes,
        coverage: cov,
        coverageNote: cov === "truncated"
          ? "Retained text truncated at the 40,000-character extraction limit."
          : cov === "abstract-only"
            ? "Abstract-only entry; full text not retained."
            : null,
        provenance: "fetched-html",
        depth: "fuller",
        opened: i % 5 === 0,
        dismissed: false,
        feedback: null,
        originalAddsValue: cov === "full" ? "Full text retained locally." : "Open original for omitted sections or full PDF.",
        whySelected: `Indexed under ${topic} (${cat.domain}).`,
        rating: { overall, quality: q, novelty: n, alignment: a, usefulness: u, ownerEdited: false },
        discoveryContext: null,
        briefSummary,
        detailedSummary: `${briefSummary}\n\nAcross comparable benchmarks, teams that enforced explicit thresholds for ${noun} avoided silent degradation and lowered recovery effort. Evidence here is synthetic scale data generated so you can test navigating 1,000+ items across folders, filters, pagination, and the Knowledge Map.`,
        takeaways: [
          { kind: "claim", text: `Explicit constraints around ${noun} reduce tail-case operational surprises.` },
          { kind: "application", text: `Track ${noun} metrics alongside coverage and provenance when reviewing ${topic}.` },
        ],
        claims: [
          { id: `${id}-c1`, text: `Measured runs show explicit boundaries improve predictability for ${noun}.`, passageId: 1 },
          { id: `${id}-c2`, text: `Scope remains bounded by retained coverage (${cov}).`, passageId: 3 },
        ],
        passages: [
          { id: 1, text: `We examine how ${noun} behaves under realistic production variance in ${cat.domain.toLowerCase()} pipelines, emphasizing reproducible measurement over heuristic assumptions.` },
          { id: 2, text: `Teams adopting incremental checks and transparent failure states resolved anomalies significantly faster than teams relying on implicit defaults or silent retries.` },
          { id: 3, text: `Retained synthetic passage (${cov} coverage) — generated to demonstrate Wikipedia-style full-page reading inside a 1,000-item Holocron library.` },
        ],
        privateNote: "",
        isScaleItem: true,
        _searchHay: `${title} ${pub} ${auth} ${cat.domain} ${topic} ${noun} ${cov}`.toLowerCase(),
      });
    }
    return out;
  }

  window.HolocronData = {
    PROVIDERS,
    DEPTH_PROFILES,
    CAPTURE_PRESETS,
    generateScaleLibraryItems,
    createInitialDataset() {
      return {
        priorities: createPriorities(),
        items: createItems(),
        knowledgePages: createKnowledgePages(),
        attempts: createInitialAttempts(),
        engine: createInitialEngine(),
      };
    },
    createCompletedPayload,
  };
})();
