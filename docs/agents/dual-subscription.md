# Codex and Antigravity development

Use the owner's Codex and Google Antigravity subscriptions for repository development. This workflow is separate from Holocron's analysis provider.

## Assign work

1. The coordinator reads the issue dependency graph and maintains one integration branch. Assign the next ready issue to Antigravity, then alternate issue ownership with Codex. Run independent issues concurrently, with one active Antigravity session until observed quota supports more.
2. Give each implementer a fresh context, its own branch and worktree from the integration tip, and pointers to its issue, spec, repository guidance and prior commits. Both tools follow the same TDD and verification requirements.
3. Use a fresh Codex subagent or the official unmodified `agy` CLI. Select an available Antigravity model using `agy models`; keep credit overages disabled. Repository context sharing with Google requires the owner's authorization, including unpublished changes.
4. Commit completed vertical slices. Before handoff, merge the integration tip into the issue branch and report the commit, checks and remaining work. Each implementer edits only its assigned worktree.
5. Prefer review by the other tool. One merger at a time updates the integration branch, verifies the merge and unlocks dependent issues. Remove clean implementer worktrees after merging; preserve their commits.

## Preserve progress and quota

Keep the current assignment and handoff in [the development handoff](development-handoff.md) or the issue tracker. Record issue, tool, branch, worktree, latest commit, checks and next action; keep credentials out of these records. A branch and commit must be enough to recreate a missing temporary worktree.

When a tool reports its usage limit, stop dispatching to it and route ready work to the other subscription using the saved handoff. Preserve unfinished work in a checkpoint commit before switching. If both tools are unavailable, report the saved state and the actual reset information. Using two subscriptions reduces dependence on either one; it does not guarantee uninterrupted capacity.
