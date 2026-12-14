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
