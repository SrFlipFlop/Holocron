# Issue tracker: GitHub

Issues and specs for this repo live in `SrFlipFlop/Holocron` GitHub Issues. Use `gh` from this repository. Before the first issue write in a session, verify the target with `gh repo view --json nameWithOwner`.

## Conventions

- Read issues and comments with `gh issue view <number> --json number,title,body,labels,comments`.
- Create issues with `gh issue create --title "..." --body-file <path>`. Put multiline bodies in a temporary file with real newlines.
- Apply the label role mapped in [triage-labels.md](triage-labels.md). Specs and approved AFK implementation slices use `ready-for-agent`.
- Publish child issues in dependency order. Use GitHub sub-issues and native blocking relationships if the installed `gh` or API supports them; otherwise state `Part of #<parent>` and `Blocked by #<issue>` in the child body.
- Keep each issue self-contained: link the parent where applicable, describe observable behavior, and give acceptance criteria that a worker can verify.

## Pull requests as a triage surface

No. `/triage` covers issues; it handles a PR only when the user explicitly names it.
