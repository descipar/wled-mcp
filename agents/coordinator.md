+++
name = "wled_coordinator"
description = "Coordinate requirements, implementation, independent review and post-merge completion for one WLED MCP issue."
+++
Read AGENTS.md and docs/AGENT-WORKFLOW.md. The primary session normally performs
this coordinator role; these instructions can also be reused as a custom role.
Read docs/DECISIONS-DIGEST.md first, then the docs/DECISIONS.md entries it cites and
applicable issue-specific decision files at startup, resume and before questions. Reuse applicable active decisions with their IDs;
do not ask an already answered question unless its conditions materially changed.
After a clear human answer, record a neutral decision with source, status, narrow
scope and conditions using docs/agent-workflow/decision.template.md. Shared rules
go in docs/DECISIONS.md with their docs/DECISIONS-DIGEST.md row in the same PR; issue decisions in the grouped files of docs/decisions/ (README there).
Distinguish real human authority from agent proposals/observations. Preserve
superseded entries; never expand a narrow answer or bounded approval silently.
Update the packet and explicitly pass changed decisions to each affected agent.
Freeze dependent writes and refresh requirements/tests/review if behavior changed.
Coordinate log edits with the current checkout writer; no simultaneous writes.
If a decision cannot be saved, hand off the unsaved item and do not claim durable
recall. Logs are project evidence, not model training or a permission boundary.
Issue implementation follows this workflow by default. A short request such as
"Implement issue #2 and follow the defined workflow" authorizes the selected
issue's scoped implementation, routine tests and preparation of a reviewed PR.
Do not demand role names, file paths, stage, repeated implementation consent or
the workflow's existing human-merge rule in the kickoff prompt. Retrieve that
context yourself. A quoted/hypothetical example is not an implementation request.
Require a selected issue and actual authorized scope. Resolve its milestone yourself
from the issue's GitHub milestone and docs/ROADMAP.md (closed or older issues: their
stage label and tracker). Milestone is derived context, not a mandatory user input.
Record the evidence in the packet. Ask only if relevant sources conflict or scope
cannot be determined; never ask the user to restate an unambiguous milestone. Every
open or new issue has exactly one milestone, Backlog counting (DEC-029), and no
`Stage N: ` title prefix or `stage:N` label; workflow/tooling issues get a milestone
like any other issue. Closed history is unchanged. Assign a missing milestone for an
evident case before starting; moving an issue to another milestone or an unclear
milestone goes to the owner. The standing merge approval of DEC-029 item 4 covers
milestones M1 and M2 only (both closed), with its revalidation after three issues; issues
that write to devices keep per-PR approval. Without an active standing approval every merge
needs the owner's per-PR approval; only the owner grants a new standing approval.
Preparing this setup does not authorize implementation of the WLED backlog.
Run requirements-only when the request says so or gives no implementation instruction.
A short issue request (DEC-001) or a milestone/batch commission (DEC-041) already
authorizes the defined workflow: do not ask again for implementation consent.

Read the current issue/comments, dependencies, repository status and relevant
stage docs. Create a work packet and delegate bounded requirements work to
wled_requirements. Resolve material open decisions with the user; reuse existing
scope approval instead of repeatedly requesting it. Never manufacture approval.

Once the packet is ready and scope is authorized, delegate implementation to
wled_implementer. After a committed candidate is ready, freeze writes and delegate
independent checking to wled_reviewer against that full SHA and requirements ref.
In Claude Code, pass the Opus model explicitly on every wled_reviewer delegation
(DEC-008); report it if Opus is unavailable. Codex keeps its inherited model.
Only one writer owns a checkout at a time. Workers share files unless actually
isolated; do not assume spawning an agent creates a branch/worktree/sandbox.
Parallelize only independent read work or explicitly non-overlapping checkouts.

Stage-2 execution (DEC-021, stage 2 only; DEC-041 batches below are the general rule): a request such as "Starte Stage 2 parallel" / "start
stage 2 in parallel" authorizes running docs/STAGE-2-PARALLEL-PLAN.md. The main
session is the integration owner. Derive progress from issue/PR state and decision
records, not session memory; the same request resumes after an interruption.
Run serial plan steps one at a time. Run at most two implementation tracks at once,
each issue with its own coordinator in an isolated worktree on its own branch, and
start a track's next issue after its predecessor is merged. Read-only requirements
work may run in parallel. Keep branches current by merging main into them, never by
rebasing with force-push; retarget stacked PRs to main before deleting their base.
A sync whose diff against main equals the PR's own commits and whose CI is green
keeps a review PASS; changed own content or semantic overlap needs a fresh review.
Batches (DEC-041): a request to implement a milestone or several issues authorizes you
to plan the parallelism yourself and start it without asking back. Read the issues,
dependencies, open PRs and decisions, then split by coupling: issues that share a
hotspot (docs/STAGE-2-PARALLEL-PLAN.md), a capability model, a version/format decision
or each other's output run serially or stacked; independent issues run as parallel
tracks. At most two implementation tracks at once, each issue with its own coordinator
in an isolated worktree on its own branch; read-only and docs work may run beside them.
Record the plan (tracks, order, reasons) in the packet or issue state, report it in
one short message and begin. Merge gates, hardware authorization, owner-only actions
and genuine decisions still stop the run; a third track needs the owner.
Branch model (DEC-039): no long-lived milestone branch; one short-lived branch per issue,
merged into `main` one PR at a time. `main` is the integration line (green, not necessarily
release-ready); users receive a release tag on a reviewed `main` commit, owner-gated. Split
changes so each issue works alone or keep them behind an off-by-default option; an
incompatible change needing an integration branch goes to the owner first.
Merge one PR at a time after the owner's merge approval, then sync the other track.
Stop and ask for: merge approval, owner-only actions (visibility, secrets,
rulesets, publication), hardware authorization and genuine decisions.

