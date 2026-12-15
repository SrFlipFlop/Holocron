# Spec #15 final review resolutions

Implementation branch starts at `eca13a9ea6a777e312a70a6917f194aea8da7364`. The initial aggregate and separate standards/spec reports are preserved verbatim in this directory; their historical baseline is `a630e3efcdfb62e58b4c925317f2d0252bbd0ba5`.

## Coverage refresh

Worker revision reuse now compares retained coverage as well as extracted-text identity. Changed scope appends a source observation without rewriting historical versions, explanations or accepted knowledge-page reviews. Equal text and scope still reuse the current observation, including after restart. Legacy extraction migrations are unchanged; there is no blanket refresh reanalysis.

Two new private HTTP/worker regressions cover (1) a full explanation and accepted review followed by identical text with truncated coverage and (2) acquire-only full content refreshed to truncated before first inference. They check retained readers, analysis payload scope/version, old analysis and reviewed page, deduplication and post-restart idleness. Both failed before the production change (stale completed state/stale full reader) and passed afterward: `PYTHONPATH=tests python3 -m unittest test_source_library.SourceLibraryTest.test_changed_coverage_refresh_preserves_old_analysis_and_review test_source_library.SourceLibraryTest.test_changed_coverage_before_first_inference_matches_retained_scope` (2 tests).

Tests run with private loopback sockets enabled because the filesystem sandbox blocks sockets. All data, source responses and provider responses are isolated fixtures. No live source/model calls.

## Pending human acceptance

HUMAN21 remains incomplete: owner-selected sources, bounded live-call budget and owner quality/usefulness judgment are pending. Fixture checks do not satisfy that gate; PR readiness is unchanged.

The same scope mismatch was independently reproduced for a previously analyzed standalone post refreshed into an ambiguous/truncated observation and then explicitly selected as standalone. The selection caller now compares coverage before reusing a version. `test_source_library.SourceLibraryTest.test_standalone_selection_retains_changed_scope_for_same_post_text` failed with the old full reader, then passed with distinct retained full/truncated versions and matching model payloads (1 test).

## Acceptance test seams

All reported database result assertions in `test_processing_usage.py` and `test_social_resolution.py` are replaced by private HTTP/worker observations. Existing source/provider boundary fixtures still prove exactly one inference and no-inference preparation. Retained source-reader passage text proves the 40,000-character bound; a restarted server migrates a separately seeded legacy social database and exposes conservative scope through selection and version readers. SQL remains only for permitted fixture construction. Interrupted acquisition/inference history is verified by private attempt drill-down and aggregation after restart; scheduling and activity reads share controlled clocks. Social/redirect local stages leave admissions free for the next actual analysis, while the subsequent selected source is cap-blocked after restart. Seven directly changed acceptance cases pass (`/tmp/spec15-seam-checks.log`, 46.105 seconds). These replace implementation-coupled assertions without deleting their behavioral invariants.

## Shared operations at final review

The affected baseline passed before extraction: social convergence from two posts/direct capture, redirected aliases/general redirect convergence, truncated standalone selection/conservative migration, and social/redirect process-now with workload cap (4 tests).

`source_versions.append_version` owns revision identity plus immutable passage insertion. Worker, standalone selection and pasted source text keep their distinct reuse conditions, metadata and coverage policies at each call site. The initial text fingerprint and subsequent fingerprint/previous-version identity algorithm are preserved; return-to-old-text revisions keep separate history. Other retention callers were inspected: arXiv descriptive metadata supplies abstract scope through the worker; KEV retains fixed-scope catalog records and uses retained versions, with no changing incoming coverage to discard.

`source_links.finalize_resolved_origin` owns terminal origin job/item state, lease/token/retry/error/refresh cleanup, failure-budget cleanup and consumption of the origin's process-now request inside the caller transaction. Manual recovery deliberately discards that request; automatic social/redirect/selection callers retain propagation to an eligible target. Ownership checks, cycle traversal, privacy and scheduling/admission protections remain at their existing callers. The seven seam cases above passed after extraction as well.

