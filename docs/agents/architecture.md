# Source processing modules

Issue #26 separates composition from the modules that own durable behavior.
Use these boundaries when extending the ingestion slice:

- `schema` owns SQL definitions and upgrades; `db` owns connections, transaction
  cleanup, and a bounded initialization cache keyed by database path, file identity
  and SQLite schema version. Database replacement or schema changes invalidate
  the cached result. Every connection context commits or rolls back and closes.
- `urls`, `acquisition_policy` and `redaction` own public identity/address policy,
  deterministic personal-capture host decisions, and diagnostic cleanup.
  They do not import transports, workers, accounting or views.
- `capture`, `discovery_store`, `source_versions`, `social` and the scheduling and
  usage modules own durable source operations. `settings_store` reads policy
  independently of settings forms and background supervision.
- `public_fetch`, `discovery_polling`, connector adapters, `analysis_provider`,
  `source_extraction` and `social_document` own external transport or parsing.
  Robots decisions are retained for 60 seconds with a maximum of 128 entries,
  scoped to authority and access policy; failed reads are not retained. DNS pins
  live only for one document fetch, including its robots requests and redirects.
- `worker_queue` owns atomic selection and leasing; `worker` coordinates source
  preparation and inference. `worker_resolution` owns source convergence,
  `worker_policy` classifies failures, and `worker_persistence` owns fenced
  admission and result/failure transactions. `supervisor` owns background
  loops and writes unchanged idle heartbeat status at most once per minute.
- `app` composes authenticated HTTP routes and applies request deadlines;
  workspace, reader, settings and activity views render the private interface.
  Compatibility exports preserve existing entry points for callers.

New domain code should import the owning module rather than an HTTP facade.
Module-level imports make dependencies visible. CLI-only imports may stay inside
`main()`; they do not resolve domain dependency cycles.

The next wiki slice needs the job and provider decisions in
[the processing boundary plan](wiki-processing-plan.md), rather than speculative
new providers or task handlers in the current ingestion code.
