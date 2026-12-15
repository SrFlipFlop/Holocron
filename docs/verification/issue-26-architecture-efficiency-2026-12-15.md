# Issue #26 architecture and efficiency verification

Implementation started from `33ee271aa43c47c68bf805f322878f3297d48d28` on the existing
`issue-23-missing-robots` branch. The code candidate is
`897643a2bc781a7aa43e9d3de1831c82bce7bb00`. All issue #26 implementation commits
are on that branch. No live publisher/model calls were required.

## Result

- Storage/schema, URL policy, redaction, capture, discovery retention/polling,
  processing policy, supervision, source/social parsing, provider transport,
  queue admission, worker stage persistence and usage views have separate owners.
  A static check of all module-level relative imports found no dependency cycles.
- Inbox/library/backlog and attempt history use 50-row pages. Source notes,
  contexts, scheduling inputs and relevant association edges are batch-loaded;
  recursive SQL selects only displayed sources' ancestors and successors.
- Library search and attempt filters execute in SQL. Four SQL `GROUP BY`
  rollups preserve measured, estimated, partial and unavailable usage labels.
  `Eligibility` carries named fields and a stable reason code; `JobState`
  names the scheduling input fields. The stylesheet is loaded lazily and cached.
- Public fetching reuses an SSLContext, uses one validated DNS snapshot per
  authority within each document, and retains authority/access-policy-scoped
  robots decisions for 60 seconds with a 128-entry bound. Failed robots reads
  are not cached. Custom reader fixtures retain independent state.
- Initialization caches successful schema upgrades per resolved path/file/schema
  identity. SQLite connection contexts close after commit/rollback and select
  `synchronous = NORMAL`. Unchanged idle status writes are throttled to one per
  minute. HTTP request sockets have a default 30-second timeout and request
  threads are explicitly daemonized.
- Source-version reuse is shared by worker, supplied-text and selected-social
  capture paths. [The processing plan](../agents/wiki-processing-plan.md)
  records the future jobs/ProviderAdapter decisions without implementing them.

## Standards review

Independent review compared `git diff 33ee271...HEAD`, initially through
`9161bef`, with an addendum through `f1007fe`. It found no documented standards
violations or confirmed lifecycle/security regressions.

Two initial heuristic observations were distinguished from hard violations:

1. Positional scheduling fields formed a data clump. Resolved by `JobState` in
   `9312d2d`.
2. SQL rollups and per-attempt Python rendering mirror effective usage and lease
   classification. The reviewer confirmed equivalent current behavior and
   classified this as optional maintenance advice. Both are retained as direct
   adaptations to their SQL and rendering boundaries; usage regressions cover
   partial measurements, interrupted preparation/inference and failed attempts.

Final Standards result: **0 hard violations; 1 nonblocking maintenance observation**.

## Spec review

Independent review initially found two partial requirements:

1. Paginated sources still hydrated the complete association graph. Resolved in
   `9312d2d`; a follow-up review confirmed scoped ancestor/successor loading,
   latest-edge selection, transitive origins, terminal targets and cycle checks.
2. `process_next` retained too many responsibilities. Resolved in `f1007fe`:
   it now coordinates separate source resolution, admission, result/failure
   persistence and failure policy. Follow-up review compared the extracted
   behavior with the baseline and found preserved lease fencing, admissions,
   source-version reuse, failed-attempt accounting, retry budgets and pauses.

Final Spec result: **0 remaining findings**. No actionable scope creep found.

## Checks

Public test boundaries were confirmed by the owner: authenticated HTTP routes,
worker/scheduler entry points, local public-fetch wire fixtures, and app/supervisor
lifecycle. New behavior tests were exercised red/green. Existing fixture TLS
injection was updated to the reusable context and the DNS rebinding regression
now expects one snapshot for robots plus article.

Focused verification included 63 capture/runtime/connector checks, 43 worker/social
checks, 37 transport/deadline/discovery checks, 26 scheduling/pagination checks,
24 processing/library/recovery checks, and 30 final transport/lifecycle/pagination
checks. These groups overlap and are not added into a total.

`python3 -m compileall -q holocron tests` and `git diff --check` passed. No static
typechecker is configured for this repository; compilation is not a typecheck.

Complete deterministic command on the code candidate:

```sh
python3 -m unittest discover -s tests -v > /tmp/holocron26-full-897643a.log 2>&1
```

Full-suite result: **325 tests across 33 modules passed in 733.818 seconds;
0 failures, 0 errors; exit status 0**. The final evidence/handoff commit changes
only documentation; application and test files remain identical to the tested
code candidate. The four clean implementation worktrees were removed after
integration; their branches and commits remain available.
