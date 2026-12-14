# Spec #15: selectable explanation depth and owner comparison

2026-12-14. The owner judged the first trial summaries/takeaways too short, then requested all three depth options for the same selected newsletter and a selectable preference with Fuller as the default. This is #21 acceptance refinement, independent of deferred robots follow-ups #23/#24.

## Implementation and review

Candidate `5260e140a817b6336b9858c4f20453507169f785` adds durable Runtime Settings choice `explanation_depth`: Modest, Fuller (default), Deep. Detailed-summary guidance is respectively 200–300, 300–500 and 700–1000 words; brief guidance is 60–100 words. Takeaways explain meaning, significance and supported implications/caveats, with greater depth for fuller/deep profiles. Targets are source-proportionate guidance, not minimum-length rejection or automatic retries. Source scope, evidence, labels and existing five-takeaway/thirty-claim bounds remain intact.

The default worker snapshots the selected preference atomically at claim time. Each new analysis records its requested depth and `analysis-v4` prompt metadata; legacy depth stays unknown. Changing preference does not rewrite existing explanations or automatically reanalyze unchanged sources. Existing source-version deduplication and one committed analysis per retained version remain unchanged.

Codex's default-profile HTTP/provider regression failed before implementation, then passed. All **52 focused checks passed**: four new preference/migration/claim-snapshot cases (46.606s), 46 existing runtime/reader/live-contract/scheduling cases (398.303s), and two ChatGPT adapter cases (0.002s). Agy's substantive static review concluded **“No actionable defects found.”** Its actual captured output exited zero and contained no denial messages; this was plain CLI output, not official structured JSON, and Agy did not run tests. Raw output and explicitly labeled author observations are preserved in private comparison storage. No post-review changes occurred.

Fresh merger integrated `039ad99e946dd4f64968998a7c46398685fb4b4f`, verifying ordered parents, exact candidate tree equality (`0c8c630008306e153a9c57d72da10e1b9b040c98`), diff checks and clean worktrees. No new complete-suite pass is claimed; earlier full-suite evidence predates this refinement.

## Actual three-way comparison

One real newsletter capture was acquired with analysis paused. Standard SQLite backup of that unanalysed seed produced three isolated comparison databases, preserving identical retained source content and passages. Each profile was selected through real private Settings, then the default Supervisor generated one real analysis with a per-run cap of one. No model fixtures, deleted prior analyses, manufactured usage records or direct database state edits were used. A temporary single-URL receipt assumption was corrected and acquisition resumed before any model calls, preserving the already-saved capture.

| Requested profile | Brief words | Detailed words | Takeaways | Words per takeaway |
| --- | ---: | ---: | ---: | --- |
| Modest | 73 | 237 | 4 | 31–40 |
| Fuller | 74 | 373 | 4 | 34–39 |
| Deep | 80 | 779 | 5 | 65–86 |

All three completed successfully with provider-reported usage: **14,080 input + 5,258 output = 19,338 tokens**. Including the original three attempts, the lifetime trial uses **6/10 authorized attempts**, with four unused. All workers stopped and all datasets are paused; remaining allowance/cost is not inferred from token consumption.

Actual outputs, original URL, retained evidence, comparison databases and generated interactive/text reports remain private under ignored `data/spec15-depth-comparison-2026-12-14/`. The private comparison document's profile switching and all-three view passed desktop 1280×800 and mobile 390×844 checks without horizontal overflow. Original trial explanations remain preserved; its separate worker-free viewer was refreshed to expose the new Settings field.

The comparison is one source and one successful generation per profile, not a semantic-quality guarantee. The owner subsequently requested advancing the existing PR for their review and merge, superseding the earlier draft hold. The owner is considering Modest/Fuller; samples remain available in `comparison.html` / `comparison.md`, and Fuller remains the default for new analyses. Final quality/preference assessment can continue during owner PR review; it is not automatically established by tests. No main merge, deployment, actual owner-inbox changes, paid fallback or knowledge publication occurred.
