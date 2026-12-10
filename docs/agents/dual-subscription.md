# Codex and Antigravity development

Use the owner's Codex and Google Antigravity subscriptions for repository development. Either tool may coordinate, implement, review or merge. This workflow is separate from Holocron's analysis provider.

## Assign work

1. Choose one coordinator for the current spec. It reads the issue dependency graph and maintains one integration branch. Assign ready issues across both tools, alternating ownership and favoring available quota. Run independent issues concurrently, with one active Antigravity session until observed quota supports more.
2. Give each implementer a fresh context, its own branch and worktree from the integration tip, and pointers to its issue, spec, repository guidance and prior commits. Both tools follow the same TDD and verification requirements.
3. Use a fresh Codex subagent or the official unmodified `agy` CLI. Select an available Antigravity model using `agy models`; keep credit overages disabled. The owner has authorized the official CLI to read and edit Holocron code/docs in assigned worktrees and send relevant context, including unpublished changes, to Google. Use that standing authorization for this scope.
4. Commit completed vertical slices. Before handoff, merge the integration tip into the issue branch and report the commit, checks and remaining work. Each implementer edits only its assigned worktree.
5. Prefer review by the other tool. One merger at a time updates the integration branch, verifies the merge and unlocks dependent issues. Remove clean implementer worktrees after merging; preserve their commits.

## Compare outputs

For important or uncertain tasks, give both tools the same starting commit, requirements, context pointers and acceptance checks in independent worktrees. Keep their reports separate until both finish. Validate findings before comparing confirmed defects, unsupported claims, behavior, checks passed and required rework. Record measured usage or duration only when available. Use one implementer plus peer review for ordinary issues; reserve duplicate implementations for a specific comparison question.

Save bounded comparison results alongside the handoff. [The first paired review](peer-comparison-2026-12-10.md) records independent outputs and subsequent cross-validation; one run does not establish a general model ranking.

## Run Antigravity tasks

Use session settings rather than changing global permissions. For example, a review can allow selected read commands:

```bash
agy --print 'Read the assigned task brief and review this worktree.' \
  --model '<slug from agy models>' --mode plan --print-timeout 600s \
  --settings '{"useG1Credits":false,"permissions":{"allow":["command(git diff)","command(rg)","command(cat)"]}}'
```

Grant implementation sessions the file and command permissions required for their assigned worktree, tests and commits. Review both the exit status and the final report: headless permission denials can produce exit status zero with no task output. Treat that as incomplete, adjust the scoped rules, and retry. Keep repository pushes and unrelated paths outside an implementer's task permissions. Consult the current [headless permissions documentation](https://antigravity.google/docs/cli/headless/) when CLI behavior changes.

## Preserve progress and quota

Keep the current assignment and handoff in [the development handoff](development-handoff.md) or the issue tracker. Record issue, tool, branch, worktree, latest commit, checks and next action; keep credentials out of these records. A branch and commit must be enough to recreate a missing temporary worktree.

When a tool reports its usage limit, stop dispatching to it and route ready work to the other subscription using the saved handoff. Preserve unfinished work in a checkpoint commit before switching. If both tools are unavailable, report the saved state and the actual reset information. Using two subscriptions reduces dependence on either one; it does not guarantee uninterrupted capacity.
