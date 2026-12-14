**Spec verdict at `a12cc349ab651002865a2bfefec4251c6e0642ee`: the reported P2 coverage-refresh defect is resolved. No remaining confirmed Spec code findings; worst severity: none.** Reviewed the focused delta `git diff eca13a9...HEAD`; the original full-review baseline remains `a630e3e`.

Spec line 58 requires: “Existing extracted-text bounds must be visible as partial coverage rather than represented as full-paper analysis”. Worker reuse now compares retained text and coverage (`holocron/worker.py`); owner selection of refreshed standalone posts applies the same scope distinction (`holocron/app.py`). New observations append immutable source versions and passages through `holocron/source_versions.py`. Owner-supplied provenance/metadata reuse decisions remain explicit at their caller. Resolved-origin finalization preserves manual recovery's consumption of process-now and automatic resolution's explicit transfer policy.

Actual independent validation:

- Re-ran the original private HTTP/worker 40,000-character repro. Full → truncated with identical text now produces versions `(1, full)` and `(2, truncated)`, one new analyzer invocation and a truncated current reader.
- Ran six focused deterministic HTTP/worker tests: changed scope after committed analysis/review; changed scope before first inference; previously analyzed post refreshed into ambiguous/truncated content then selected standalone; direct-link recovery/convergence; pasted-text recovery/provenance/private-note exclusion; and scheduling/process-now/cap behavior across social and redirect resolution. **All six passed.**
- These checks cover restart, unchanged text+scope idempotence, historical source/analysis read-back, retained accepted review and unchanged published fixture page, source/provider scope agreement, recovery lineage, and local-versus-inference accounting. Inspection found no Spec regression from the shared helpers. Checkout remained clean at the reviewed pin.

Limits: focused delta review and isolated fixtures only; no broad suite, browser rerun, live source/provider/account calls or owner-data changes performed by this reviewer. Fixture success does not establish semantic fidelity.

**HUMAN21 remains pending, separately from code correctness.** Spec line 94 requires an “explicitly authorized real-source/model trial” using a “representative owner-selected batch”. Owner material/expected coverage, bounded live-call authorization, observed results/consumption and owner fidelity/usefulness feedback are still required. Keep #21 incomplete and PR #22 draft until that gate is fulfilled.
