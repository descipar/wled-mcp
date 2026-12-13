# Workflow and tooling decisions

## Issue #292 decisions

### ISSUE-292-DEC-001 — Competitor research with selected requirements handoff

- Status: confirmed owner instruction, research workflow only.
- Source: project session, 2026-11-25. The owner agreed to a reusable competitor
  research role, asked for a handoff after consultation to an agent that writes
  requirements/issues, and then instructed: "ok, dann erstelle den agenten"
  (English: "okay, then create the agent"). The preceding proposal identified
  wled_researcher and reuse of wled_requirements through the coordinator.
- Decision: add the research role with repository-backed context and dated
  evidence. Present concrete proposals; only explicitly owner-selected scope is
  handed to requirements for scoped documentation and issue creation/update.
  That selection does not start product implementation.
- Scope: role setup and the research-to-requirements process. No competitor
  feature, automatic schedule, installation, hardware action, merge, deployment
  or publication is authorized by this instruction. Previously undocumented
  research preferences remain unknown; comparison criteria are working defaults.
- References: [issue #292](https://github.com/descipar/wled-mcp/issues/292),
  [research brief](../RESEARCH.md).

## Issue #281 decisions

### ISSUE-281-DEC-001 — Superseded-decision registry and CI check

- Status: active for issue #281; coordinator-accepted technical default, not an owner decision.
- Authority: technical proposal (requirements packet), accepted by the coordinator.
- Source: [issue #281](https://github.com/descipar/wled-mcp/issues/281), project session,
  2026-12-12.
- Decision: (1) "superseded" means a decision superseded in full that no longer governs any
  current work; it is listed in the `## Superseded decisions` table of docs/DECISIONS.md
  (`ID | Replaced by | Applies to`). Partial or per-item supersession is not listed.
  (2) `scripts/check_agent_setup.py` (a CI step, also on documentation-only pull requests) fails
  when a guidance file cites a listed ID on a line that contains neither "supersed" nor the
  replacing ID, and when a listed ID has no decision heading. (3) Scanned guidance: AGENTS.md,
  `agents/*.md`, docs/AGENT-WORKFLOW.md, docs/STAGE-2-PARALLEL-PLAN.md,
  `docs/agent-workflow/*.md`, docs/ROADMAP.md, docs/DEVELOPMENT.md, CONTRIBUTING.md; history
  (decision log, issue records, stage and validation documents) is not scanned.
  (4) Role text states the scope of each standing merge approval (DEC-022 item 4: stage-2 pull
  requests; DEC-029 item 4: milestones M1 and M2 only, both closed); without an active one a
  merge needs the owner's per-PR approval.
- Applicability / conditions / expiry: workflow guidance; changes no decision's content.
- Affected: scripts/check_agent_setup.py, tests/test_check_agent_setup.py, agents/coordinator.md,
  AGENTS.md, docs/AGENT-WORKFLOW.md, docs/STAGE-2-PARALLEL-PLAN.md.
- Supersedes / superseded by: none.

## Issue #282 decisions

### ISSUE-282-DEC-001 — Active-rules digest and drift check

- Status: active for issue #282; coordinator-accepted technical default, not an owner decision.
- Authority: technical proposal (requirements packet), accepted by the coordinator.
- Source: [issue #282](https://github.com/descipar/wled-mcp/issues/282), project session,
  2026-12-12.
- Decision: (1) docs/DECISIONS-DIGEST.md holds one row `| ID | Scope | Rule | h:<8 hex> |` per active
  shared decision of docs/DECISIONS.md (decisions in the superseded registry excluded), in at most
  150 lines; roles and AGENTS.md read it first and open DECISIONS.md or issue-specific files only for
  a cited entry, an unclear rule, history, or (always) the selected issue, milestone and dependencies.
  Issue-specific records are not summarized. (2) `scripts/check_agent_setup.py` (CI step, also on
  documentation-only pull requests) fails when the ID set differs from the log, a Scope cell differs,
  a superseded ID is an active row, `h:` is not the first 8 hex digits of the sha256 of the log
  row's Decision cell (so an edited rule forces a re-confirmed row; `--print-digest-hashes` prints
  them), a row is malformed or duplicated, or the line budget is exceeded. (3) A new, changed or
  superseded shared decision updates its digest row in the same PR. Limit: rule wording is a free
  one-line paraphrase and is not machine-verified.
- Applicability / conditions / expiry: workflow guidance; changes no decision's content.
- Affected: docs/DECISIONS-DIGEST.md, scripts/check_agent_setup.py, tests/test_check_agent_setup.py,
  AGENTS.md, agents/*.md, docs/AGENT-WORKFLOW.md, docs/DECISIONS.md (pointers only).
- Supersedes / superseded by: none.
