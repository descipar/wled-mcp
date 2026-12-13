# Repository agents and human-in-the-loop workflow

The repository maintains shared role sources and complete native definitions for Codex and Claude Code. An active client session runs them; no daemon, webhook, scheduled job or API application is installed.

## Files and runtime

| File | Responsibility |
| --- | --- |
| [agents/researcher.md](../agents/researcher.md) | Competitor research and proposals before requirements |
| [agents/requirements.md](../agents/requirements.md) | Requirements and acceptance packet |
| [agents/implementer.md](../agents/implementer.md) | Scoped implementation and tests |
| [agents/reviewer.md](../agents/reviewer.md) | Independent review of a fixed candidate |
| [agents/completion.md](../agents/completion.md) | Issue checklist reconciliation after verified merge |
| [agents/coordinator.md](../agents/coordinator.md) | Main-session coordinator instructions |
| [Shared-source maintenance](../agents/README.md) | Source format, sync, drift and failure policy |
| [Codex config](../.codex/config.toml) | Enables Codex agents, caps child sessions at three |
| [Claude entrypoint](../CLAUDE.md) | Imports the same AGENTS.md rules |
| [Packet](agent-workflow/packet.template.md), [implementation](agent-workflow/implementation.template.md), [review](agent-workflow/review.template.md), [completion](agent-workflow/completion.template.md), [decision](agent-workflow/decision.template.md), [handoff](agent-workflow/handoff.template.md) templates | Handoff formats |
| [Decision digest](DECISIONS-DIGEST.md) | Short list of active shared rules, read first; CI keeps it in step with the log |
| [Decision log](DECISIONS.md), [issue records](decisions/README.md) | Durable scoped decisions |

