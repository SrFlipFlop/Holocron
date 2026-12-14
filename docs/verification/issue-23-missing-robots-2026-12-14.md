# Issue #23: missing robots resource policy

Implemented on `issue-23-missing-robots`, based on `spec-15-integration` at `0d6c0ea`. Codex implementation commits: `0b7e7a6`, `4b490fa`, `7bab557` and `d940593`. Temporary issue worktree: `/tmp/holocron-issue-23`; the branch preserves the work if that path disappears.

Only a validated robots HTTP 404/410 permits the already-approved public fetch without published rules. Explicit Disallow, access errors, other HTTP errors and network failures remain failures. Redirected missing rules apply only to the original authority; each hop still undergoes host/network validation. Article errors remain article failures. Private item/Processing views identify the failed resource without changing transport exception types. Acquisition Retry-After is retained, including across restart, Retry job, Process now and Check source revision. Only observed publisher waits survive owner retry; default transient-failure delays remain overrideable. Nullable `processing_attempts.observed_retry_at` metadata distinguishes observed deadlines from default waits and is added to existing databases at initialization. The latest non-superseded attempt controls the active source wait; provider-wide pauses remain separate.

## Standards

Codex Standards and Spec reviews ran in independent fresh contexts against `0d6c0ea`. Standards initially identified an internal mock in the legacy-state fixture and display strings used as stage identifiers; both were replaced with an injected external fetcher and `FetchStage`. The state-matrix expectations were also changed to explicit specification literals. Final Standards report: the helper centralizes publisher-wait lookup, both retry paths use it, and the added refresh check stays within the confirmed HTTP/worker seam. No new actionable standards breaches or substantive smells.

## Spec

Spec found that early Retry job cleared acquisition Retry-After; a failing HTTP/worker regression reproduced that behavior before the correction. Final Spec report: the shared helper preserves future observed publisher waits through both Retry job and source refresh, while excluding superseded attempts and fallback delays. The expanded test exercises both actions before checking that no premature fetch or attempt occurs. No new spec concerns found.

Final counts: Standards 0 remaining findings; Spec 0 remaining findings.

## Cross-tool review

Antigravity independently confirmed the core missing-robots policy and identified preservation of default delays, stale acquisition attempts and the revision-check backoff bypass. The existing backlog regression confirmed the first issue; a controlled lease-expiry regression and the extended private-form regression cover the others. All were corrected. The suggested arbitrary 24-hour Retry-After cap was rejected because the issue requires preserving observed retry times. [Final Antigravity static review](issue-23-agy-review-2026-12-14.md) approved the implementation with no remaining defects.

No owner trial rerun, live application inference, retained-content publication or serving-checkout update is part of this implementation.

## Upgrade check

An isolated probe archived the actual base revision `0d6c0ea`, initialized a database through that revision's application API and recorded its original missing-robots 404 acquisition failure. The current private server upgraded that database, retained its capture and attempt history, and acquired readable content after normal Settings approval and Retry job, with a fixture robots 404 and zero inference. No direct database status edits or hidden recapture were used. This temporary verification probe is `/tmp/issue23-upgrade-probe.py`; output is `/tmp/issue23-upgrade-probe.log`.

## Final verification

Application/test tree `d940593`: **222/222 discovered deterministic tests passed across all 24 modules**, with zero failures, errors or skips. The temporary full-suite runner enumerated every `tests/test*.py` module, ran four independent module processes, then ran all 14 runtime tests alone; runtime passed in 85.625 seconds. Summed per-module test counts exactly matched unittest discovery (222). Final runner exited zero. Logs: `/tmp/issue23-suite-release.log` and `/tmp/issue23-release-suite-modules/`; runner: `/tmp/issue23-suite-release.py`. This was a complete suite executed by module, not a single sequential discovery invocation.

Focused final HTTP/worker plus default-delay override checks passed 6/6. The actual-base database upgrade probe passed separately. Python compilation (`python3 -m compileall -q holocron tests`) and `git diff --check` passed; this Python repository has no configured static typechecker. The integration tip `0d6c0ea` remains an ancestor of the issue branch.

Earlier selected and complete-suite attempts were superseded during review fixes. A selected run named nonexistent `test_public_fetch_body` (the real framing module is `test_public_fetch`) and caught the default-delay regression; an expanded assertion exposed the existing owner-action classification of certificate verification errors, which also inherit `ValueError`. The fixture now distinguishes certificate verification from retryable generic TLS failures. Interrupted/superseded runs are not claimed as final passes.
