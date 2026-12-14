# Final spec #15 review — initial findings

Baseline: `a630e3efcdfb62e58b4c925317f2d0252bbd0ba5`. Pinned integration: `eca13a9ea6a777e312a70a6917f194aea8da7364`. Independent fresh parallel reviewers; reports remain separate below.

## Standards

Hard documented breaches: **1** (testing); subjective smells: **2**.

1. **Documented breach — database side-channel assertions.** `tests/test_processing_usage.py:1077–1090,1135–1141,1195–1209` and `tests/test_social_resolution.py:314–315,690–694,777–779,861–867,910–914,1121–1146,1167–1179` verify results with SQL, e.g. `SELECT COUNT(*) FROM analysis_admissions` and `SELECT task_type, stage, status, usage_origin ...`. The owner-invoked `/home/srflipflop/.agents/skills/tdd/SKILL.md` (“Tests live at seams, never against internals”; anti-pattern: “querying the database instead of using the interface”) and its `tests.md` explicitly prohibit this. These assertions couple acceptance tests to table layout and can pass despite broken private read-back. Assert retained coverage, terminal/running state, usage history and cap eligibility through the agreed private HTTP/worker interfaces after restart. Legacy-database fixture construction is separate from these result assertions.

2. **Possible Duplicated Code — revision retention.** `holocron/app.py:374–392,541–565` and `holocron/worker.py:686–704` repeat `revision = hashlib.sha256(f"{fingerprint}:{latest[0]}".encode()).hexdigest() if latest else fingerprint`, source-version insertion and passage insertion. Revision identity and passage-retention corrections consequently require three edits. Extract the common append-version/passage operation, keeping each caller’s distinct reuse criteria, provenance and coverage policy explicit.

3. **Possible Duplicated Code — resolved-origin finalization.** `holocron/app.py:302–309` and `holocron/social.py:646–663` duplicate origin failure-budget cleanup and the SQL transition `ON CONFLICT(item_id) DO UPDATE SET status = 'resolved', lease_until = NULL, claim_token = NULL, retry_at = NULL, last_error = NULL, refresh_requested = 0`. A new terminal-state invariant must be maintained independently across manual and automatic recovery. Share the transactional finalization primitive while preserving the deliberately different process-now propagation policies.

Worst documented breach: internal database verification. Worst subjective smell: duplicated revision retention. No additional documented product-code breach identified; smell findings are refactoring judgments, not mandatory OOP rules.


## Spec

Reviewed `git diff a630e3efcdfb62e58b4c925317f2d0252bbd0ba5...HEAD` at `eca13a9ea6a777e312a70a6917f194aea8da7364`, including planning and current #15–21 snapshots.

- **P2 — Preserve changed coverage when refresh retains identical text.** Spec line 58 requires: “Existing extracted-text bounds must be visible as partial coverage rather than represented as full-paper analysis”. In `holocron/worker.py:686–690`, version reuse compares only `content_fingerprint`; changed coverage is discarded. Independently reproduced through private localhost HTTP and the real worker with temporary SQLite and deterministic source/provider fixtures: capture and analyze a full 40,000-character source; refresh with identical retained text labeled truncated. The refresh reuses version 1 and its committed analysis, makes zero new analyzer calls, and the reader still says `Coverage: full`; the only stored scope is `(1, 'full')`. Reproduction: run `python3 /tmp/holocron-spec15-context/probe_coverage_refresh.py` from the pinned checkout. A second focused probe acquired full text without inference, then refreshed identical text with truncated coverage before first analysis: analyzer received `truncated` while its retained source version remained `full`. Treat scope changes as new immutable source observations/analysis inputs, preserving history and deduplication for genuinely unchanged text and scope.

- **Expected incomplete human acceptance gate, not an AFK code defect.** Spec line 94 says: “A small explicitly authorized real-source/model trial complements fixtures: process a representative owner-selected batch, inspect fidelity and usefulness”. #21 additionally requires an agreed bounded live-call budget and owner judgment. Deterministic browser readiness exists, but owner-selected material, budget authorization, real observed outcomes/consumption and quality feedback remain pending. Keep #21 incomplete and PR #22 draft; fixture output does not establish live fidelity or usefulness. `docs/agents/issue21-readiness.md` correctly records this boundary.

No additional requested requirement was confirmed missing or incorrectly implemented in this review; no unrequested scope creep found. Inspection covered recovery/convergence, retained provenance, social attribution/selection, source retrieval, safety/privacy, failed-attempt accounting, schedule/cap/process-now and restart composition. Only focused isolated probes were run; no broad suite or live source/provider/account calls.

**Spec count: 1 code finding (P2; worst: stale full coverage), plus 1 expected human acceptance gate.**


Standards: 1 documented testing breach and 2 subjective duplication findings; worst documented issue is database-side result verification. Spec: 1 P2 coverage-refresh defect and 1 expected pending human acceptance gate; worst code issue is false full coverage.