Edit only the six sources under `agents/`. `python scripts/sync_agents.py` generates the checked-in adapters `.codex/agents/*.toml` and `.claude/agents/*.md`; `--check` detects drift without writing (details in the maintenance guide). Models, reasoning, providers, MCP, tools and permissions are inherited from the client session; the adapters add no overrides. One delegation-time exception ([DEC-008](DECISIONS.md#dec-008--reviewer-on-opus-in-claude-code)): in Claude Code the coordinator launches `wled_reviewer` with Opus. Role text is guidance, not OS enforcement, and available files do not prove the runtime discovered the definitions.

## Starting a workflow

Open the checkout in either client. One sentence starts the issue workflow:

```text
Implement issue #2 and follow the defined workflow.
```

AGENTS.md routes issue implementation here by default. The main session reads `agents/coordinator.md`, retrieves the issue and dependencies, derives milestone context from the issue and [ROADMAP.md](ROADMAP.md), delegates requirements, implementation and review, and presents the reviewed PR for the human merge decision (or merges under an active standing approval within its scope: DEC-022 item 4 for stage 2, DEC-029 item 4 for M1 and M2 only; neither is active for later milestones). The user need not repeat roles, paths, test steps or merge rules. For a requirements-only run, say so explicitly. Reading this file is not implementation authorization. An implementation request authorizes work within the issue plus tests and a reviewable PR; it does not authorize merging, deployment, device changes or publication.

Every open or new issue carries exactly one milestone (Backlog counts) and no `Stage N: ` title prefix or `stage:N` label ([DEC-029](DECISIONS.md#dec-029--milestones-instead-of-stages)). Closing a milestone requires a minor release and a README update ([DEC-030](DECISIONS.md#dec-030--milestone-closure-includes-a-minor-release)); tag, publication and submissions stay owner-gated.

The primary session is the coordinator. If delegation cannot select custom names, load the complete `agents/*.md` instructions into the delegate and disclose the fallback; subagents need the bounded packet and decisions in their handoff. Without subagents, provide a resumable packet and never claim an independent review from a single context.

## Competitor research

A request such as "Konkurrenzcheck aktualisieren" routes to `wled_researcher`
with the [research brief](RESEARCH.md) and existing SOURCES.md baseline. It returns
evidence-backed proposals and asks which ones to pursue. Only the owner-selected
proposals go through the coordinator to `wled_requirements` in research-to-requirements
mode, with approval source, evidence, scope, exclusions and duplicate checks. That
mode authors requirements and creates/updates issues for the approved scope; it
does not start implementation. Unavailable delegation yields a resumable handoff,
not a claim that a worker ran. The role installs no background job.

## State machine

```mermaid
flowchart TD
  A[REQUIREMENTS] --> B{Material decision open?}
  B -->|Yes| C[NEEDS_DECISION: human]
  C --> A
  B -->|No, scope authorized| D[IMPLEMENTATION]
  D --> E[REVIEW at exact commit]
  E -->|Concrete findings| F[FIXES]
  F --> E
  E -->|PASS at current head| G[AWAITING_HUMAN_MERGE]
  G -->|Authorized merge verified| H[POST_MERGE_COMPLETION]
  H -->|All current criteria and issue readback verified| I[DONE]
  H -->|Unmet criteria| J[Remain open: exact pending work]
  H -->|Conflicting scope or authority| C
```

1. Read the issue, comments, dependencies and docs; derive milestone context from the issue.
2. The requirements agent writes a bounded packet identifying behavior decisions, not extra approval gates; accepted scope is reused.
3. The implementer owns one branch/checkout and adds meaningful tests. Missing device inventory does not block mockable work.
4. After a candidate is committed, freeze its writes and review its full SHA. The reviewer inspects the diff and runs relevant checks; extra reproducers come back as patches, and the reviewer does not repair production code. The coordinator posts the report on the PR as a comment bound to that SHA (see "Review report comment").
5. Route findings back for at most two correction rounds, then return findings/options to the maintainer. Never weaken requirements or remove tests to obtain PASS.
6. Review and merge decisions refer to the actual candidate; new commits invalidate the review. No automatic merge from an agent verdict, except under an owner-granted standing approval within its scope and conditions (DEC-022 item 4, stage 2; DEC-029 item 4, M1 and M2 only). With the DEC-024 rulesets the squash merge uses `--admin` (the owner's bypass), only for an owner-approved or covered merge.
7. After verified merge, hand off to `wled_completion`; DONE needs full current acceptance and verified issue body/state. A merged PR alone is insufficient.

The maintainer accepts scope and important decisions, reviews the final PR and separately authorizes operational actions.

## Post-merge issue completion

Implements [issue #34](https://github.com/descipar/wled-mcp/issues/34), PM-01 to PM-06, under DEC-006. The coordinator supplies repository/issue, packet, decision references, PR/target branch, reviewed SHA, passing review and the merge authority. The completion agent uses the [completion template](agent-workflow/completion.template.md).

- **PM-01/02:** Verify the actual merge and target; compare reviewed and integrated changes by history and scoped diff/tree evidence (squash/rebase need not preserve SHAs). Conflict-resolved or changed content needs a refreshed review. Check the target for reversion or invalidated acceptance.
- **PM-03:** Re-read the issue and decisions, map every criterion to merged artifacts and validation, check only proven items, report pending ones and close only satisfied current scope. Mocks do not prove required hardware acceptance; a merged child does not complete an epic/release. Never edit other issues or trackers incidentally.
- **PM-04:** Preserve issue prose, unrelated checklist items and human edits. Record criterion-to-evidence and merge references in one body section delimited by `<!-- wled-completion:PR_NUMBER:start -->` and `<!-- wled-completion:PR_NUMBER:end -->` (actual PR number), updated in place; identical evidence and state produce no write, duplicate report or timestamp refresh. No comments by the completion agent (the coordinator's handoff comment, see "Persistent handoff state", is separate). Re-read before each write, verify the body before closing and body/state afterward; failed or uncertain writes need a re-read, not a blind replay. Already closed issues still need acceptance verification; incomplete, reverted or invalidated closed issues return NEEDS_DECISION and are never reopened automatically or reclosed against a human reopen. Material scope changes invalidate stale evidence.
- **PM-05/06:** Runs in an active session that observes the merge; no watcher or automatic merge exists. If the session ends, preserve a resumable handoff. Missing access or unverifiable state yields BLOCKED/NEEDS_DECISION, never DONE.

Results: COMPLETED, INCOMPLETE, NEEDS_DECISION or BLOCKED; only COMPLETED with final readback lets the coordinator record DONE.

## Review report comment

[ISSUE-278-DEC-001](decisions/m11.md). Every reviewed PR carries the reviewer's report as a PR comment, so the reviewed SHA, the reviewer model and the commands actually run can be checked from the PR page.

- **Who posts:** the coordinator posts the reviewer's returned report verbatim with `gh pr comment`. The reviewer stays read-only and does not post, approve or impersonate a human reviewer. Only comments are used, never `gh pr review --approve` (the DEC-024 review requirement stays human).
- **Format:** the first line is `<!-- wled-review v1 pr=<N> sha=<40 hex> verdict=<PASS|CHANGES_REQUESTED|NEEDS_DECISION> -->`, then the line "Agent review (wled_reviewer); an agent verdict for this SHA, not human approval", then the fields of the [review template](agent-workflow/review.template.md). Workflow comment markers share one grammar, `<!-- wled-<kind> v1 key=value ... -->`, with full 40-hex SHAs (the handoff comment uses its own kind).
- **One comment per reviewed head SHA, never edited:** a fix round or a changed head gets a new review comment. Older comments stay as history; a comment whose `sha` differs from the current head is stale by construction. A sync that keeps the PASS under DEC-022 gets a coordinator comment with the diff check instead of a new review comment, marked `<!-- wled-review v1 pr=<N> sha=<synced 40 hex> verdict=PASS reviewed=<reviewed 40 hex> type=sync -->` (the `type` key tells this sync comment apart; it is not the marker's `<kind>`; the one comment per head SHA still holds: the synced head gets exactly this one).
- **Reviewer model:** taken from the delegation (in Claude Code the explicit Opus of DEC-008) or self-reported, `unknown` if neither. It is a claim, not proof.
- **Privacy:** commands are written repo-relative; no absolute local paths, user or host names, secrets, device addresses or inventory details. A report containing such data goes back to the reviewer for a cleaned version; the coordinator does not edit it, and posts nothing until it is clean.
- **Merge check:** before presenting or performing a merge the coordinator confirms with `gh pr view <N> --json headRefOid,comments` that a review comment or a `type=sync` comment with `sha` equal to `headRefOid` and verdict `PASS` exists. For a `type=sync` comment, a review comment with `sha` equal to its `reviewed` and verdict `PASS` must also exist, and `reviewed` names the last reviewed SHA, not an earlier synced head. A missing or stale comment blocks the merge request until the report is posted or the review is repeated. No script enforces this (DEC-028); PRs reviewed before adoption are not backfilled.

## Reviewer independence

[ISSUE-279-DEC-001](decisions/m11.md). Builds on the review report comment above.

- **Depth is derived, not requested:** the reviewer runs `git diff --name-only <base>...<sha>` and records the paths. FULL is the floor if any path is under `src/`, `deploy/`, `.github/` or `scripts/` (non-test), or is `pyproject.toml`, `uv.lock`, `server.json` or a container/compose file. LIGHT is allowed only if every path is documentation, role sources or generated adapters, `docs/agent-workflow` templates or tests. A path in neither list is judged by the DEC-022 criteria and the reason is stated. The reviewer may escalate for semantic reasons and says so; nobody may go below the floor. This restates the DEC-022 and DEC-028 criteria and adds none.
- **Forecast versus derived:** the packet carries a depth forecast (DEC-028 item 1). The reviewer's derived depth is binding; a deeper depth requested by the coordinator is honored, a lower one is ignored and reported, and if forecast and derived depth differ the coordinator adjusts the packet note. The review report records changed paths, derived depth with reason, requested depth and the cross-check status.
- **Optional cross-check:** triggered by an owner request, or recommended by the coordinator for a FULL-depth PR that writes to devices or files or changes safety, protocol or data formats when a second client or model is available. Never mandatory. The same full SHA and requirements reference go to a second `wled_reviewer` run in a different client or model (for example Codex loading `.codex/agents/wled_reviewer.toml`; the repository cannot force a model), in a separate checkout, without the first reviewer's verdict. The result is posted as its own comment in the format above with its own model field. A differing verdict or any must-fix from either run goes through the normal correction rounds; an unresolved disagreement goes to the owner. It runs in a session the owner or an available delegation provides, never through a hidden CLI or API launch; if none exists, report that and do not claim a cross-check.
- **Remaining limits** ([agents/reviewer.md](../agents/reviewer.md)): shared repository, filesystem and parent session; a coordinator-framed packet; the same underlying model is possible (the model line is a claim); role text is guidance, not enforcement; a PASS is an agent verdict for one SHA, not human approval; a cross-check reduces but does not remove correlated error.

## Per-PR metrics

[ISSUE-280-DEC-001](decisions/m11.md). Every PR body ends with one plain-text line, so the effect of the DEC-022 and DEC-028 rules can be measured from the merged PRs.

```text
wled-metrics: rounds=1 findings=2 model=opus cost=420k depth=full
```

- **Keys:** `rounds` = correction rounds after the first review (0 when the first review passes; DEC-022 cap 2). `findings` = must-fix plus should-fix findings across all reviews of the PR; nits are excluded, they go to the next PR. `model` = reviewer model id as in the review comment, `a+b` when a cross-check ran, `unknown` if neither is known; ids only, no account or plan names. `cost` = tokens in thousands as reported by the client, summed over the PR's delegated runs (`420k`), or `n/a` when the client reports none; no currency, plan or account data. `depth` (optional) = `light` or `full`, the derived depth of the last review. Unknown keys are ignored.
- **Who writes it:** the coordinator, as the last line before any attribution footer when the PR is ready for merge, updated in place if a round is added (re-read the body before each edit to keep human edits). The reviewer returns the must-fix, should-fix and nit counts in its report (review template). Exactly one line per body; a second line is reported as an error, never silently the last one. A line inside a fenced code block is not a metric.
- **Summary:** `python scripts/pr_metrics.py [--since <ISO date|PR number>] [--json]` reads merged PRs with one read-only `gh pr list` call (or `--input FILE`) and prints the PRs with, without and with a malformed or duplicate line, the rounds distribution and mean, total findings, models, the summed cost and the PRs missing a line. It writes nothing to GitHub, prints no body text and no CI job runs it. It does not stop a merge.
- **Since adoption:** adoption is the merge of the PR of issue #280 (#325). The coordinator adds the line to the bodies of the other M11 PRs (#321, #322, #323, #324, #326, the PRs of issues #278, #281, #279, #282, #283; already merged ones by editing the merged PR body); earlier merged PRs are only counted as "without metrics" and are not backfilled.
- **Privacy:** only counts, a model id and a token figure; no names, accounts, hosts or local paths.

## Persistent handoff state

[ISSUE-283-DEC-001](decisions/m11.md). The coordinator keeps its resumable state in one GitHub comment, so a new session, another machine or a session that ended can resume from GitHub and git alone. It is evidence for the next session, not a trust boundary and not an approval.

- **Where:** one comment per issue. While no PR exists it is on the issue. Once a PR exists, even one opened directly without a prior issue comment, the full handoff is on the PR and the issue always carries a pointer comment: the same marker line `<!-- wled-handoff v1 issue=<N> -->`, the attribution line and the single line `Continued in PR #<N>.`. The coordinator posts the pointer if it is absent (the pointer is updated in place if the PR changes). The comment is found by its first line `<!-- wled-handoff v1 issue=<N> -->` (the shared `<!-- wled-<kind> v1 key=value ... -->` grammar of "Review report comment"), never by author. The second line is "Agent handoff (wled_coordinator); evidence, not approval". The fields are those of the [handoff template](agent-workflow/handoff.template.md): state, PR, branch name, requirements reference, candidate full SHA, review reference, decision IDs and log commit, authorization reference, open owner gates, correction rounds, CI status, next action and UTC time. No local paths, host names, personal names, secrets or device details.
- **Updated in place:** unlike a review comment, the handoff comment is edited, not re-posted (`gh api -X PATCH repos/<owner>/<repo>/issues/comments/<id> -f body=...`). Re-read it before each write; if the new text equals the stored text, write nothing. Update at a state change, a new candidate SHA, a review verdict, an owner decision, a merge, and at completion (final state DONE). The completion agent's "no comments" rule (PM-04) concerns its issue-body evidence and does not forbid this comment.
- **Resume protocol:** a session that starts or resumes an issue (1) finds the issue's marker comment (the handoff itself, or the pointer), follows a pointer to the PR's handoff comment, and, if the issue has no marker comment, looks for open PRs that reference the issue and reports a missing pointer instead of guessing, (2) re-verifies the live facts it names: branch head against the candidate SHA, PR state and CI, review comment `sha` against the head, issue body and labels, merged state, (3) reloads the decision digest and the decision IDs it cites (the log, not the comment, is authoritative), and (4) continues with its next action. Live GitHub and git state win over the stored text. Any mismatch or missing fact marks the state STALE in the report and the coordinator asks or re-derives; it never acts on the comment alone, and a comment never substitutes for owner merge approval, hardware authorization or a decision.
- **Limits:** the comment can be wrong or stale (it is model-written), anyone with write access can edit it, and it proves that the format is sufficient to resume state, not that another model resumes identically. No watcher or background session writes it (DEC-028); a session that observes a transition does. The optional read-only "candidates ready to merge" listing is deferred.

## Shared files, parallel work and branches

Spawned agents share a filesystem; a new agent is not a new branch, worktree or credential. Start with one writer per checkout, parallelize read-only work, and use actual isolated checkouts with clear integration ownership for parallel writers. Stage 2 ran under [DEC-021](DECISIONS.md#dec-021--adopt-the-stage-2-parallel-plan) ([plan](STAGE-2-PARALLEL-PLAN.md); "Starte Stage 2 parallel" resumes it, see [coordinator.md](../agents/coordinator.md)).

Branch model ([DEC-039](DECISIONS.md#dec-039--main-is-the-integration-line-releases-are-tags)): no long-lived milestone branch; each issue is a short-lived feature branch merged into `main` one PR at a time. `main` is green (CI plus a current-head PASS under the DEC-022 sync rule) but not necessarily release-ready at every commit. A release is a `v<version>` tag on a reviewed `main` commit ([PUBLISHING.md](PUBLISHING.md)), staged on the target machine (DEC-026) and owner-gated. A change that is not usable alone is split or kept behind an off-by-default option; tightly coupled issues may use stacked PRs; an incompatible change needing an integration branch goes to the owner first.

[DEC-028](DECISIONS.md#dec-028--pragmatic-delivery): good enough, not 100%; scope, evidence and review depth are fixed up front, one or two evidence runs instead of matrices, nits and polish go to the next PR; safety gates stay. [DEC-022](DECISIONS.md#dec-022--proportionate-review-and-standing-merge-approval): nits do not trigger a new round, a sync without own code changes keeps the PASS after the coordinator's diff check, docs-only PRs get a light review, and while a standing merge approval is active (stage 2 for DEC-022; M1 and M2 for DEC-029) the coordinator merges PRs with a current-head PASS and green CI and revalidates the approval with the owner after three issues.

### Where new documentation goes

New documentation goes into new files so parallel tracks do not edit the same large documents:

| Content | Location | Linked from |
| --- | --- | --- |
| New tool or transport contract | `docs/contract/<area>.md` | [TOOL-CONTRACT.md](TOOL-CONTRACT.md) |
| New validation or acceptance evidence | `docs/validation/<group>.md` (one section per issue, see [its README](validation/README.md)) | [VALIDATION.md](VALIDATION.md) |
| Issue-specific decisions | `docs/decisions/<group>.md` (one section per issue, see [its README](decisions/README.md)) | [DECISIONS.md](DECISIONS.md) |

The creating PR adds one link line, in sorted position, to the "Stage 2 and later files" list of the contract or validation document; decision files get the usual pointer in DECISIONS.md. Existing sections stay in place and small corrections are made there.

Use issue/PR bodies or attributed agent comments for durable status. Local transcripts and packets belong under ignored `.agent-runs/`. Record requirement reference, user-decision reference, branch, full candidate SHA, test evidence, correction rounds and next action, without personal identities or private installation details. A human decision must come from a real user instruction or review; agents never fabricate approval, checkbox completion or identity. An issue edit that changes accepted behavior requires rechecking the packet.

## Learning from human answers

All roles read the [decision digest](DECISIONS-DIGEST.md) first, then the cited entries of [DECISIONS.md](DECISIONS.md) and the relevant issue records at startup/resume and before questions; a new, changed or superseded shared decision updates its digest row in the same PR, which CI enforces; the coordinator records clear answers with source and narrow applicability and forwards changes to the other roles (recording protocol in the log). Issue answers stay scoped to the issue; proposed or ambiguous answers stay proposed; newer human corrections supersede older entries with a history link; personal details and raw transcripts are not recorded. Routine recording needs no extra confirmation, but a bounded merge/hardware/release permission is never reused for another candidate or operation. Decision updates that change behavior freeze dependent work and refresh tests and review. Shared files alone do not update another agent's active context. A record that follows from an owner answer (decision entry, acknowledgement, release waiver, roadmap row) is added to the still-open PR it belongs with, after a light re-check of the docs-only delta, instead of to a second PR after the merge.

## Enforcement boundary

The coordinator is a model-guided workflow, not a tamper-proof state machine; role files cannot stop a client with broad permissions from ignoring them. Mechanical merge enforcement comes from the repository rulesets and CI (DEC-024), and a persistent orchestrator would need run state, credential boundaries and cost limits.

## Validate this setup

```bash
python scripts/check_agent_setup.py
python scripts/sync_agents.py --check
python -m unittest discover -s tests -p "test_sync_agents.py"
```

The checker validates the Codex TOML, shared source metadata, exact generated parity for both formats, the Claude import and local references, and rejects model/provider/permission overrides. These static checks run no LLM and do not prove client discovery, native role discovery or the human approval loop; record a live end-to-end run separately and never label static checks as agent runtime, product or hardware evidence. Agent Teams are not required.
