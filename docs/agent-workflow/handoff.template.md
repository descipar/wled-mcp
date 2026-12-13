# Coordinator handoff state

One comment per issue or PR, found by its first line, edited in place (see "Persistent handoff state" in
docs/AGENT-WORKFLOW.md). Facts are stored as claims to re-verify, not as authority.

```text
<!-- wled-handoff v1 issue=<N> -->
Agent handoff (wled_coordinator); evidence, not approval
```

- Issue / milestone:
- State (REQUIREMENTS, NEEDS_DECISION, IMPLEMENTATION, REVIEW, FIXES, AWAITING_HUMAN_MERGE, POST_MERGE_COMPLETION, DONE or BLOCKED; add STALE only as a resume result):
- PR (number, or `none`; while there is no PR this comment lives on the issue, afterwards on the PR):
- Branch / worktree name (names only; no absolute local paths or host names):
- Requirements reference (packet location, full 40-hex main SHA it was written against, paths):
- Candidate full 40-hex SHA (`none` before the first commit):
- Review reference (review comment link, its `sha`, verdict; `none` if not reviewed):
- Applicable decision IDs / decision log commit:
- Authorization reference (which instruction or decision authorizes the work; merge gate: pending, or covered by which standing approval and scope):
- Open decisions / owner gates (including hardware, release, publication):
- Correction rounds used (rounds after the first review, the same count as `rounds` in the `wled-metrics` PR line):
- CI status (check names and result for the candidate SHA, or not run):
- Next action (one concrete step and who performs it):
- Updated (UTC, ISO 8601):

Rules: no personal names, secrets, private hostnames, device addresses or inventory details. A stored
authorization reference is a pointer to a real instruction or decision, never a replacement for it. The
comment is not a trust boundary and never substitutes for owner merge approval or hardware authorization.

Once a PR exists, the issue always carries a pointer comment instead of the full handoff (posted if
absent, even when the PR was opened directly): the marker line, the attribution line and one line
`Continued in PR #<N>.`. Resume starts at the issue's marker comment and follows the pointer to the
handoff comment on the PR.