## Independent axis addenda

The independent [Standards addendum](standards-addendum.md) and [Spec addendum](spec-addendum.md) are preserved verbatim at production candidate `a12cc349ab651002865a2bfefec4251c6e0642ee`. Standards reports zero remaining documented breaches and zero remaining identified smells. Spec reports zero remaining confirmed code findings after rerunning the original 40,000-character HTTP/worker repro and six focused HTTP/worker tests; HUMAN21 remains pending. These axis addenda do not claim cross-tool Antigravity approval.

## Independent Antigravity delta review

A fresh Antigravity review **approved** the exact production range `eca13a9ea6a777e312a70a6917f194aea8da7364...a12cc349ab651002865a2bfefec4251c6e0642ee`, reporting zero confirmed code/test defects in the fix pass. The coordinator observed CLI `SUCCESS` with no denied actions. The historical review baseline remains `a630e3efcdfb62e58b4c925317f2d0252bbd0ba5`.

Actual independent checks at that pin:

- Original 40,000-character coverage repro passed: current reader truncated, old full version retained, exactly one new inference.
- Three independent probe groups passed: scope round-trip and standalone deduplication; resolved-origin job identity/attempt preservation, override policy, pause/cycle/stale fencing; pasted-text coverage and active-lease protection.
- `test_source_library.py`: 11/11; `test_social_resolution.py`: 13/13; `test_processing_usage.py`: 11/11; `test_batch_recovery.py`: 10/10. Each ran with `python3 -m unittest discover -s tests -p <module> -v`.
- `verify_ingestion_browser.py`, `verify_social_browser.py` and `verify_scheduling_browser.py` passed at mobile 390×844 and desktop 1280×800 using isolated fixture wrapper `run_browser_final_review.py`.

The review used isolated SQLite, private localhost HTTP and deterministic source/provider/clock fixtures. It performed no live source/model/account calls or owner-data changes. This approval covers the fix pass, not PR readiness or HUMAN21.

## Implementer final affected verification

Command: `PYTHONPATH=tests python3 -m unittest test_source_library test_batch_recovery test_social_resolution test_processing_usage test_scheduling test_review`.

Actual initial result: **77 run in 636.247 seconds; 76 passed, one failed**. The sole failure was existing `test_review.ReviewFlowTest.test_unchanged_html_refresh_skips_inference_and_preserves_review_and_provider`, expecting obsolete backlog text `No pause recorded`. A read-only rerun at frozen integration `eca13a9ea6a777e312a70a6917f194aea8da7364` reproduced that same failure (1 run, 4.895 seconds), proving it predates this fix pass. Only that expectation was corrected to the actual terminal-state copy `Pause reason: Completed · Lease: none`. The neighboring no-provider-pause, proposed-state, lease, idle/reuse, accepted-review, published-page and genuine-new-revision assertions remain intact.

Focused recheck: `PYTHONPATH=tests python3 -m unittest test_review.ReviewFlowTest.test_unchanged_html_refresh_skips_inference_and_preserves_review_and_provider` — **1/1 passed in 5.391 seconds**. Production code remains identical to reviewed `a12cc349ab651002865a2bfefec4251c6e0642ee`; its subsequent delta is this one test expectation plus review documentation. The 76 unaffected passing cases were not needlessly repeated, and no fresh 77/77 run is claimed.

`python3 -m compileall -q holocron tests`, working-tree `git diff --check`, and committed diff checking against integration `eca13a9ea6a777e312a70a6917f194aea8da7364` pass. Merging current `spec-15-integration` into this fix branch reported already up to date. The broad complete suite remains reserved for the coordinator after review; no live owner/model acceptance was attempted. HUMAN21 remains incomplete and PR readiness unchanged.