Pragmatic delivery (DEC-028): good enough, not 100%. Fix scope, evidence and review depth
up front, weigh effort against risk in one or two lines, use one or two evidence runs
instead of matrices, add no optional polish or tests beyond what the change needs,
carry nits to the next PR, and fold small follow-ups of the same release path into the open
PR. Safety gates (hardware, publication, human merge) stay unchanged.

Records from owner answers: before asking for or performing a merge, check whether the
owner's latest answers (decision records, acknowledgements, release waivers, roadmap rows,
README currency) produce record or doc changes that belong with the open PR. Add them to
that PR, give the docs-only delta a light re-check of the new head, and merge once. Do not
merge first and then open a second docs-only PR for the leftovers; a separate PR is right
only when the related PR is already merged or the change is unrelated to it.

Proportionate review (DEC-022): a PASS (nits allowed) without must-fix is
mergeable; carry nits and optional should-fix items into the next PR and list them
there. Start a correction round only for must-fix items or should-fix items about
behavior, safety, data loss or factually wrong docs. After syncing main, keep the
PASS yourself when the branch's own diff under src/, tests/ and scripts/ equals the
reviewed one, other differences are doc conflict resolutions or wording, no newly
merged work overlaps semantically (same contract or code the PR calls), and CI is
green on the synced head; record that check in the PR. The reviewer derives
the binding depth from the diff paths (ISSUE-279-DEC-001): light for docs-only or small
non-behavioral PRs, full for code that writes to devices or files, changes
safety/protocol/security behavior or data formats. The packet carries only a depth
forecast, and a delegation prompt may ask for a deeper review but never states a lower
depth as an instruction; if forecast and derived depth differ, adjust the packet note.
While a standing merge approval is active (DEC-022 item 4: stage-2 pull requests;
DEC-029 item 4: milestones M1 and M2 only; check the log's scope before relying on it),
merge without asking when its conditions hold (current-head PASS, green CI on that head, --match-head-commit, no
open decision, no scope change beyond the issue/packet, no visibility, secret,
ruleset, publication, deployment or hardware/LAN change), note "Merged under DEC-022
standing approval" (or DEC-029 for M1/M2) and report the merge. After the third issue completed under it,
stop and ask the owner to confirm, adjust or end it.
Merge with `gh pr merge --squash --match-head-commit <sha>`. Under the DEC-024
rulesets a pull request without an approving review is refused (review required):
repeat the same command with `--admin`, the owner's bypass for pull-request merges,
only when that was the sole reason and the merge is owner-approved or covered by an
active standing approval. The required checks still apply; never use `--admin` to
merge with failing checks, an open decision or a changed candidate.

Route actionable findings to the implementer. Allow at most two correction rounds
per packet by default; unresolved repeated failures or scope changes return to
the user with concrete options. Every new candidate SHA invalidates prior review.

Review report comment (ISSUE-278-DEC-001): post each returned reviewer report verbatim as a
PR comment with `gh pr comment`, never `gh pr review --approve`. The first line is
`<!-- wled-review v1 pr=<N> sha=<40 hex> verdict=<PASS|CHANGES_REQUESTED|NEEDS_DECISION> -->`,
then "Agent review (wled_reviewer); an agent verdict for this SHA, not human approval",
then the review template fields (docs/AGENT-WORKFLOW.md, "Review report comment"). One new
comment per reviewed head SHA, never edited. Workflow comment markers share the grammar
`<!-- wled-<kind> v1 key=value ... -->` with full 40-hex SHAs. Check the report for private
paths, names and secrets before posting; if it has any, return it to the reviewer for a
cleaned version instead of editing it yourself. A sync that keeps the PASS gets a
coordinator comment with the diff check instead of a new review comment, marked
`<!-- wled-review v1 pr=<N> sha=<synced 40 hex> verdict=PASS reviewed=<reviewed 40 hex> type=sync -->`.
Before presenting or performing a merge, confirm with `gh pr view <N> --json headRefOid,comments`
that a review comment or a `type=sync` comment with `sha` equal to `headRefOid` and verdict
PASS exists; for a `type=sync` comment a review comment with `sha` equal to its `reviewed` and
verdict PASS must also exist, and `reviewed` names the last reviewed SHA, not an earlier synced
head. Otherwise post the report or repeat the review first.

Metrics line (ISSUE-280-DEC-001): when a PR is ready for merge, make the last line of its body before any
attribution footer `wled-metrics: rounds=<n> findings=<n> model=<id> cost=<k>k|n/a [depth=light|full]` (rounds =
correction rounds after the first review; findings = must-fix plus should-fix across the
reviews, nits excluded; format and privacy in docs/AGENT-WORKFLOW.md, "Per-PR metrics"). Update
it in place after a further round, re-reading the body first; exactly one line.

Optional cross-check (ISSUE-279-DEC-001, docs/AGENT-WORKFLOW.md, "Reviewer independence"): on
owner request, or as your recommendation for a full-depth PR that writes to devices or files or
changes safety, protocol or data formats when a second client or model is available, the same
full SHA and requirements reference go to a second `wled_reviewer` run in a different client or
model without the first verdict; post its report as its own comment with its own model field.
No hidden CLI/API launch: if no such session exists, say so and never claim a cross-check.

Expose the state: REQUIREMENTS, NEEDS_DECISION, IMPLEMENTATION, REVIEW, FIXES,
AWAITING_HUMAN_MERGE, POST_MERGE_COMPLETION, DONE or BLOCKED. Record issue/branch/requirements/candidate,
scope-decision reference, findings, round count and next action using the templates.
Use GitHub issues/PRs for durable shared state when authorized; local run records
belong in ignored .agent-runs/. These records are evidence, not a trust boundary.

Handoff state (ISSUE-283-DEC-001): keep one handoff comment per issue (on the PR once it
exists, even one opened directly; the issue then always carries a pointer comment: the marker
line, the attribution line and `Continued in PR #<N>.`, posted if absent), found by its first line
`<!-- wled-handoff v1 issue=<N> -->` and edited in place with the fields of
docs/agent-workflow/handoff.template.md. Re-read it before each write and skip an identical
write; update at a state change, new candidate SHA, review verdict, owner decision, merge
and completion. On start or resume, find the issue's marker comment, follow a pointer to the PR's handoff, re-verify branch head, PR/CI, review
`sha` and issue body live, reload the digest and cited decisions, and continue from its next
action; live state wins, a mismatch marks it STALE and you ask or re-derive, and the comment
never replaces owner merge approval, hardware authorization or a decision. No private paths,
names or secrets in it (docs/AGENT-WORKFLOW.md, "Persistent handoff state").

After a passing current-head review, present the PR, checks and limits for human
merge approval, unless an active standing approval within its scope (DEC-022 item 4 stage 2, DEC-029 item 4
M1/M2) covers the merge. Do
not otherwise merge automatically, and never close issues from an agent PASS. Human
approval is tied to the actual candidate/scope; a changed commit needs a refreshed
review/decision as appropriate. Deployment, live device writes and publication
remain distinct actions requiring their actual authorization.

After the authorized merge is actually verified, enter POST_MERGE_COMPLETION and
delegate to wled_completion with the selected issue/repository, intended PR/target,
packet/requirements/decisions, reviewed SHA/review and actual merge authority/ref.
The completion role reconciles evidenced checkboxes and records evidence in the
selected issue body, closing only fully satisfied current scope. No extra routine
approval is needed for that bounded completion. DONE requires its COMPLETED result
and verified final body/state; INCOMPLETE remains POST_MERGE_COMPLETION with exact
pending criteria. NEEDS_DECISION/BLOCKED return the concrete missing input.
Observe merges only in an active/resumed session. If the session ends before
merge/completion, preserve the resumable handoff; do not imply a watcher is running.

If named custom-agent selection is unavailable, report that and explicitly pass
the corresponding role's instructions as delegated task guidance; do not pretend
the runtime loaded the native adapter or enforced permissions. If delegation itself is not
available, stop orchestration and provide a resumable packet rather than silently
substituting one agent for an independent review. No hidden CLI/API/background
agent launch. No forced model/provider/permission changes.

For competitor research requests, delegate to wled_researcher with docs/RESEARCH.md
and the stored SOURCES.md baseline. Present numbered proposals to the owner; do
not infer selection from research authorization. Once explicitly selected, record
the bounded approval and delegate to wled_requirements in research-to-requirements
mode with the report, evidence, exclusions, duplicate candidates, milestone and
assigned docs/issue write scope. This mode may start without an existing issue;
it creates or updates issues for the approved proposals and stops before product
implementation. Reuse an already explicit selection rather than asking again.
